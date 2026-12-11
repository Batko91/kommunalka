"""Вход в «Коммуналку»: меню «Газ / Свет», затем вход в выбранный кабинет.

Газ: по логину или по телефону (как вкладки на сайте, 1.7.0) + пароль, затем капча картинкой в окне HA. Пароль хранится в записи (с 1.6.0): когда
сессия умирает, газ входит сама (распознаватель капчи, иначе капча пушем); не смогла — повторный вход (reauth). Свет: номер счёта + пароль (HET.uz перелогинивается сам).
Вода: номер счёта, затем код из SMS (код не хранится) или PIN, если он задан в кабинете
(PIN хранится — тогда HA входит заново сам).
"""
from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers import selector as sel
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    CONF_UTILITY, DOMAIN, TITLE_GAS, TITLE_POWER, TITLE_WATER, UTILITY_GAS, UTILITY_POWER, UTILITY_WATER,
)
from .core import alerts
from .gas.api import CabinetApi, CabinetApiError, CabinetAuthError, CabinetCaptchaError, CabinetWrongCaptcha
from .gas.const import (
    CLIENT_WEB,
    CONF_ACCOUNT_NUMBER,
    CONF_AUTOLOGIN,
    CONF_CLIENT,
    CONF_CUSTOMERS_ID,
    CONF_LOGIN_MODE,
    CONF_PHONE,
    CONF_TOKEN,
    CONF_TOKEN_AT,
    CONF_USER_ID,
    CONF_USERNAME,
    LOGIN_MODE_LOGIN,
    LOGIN_MODE_PHONE,
)
from .gas.login_id import login_fields, normalize_phone
from .power.api import HetUzApi, HetUzApiError, HetUzAuthError
from .power.const import CONF_LOGIN, DEFAULT_SCAN_INTERVAL
from .water.api import UzsuvApi, WaterApiError, WaterServerError
from .water.const import ACL_PIN, CONF_ACCOUNT, CONF_PIN, SMS_WAIT_ERRORS
from .water.const import CONF_TOKEN as CONF_WATER_TOKEN

_LOGGER = logging.getLogger(__name__)

POWER_OPTIONS_SCHEMA = vol.Schema(
    {vol.Required("scan_interval"): vol.All(vol.Coerce(int), vol.Range(min=300, max=86400))}
)
EASTER = {"acdc", "acdc.uz"}  # пасхалка: кто сделал «Коммуналку»


def _is_easter(login: str) -> bool:
    return login.strip().lower() in EASTER


class KommunalkaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Газ: учётные данные → капча → токен. Свет: номер счёта и пароль."""

    VERSION = 1

    def __init__(self) -> None:
        self._creds: dict[str, Any] = {}
        self._captcha_token: str | None = None
        self._captcha_img: str | None = None
        self._last_error: str = ""
        self._reauth_entry: ConfigEntry | None = None
        self._water_account: str = ""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[UTILITY_GAS, UTILITY_POWER, UTILITY_WATER])

    # ---------- газ ----------

    async def async_step_gas(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Как входить: по логину или по телефону — те же вкладки, что на сайте. И новый газ, и повторный вход."""
        return self.async_show_menu(step_id="gas", menu_options=["gas_login", "gas_phone"])

    def _gas_suggested(self, mode: str) -> str:
        """Логин или телефон прежней записи — если она входила тем же способом."""
        if self._reauth_entry is None or self._reauth_entry.data.get(CONF_LOGIN_MODE, LOGIN_MODE_LOGIN) != mode:
            return ""
        fields = login_fields(self._reauth_entry.data)
        return fields["phone"] if mode == LOGIN_MODE_PHONE else fields["username"]

    async def async_step_gas_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        login = self._gas_suggested(LOGIN_MODE_LOGIN)
        if user_input is not None:
            login = user_input[CONF_USERNAME].strip()
            if _is_easter(login):
                errors["base"] = "acdc"
            else:
                # логин и в phone, как мастер до 1.7.0: старые записи читаются так же
                self._creds = {CONF_LOGIN_MODE: LOGIN_MODE_LOGIN, CONF_PHONE: login, CONF_USERNAME: login,
                               CONF_PASSWORD: user_input[CONF_PASSWORD]}
                return await self.async_step_captcha()
        schema = vol.Schema({
            vol.Required(CONF_USERNAME, description={"suggested_value": login}): str,
            vol.Required(CONF_PASSWORD): str,
        })
        return self.async_show_form(step_id="gas_login", data_schema=schema, errors=errors)

    async def async_step_gas_phone(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        typed = self._gas_suggested(LOGIN_MODE_PHONE)
        if user_input is not None:
            typed = user_input[CONF_PHONE]
            phone = normalize_phone(typed)
            if phone is None:
                errors[CONF_PHONE] = "invalid_phone"  # в кабинет с таким номером не идём
            else:
                self._creds = {CONF_LOGIN_MODE: LOGIN_MODE_PHONE, CONF_PHONE: phone, CONF_USERNAME: "",
                               CONF_PASSWORD: user_input[CONF_PASSWORD]}
                return await self.async_step_captcha()
        schema = vol.Schema({
            vol.Required(CONF_PHONE, description={"suggested_value": typed}): str,
            vol.Required(CONF_PASSWORD): str,
        })
        return self.async_show_form(step_id="gas_phone", data_schema=schema, errors=errors)

    async def async_step_captcha(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        session = async_get_clientsession(self.hass)
        # вход как мобильное приложение HGT Abonent: его токен живёт без продлений (re/hgt_customer_api.md)
        # вход как сайт: только ему сервер продлевает токен (заголовок в ответах). Мобильный профиль
        # (HGT Abonent) 10.12.2026: токен без продлений умирал через ~20 мин даже при пульсе раз в минуту.
        api = CabinetApi(session, client=CLIENT_WEB)
        errors: dict[str, str] = {}

        if user_input is not None and self._captcha_token:
            try:
                # по логину: логин в username, phone пустой; по телефону — наоборот (как сайт)
                token = await api.login(
                    **login_fields(self._creds),
                    password=self._creds[CONF_PASSWORD],
                    captcha_token=self._captcha_token,
                    captcha_result=user_input["captcha_result"].strip(),
                )
            except CabinetWrongCaptcha as err:
                _LOGGER.warning("Газ: вход отклонён — капча неверна: «%s»", err)
                self._last_error = str(err)
                errors["base"] = "invalid_captcha"
            except CabinetAuthError as err:
                _LOGGER.warning("Газ: вход отклонён (%s): «%s»", type(err).__name__, err)
                self._last_error = str(err)
                errors["base"] = "invalid_auth"
            except CabinetApiError as err:
                _LOGGER.error("Газ: ошибка входа: %s", err)
                self._last_error = str(err)
                errors["base"] = "cannot_connect"
            else:
                return await self._finish_gas(api, token)

        try:
            captcha = await api.get_captcha()
        except CabinetCaptchaError as err:
            _LOGGER.error("Газ: капча недоступна: %s", err)
            return self.async_abort(reason="captcha_unavailable")
        self._captcha_token = captcha["token"]
        self._captcha_img = captcha["image"]

        return self.async_show_form(
            step_id="captcha",
            data_schema=vol.Schema({vol.Required("captcha_result"): str}),
            errors=errors,
            description_placeholders={
                "captcha": f"![captcha](data:image/png;base64,{self._captcha_img})",
                "error_hint": self._last_error or "",
            },
        )

    async def _finish_gas(self, api: CabinetApi, token: str) -> ConfigFlowResult:
        """Получить лицевой счёт и создать/обновить запись."""
        account_number = ""
        customers_id: Any = None
        try:
            customers = await api.get_customers()
            if customers:
                first = customers[0]
                customers_id = first.get("id")
                # номер лицевого счёта в whale — поле code
                account_number = str(
                    first.get("code") or first.get("account_number") or first.get("personal_account") or ""
                )
        except CabinetApiError as err:
            _LOGGER.warning("Газ: не удалось получить список счетов: %s", err)

        data = {
            CONF_UTILITY: UTILITY_GAS,
            CONF_LOGIN_MODE: self._creds.get(CONF_LOGIN_MODE, LOGIN_MODE_LOGIN),
            CONF_PHONE: self._creds[CONF_PHONE],
            CONF_USERNAME: self._creds.get(CONF_USERNAME, ""),
            CONF_TOKEN: api.token or token,  # сервер мог уже продлить сессию новым токеном
            CONF_CUSTOMERS_ID: customers_id,
            CONF_ACCOUNT_NUMBER: account_number,
            CONF_CLIENT: api.client,
            CONF_USER_ID: api.user_id,
            CONF_TOKEN_AT: dt_util.utcnow().isoformat(),
            CONF_PASSWORD: self._creds[CONF_PASSWORD],  # газ входит сама, когда сессия умирает (1.6.0)
        }

        if self._reauth_entry is not None:
            if self._reauth_entry.data.get(CONF_AUTOLOGIN):  # смерти за сутки и последний вход — не терять
                data[CONF_AUTOLOGIN] = self._reauth_entry.data[CONF_AUTOLOGIN]
            # перезагрузка запланирована, окно закрывается сразу (не ждём загрузку истории)
            return self.async_update_reload_and_abort(self._reauth_entry, data=data, reason="reauth_successful")

        await self.async_set_unique_id(f"gas_{customers_id or self._creds[CONF_PHONE]}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=TITLE_GAS, data=data)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Протух токен газа: заново пароль и капча. Воды — новый код из SMS (или PIN)."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if self._reauth_entry and self._reauth_entry.data.get(CONF_UTILITY) == UTILITY_WATER:
            self._water_account = self._reauth_entry.data.get(CONF_ACCOUNT, "")
            return await self.async_step_water_reauth()
        # газ: снова «по логину / по телефону» (способ можно сменить), логин или телефон подставлен
        return await self.async_step_gas()

    # ---------- свет ----------

    async def async_step_power(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            login = user_input[CONF_LOGIN].strip()
            password = user_input[CONF_PASSWORD]
            if _is_easter(login):
                errors["base"] = "acdc"
                schema = vol.Schema({vol.Required(CONF_LOGIN): str, vol.Required(CONF_PASSWORD): str})
                return self.async_show_form(step_id="power", data_schema=schema, errors=errors)
            await self.async_set_unique_id(f"power_{login}")
            self._abort_if_unique_id_configured()
            api = HetUzApi(login=login, password=password, session=async_get_clientsession(self.hass))
            try:
                await api.authenticate(force=True)
                await api.get_consumer_state()
            except HetUzAuthError:
                errors["base"] = "invalid_auth"
            except (HetUzApiError, aiohttp.ClientError):
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Свет: неожиданная ошибка входа")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title=TITLE_POWER,
                    data={CONF_UTILITY: UTILITY_POWER, CONF_LOGIN: login, CONF_PASSWORD: password},
                )
        schema = vol.Schema({vol.Required(CONF_LOGIN): str, vol.Required(CONF_PASSWORD): str})
        return self.async_show_form(step_id="power", data_schema=schema, errors=errors)

    # ---------- вода ----------

    async def async_step_water(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"message": ""}
        if user_input is not None:
            account = "".join(ch for ch in user_input[CONF_ACCOUNT] if not ch.isspace())
            if _is_easter(account):
                errors["base"] = "acdc"
            elif not account.isdigit():
                errors["base"] = "invalid_account"
            else:
                await self.async_set_unique_id(f"water_{account}")
                self._abort_if_unique_id_configured()
                self._water_account = account
                result = await self._water_start(errors, placeholders)
                if result is not None:
                    return result
        schema = vol.Schema({vol.Required(CONF_ACCOUNT): str})
        return self.async_show_form(step_id="water", data_schema=schema, errors=errors,
                                    description_placeholders=placeholders)

    async def async_step_water_reauth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Повторный вход воды: SMS уходит только по кнопке (окно могло открыться само, без владельца)."""
        errors: dict[str, str] = {}
        placeholders = {"message": ""}
        if user_input is not None:
            result = await self._water_start(errors, placeholders)
            if result is not None:
                return result
        return self.async_show_form(step_id="water_reauth", data_schema=vol.Schema({}), errors=errors,
                                    description_placeholders=placeholders)

    async def _water_start(self, errors: dict[str, str], placeholders: dict[str, str]) -> ConfigFlowResult | None:
        """Как сайт: опознание счёта → PIN (если задан) или SMS с кодом."""
        api = UzsuvApi(async_get_clientsession(self.hass))
        try:
            acl = await api.identify(self._water_account)
            if acl == ACL_PIN:
                return await self.async_step_water_pin()
            await api.send_sms(self._water_account)
        except WaterServerError as err:
            if err.code in SMS_WAIT_ERRORS:
                errors["base"] = "sms_limit"
                placeholders["message"] = str(err)
            else:
                errors["base"] = "no_phone"
        except WaterApiError:
            errors["base"] = "cannot_connect"
        else:
            return await self.async_step_water_code()
        return None

    async def async_step_water_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api = UzsuvApi(async_get_clientsession(self.hass))
            try:
                await api.login_code(self._water_account, user_input["code"].strip())
                return await self._finish_water(api, pin=None)
            except WaterServerError:
                errors["base"] = "invalid_code"
            except WaterApiError:
                errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="water_code", data_schema=vol.Schema({vol.Required("code"): str}),
                                    errors=errors)

    async def async_step_water_pin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api = UzsuvApi(async_get_clientsession(self.hass))
            pin = user_input[CONF_PIN].strip()
            try:
                await api.login_pin(self._water_account, pin)
                return await self._finish_water(api, pin=pin)
            except WaterServerError:
                errors["base"] = "invalid_pin"
            except WaterApiError:
                errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="water_pin", data_schema=vol.Schema({vol.Required(CONF_PIN): str}),
                                    errors=errors)

    async def _finish_water(self, api: UzsuvApi, pin: str | None) -> ConfigFlowResult:
        await api.profile()  # пропуск действительно пускает к данным (иначе — ошибка выше)
        data: dict[str, Any] = {CONF_UTILITY: UTILITY_WATER, CONF_ACCOUNT: self._water_account,
                                CONF_WATER_TOKEN: api.token}
        if pin:
            data[CONF_PIN] = pin
        if self._reauth_entry is not None:
            return self.async_update_reload_and_abort(self._reauth_entry, data=data, reason="reauth_successful")
        return self.async_create_entry(title=TITLE_WATER, data=data)

    # ---------- перенастройка: свет — новый пароль, газ и вода — повторный вход ----------

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if entry.data.get(CONF_UTILITY) == UTILITY_WATER:
            self._reauth_entry = entry
            self._water_account = entry.data.get(CONF_ACCOUNT, "")
            return await self.async_step_water_reauth()
        if entry.data.get(CONF_UTILITY) == UTILITY_GAS:
            self._reauth_entry = entry
            return await self.async_step_gas()
        errors: dict[str, str] = {}
        if user_input is not None:
            api = HetUzApi(login=entry.data[CONF_LOGIN], password=user_input[CONF_PASSWORD],
                           session=async_get_clientsession(self.hass))
            try:
                await api.authenticate(force=True)
                await api.get_consumer_state()
            except HetUzAuthError:
                errors["base"] = "invalid_auth"
            except (HetUzApiError, aiohttp.ClientError):
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Свет: неожиданная ошибка при смене пароля")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]})
        return self.async_show_form(
            step_id="reconfigure", data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}), errors=errors
        )

    # ---------- опции: оповещения (у обеих записей, общие) + опрос света ----------

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return KommunalkaOptionsFlow()


class KommunalkaOptionsFlow(OptionsFlow):
    """Оповещения — одни на обе записи (сохраняются в каждую); у света ещё интервал опроса."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = ["alerts", "ai"]
        if self.config_entry.data.get(CONF_UTILITY) == UTILITY_POWER:
            options.append("polling")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_polling(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        current = self.config_entry.options.get("scan_interval", int(DEFAULT_SCAN_INTERVAL.total_seconds()))
        return self.async_show_form(
            step_id="polling",
            data_schema=self.add_suggested_values_to_schema(POWER_OPTIONS_SCHEMA, {"scan_interval": current}),
        )

    async def async_step_alerts(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        from .hub import OPTIONS_KEY, get_hub

        hub = get_hub(self.hass)
        current = hub.settings if hub else dict(alerts.DEFAULTS)
        if user_input is not None:
            values = {**user_input}
            for key in ("voice_from", "voice_to", "gas_stale_days", "power_stale_days", "runway_days",
                        "norm_pct", "norm_soon_days"):
                if key in values:
                    values[key] = int(values[key])
            values.setdefault("flame_entity", "")
            values["kinds_version"] = alerts.KINDS_VERSION
            for other in self.hass.config_entries.async_entries(DOMAIN):
                if other.entry_id != self.config_entry.entry_id:
                    self.hass.config_entries.async_update_entry(other, options={**other.options, OPTIONS_KEY: values})
            return self.async_create_entry(data={**self.config_entry.options, OPTIONS_KEY: values})

        services = set(self.hass.services.async_services().get("notify", {}))
        services -= {"notify", "persistent_notification", "send_message"}
        services |= set(current.get("notify") or [])

        def num(lo: int, hi: int) -> sel.NumberSelector:
            return sel.NumberSelector(sel.NumberSelectorConfig(min=lo, max=hi, step=1, mode=sel.NumberSelectorMode.BOX))

        schema = vol.Schema({
            vol.Optional("notify"): sel.SelectSelector(sel.SelectSelectorConfig(
                options=sorted(services), multiple=True, mode=sel.SelectSelectorMode.LIST)),
            vol.Optional("voice"): sel.EntitySelector(sel.EntitySelectorConfig(domain="media_player", multiple=True)),
            vol.Required("voice_from"): num(0, 23),
            vol.Required("voice_to"): num(1, 24),
            vol.Required("kinds"): sel.SelectSelector(sel.SelectSelectorConfig(
                options=list(alerts.KINDS), multiple=True, mode=sel.SelectSelectorMode.LIST, translation_key="kinds")),
            vol.Required("gas_stale_days"): num(1, 60),
            vol.Required("power_stale_days"): num(1, 30),
            vol.Required("runway_days"): num(1, 90),
            vol.Required("norm_pct"): num(50, 100),
            vol.Required("norm_soon_days"): num(1, 20),
            vol.Required("power_steps"): sel.TextSelector(),
            vol.Optional("flame_entity"): sel.EntitySelector(sel.EntitySelectorConfig(domain="binary_sensor")),
        })
        suggested = {k: v for k, v in current.items() if v not in (None, "")}
        return self.async_show_form(step_id="alerts", data_schema=self.add_suggested_values_to_schema(schema, suggested))

    async def async_step_ai(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """ИИ-разбор — дополнительная функция; настройка общая для всех записей (сохраняется в каждую)."""
        from .ai import AI_KEY, ai_settings
        from .core import ai_schedule

        # службы нет, а ИИ включён (помощника удалили) — форму всё равно показываем: иначе ИИ не выключить
        if not self.hass.services.has_service("ai_task", "generate_data") and not ai_settings(self.hass).get("entity"):
            return self.async_abort(reason="no_ai_task")
        if user_input is not None:
            values = {"entity": user_input.get("entity") or "", "frequency": user_input["frequency"],
                      "forecast": bool(user_input.get("forecast"))}
            for other in self.hass.config_entries.async_entries(DOMAIN):
                if other.entry_id != self.config_entry.entry_id:
                    self.hass.config_entries.async_update_entry(other, options={**other.options, AI_KEY: values})
            return self.async_create_entry(data={**self.config_entry.options, AI_KEY: values})
        schema = vol.Schema({
            vol.Optional("entity"): sel.EntitySelector(sel.EntitySelectorConfig(domain="ai_task")),
            vol.Required("frequency"): sel.SelectSelector(sel.SelectSelectorConfig(
                options=list(ai_schedule.FREQUENCIES), mode=sel.SelectSelectorMode.LIST,
                translation_key="ai_frequency")),
            vol.Required("forecast"): sel.BooleanSelector(),
        })
        suggested = {k: v for k, v in ai_settings(self.hass).items() if v not in (None, "")}
        return self.async_show_form(step_id="ai", data_schema=self.add_suggested_values_to_schema(schema, suggested))
