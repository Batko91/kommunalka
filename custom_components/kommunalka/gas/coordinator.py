"""Координатор газа: живые сенсоры + история в статистику."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.components import persistent_notification
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from . import forecast, history, osv, parsing
from . import autologin, session
from .api import CabinetApi, CabinetApiError, CabinetAuthError
from .autologin_io import CabinetLoginIO
from .login_id import login_fields
from .const import (
    CLIENT_WEB,
    CONF_AUTOLOGIN,
    CONF_CLIENT,
    CONF_CUSTOMERS_ID,
    CONF_PASSWORD,
    CONF_TOKEN,
    CONF_TOKEN_AT,
    CONF_USER_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EP_PAYMENTS,
    UNIT_CURRENCY,
)

_LOGGER = logging.getLogger(__name__)

# строки до перестраиваемого диапазона ищем на столько назад (ряды помесячные)
ANCHOR_LOOKBACK = timedelta(days=400)
# сколько подряд пустых месяцев назад считать концом истории
MAX_EMPTY_MONTHS = 3
MAX_MONTHS = 180
# закрытые месяцы ОСВ берём из кэша; полный обход истории — раз в столько дней
FULL_REFRESH_DAYS = 30
# пауза между запросами при обходе истории — бережём кабинет
REQUEST_PAUSE = 0.3
CACHE_VERSION = 1
NOTE_SERVER = f"{DOMAIN}_gas_server"  # уведомление HA «кабинет не работает»; снимает удачный опрос


class HududgazCabinetCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Опрашивает веб-кабинет: лицевой счёт, помесячная ОСВ, счётчики; строит статистику."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.entry = entry
        self._api = CabinetApi(
            async_get_clientsession(hass),
            token=entry.data.get(CONF_TOKEN),
            client=entry.data.get(CONF_CLIENT, CLIENT_WEB),  # запись до 1.5.2 — как сайт
            user_id=entry.data.get(CONF_USER_ID),
        )
        self._customers_id = entry.data.get(CONF_CUSTOMERS_ID)
        # с входа или последнего продления (из записи — переживает перезапуск HA); старые записи — с запуска
        self._token_since = dt_util.parse_datetime(entry.data.get(CONF_TOKEN_AT) or "") or dt_util.utcnow()
        self._chat_id: Any = None  # чат поддержки: его опрос продлевает сессию (token_crypto.py)
        # первый 401 из серии подряд: вход просим, только когда 401 идут session.AUTH_GRACE
        self._auth_fail_since: dt.datetime | None = None
        # statistic_id в HA — только нижний регистр; entry_id (ULID) — в верхнем
        prefix = entry.entry_id.lower()
        self.consumption_statistic_id = f"{DOMAIN}:{prefix}_gas_consumption"
        self.accruals_statistic_id = f"{DOMAIN}:{prefix}_accruals"
        self.payments_statistic_id = f"{DOMAIN}:{prefix}_payments"
        self._statistics_key: Any = None
        self._statistics_lock = asyncio.Lock()
        self._history: dict[str, Any] = {}
        # кэш ОСВ: {"full_at": "ГГГГ-ММ-ДД", "months": {"ГГГГ-ММ": {"row", "rates", "groups", "scales_id"}}}
        self._store: Store[dict[str, Any]] = Store(
            hass, CACHE_VERSION, f"{DOMAIN}.{entry.entry_id}.osv"
        )
        self._cache: dict[str, Any] = {"months": {}}
        self.osv_months: dict[str, dict[str, Any]] = {}
        self.readings: list[dict[str, Any]] = []
        self.forecast: dict[str, Any] = {}
        self._paid_daily: list[tuple[dt.date, float]] = []
        self._weather: dict[str, Any] | None = None  # модель прогноза от хаба
        self._meters_id: Any = None
        # для оповещений и моделей (hub.py): суточный расход и начало «нужен вход»
        self.gas_daily: list[tuple[dt.date, float]] = []
        self.login_since: str | None = None
        self._reading_fields_logged = False
        today = dt.date.today()
        self.selected_year = today.year
        self.selected_month = today.month
        # газ входит сама (1.6.0): фоновая задача входа, «сама не смогла — дальше как раньше», распознаватель
        self._autologin_task: asyncio.Task | None = None
        self._login_limits = autologin.Limits()
        self._flags = autologin.SessionFlags()  # сама/кнопкой, мёртвая сессия, пароль не принят
        self._solver: Any = None
        self._solver_tried = False
        self.autologin_last: dict[str, Any] | None = (entry.data.get(CONF_AUTOLOGIN) or {}).get("last")

    # ---- ОСВ: кэш и выбор месяца (selects) ----

    async def async_load_cache(self) -> None:
        """Поднять кэш ОСВ из .storage — панель работает сразу после перезапуска."""
        data = await self._store.async_load()
        if isinstance(data, dict) and isinstance(data.get("months"), dict):
            self._cache = data
        self._rebuild_osv()

    def _save_cache(self) -> None:
        self._store.async_delay_save(lambda: self._cache, 30)

    def _rebuild_osv(self) -> None:
        months: dict[str, dict[str, Any]] = {}
        for key, m in self._cache["months"].items():
            built = osv.build_month(m.get("row") or {}, m.get("rates"), m.get("groups"))
            if built is not None:
                months[key] = built
        self.osv_months = dict(sorted(months.items()))
        self.readings = forecast.reading_points(self._cache["months"])

    def _build_forecast(self, customer: Any) -> dict[str, Any]:
        try:
            balance = parsing.balance({"customer": customer})
            return forecast.build(self._cache["months"], dt.date.today(), balance, self._paid_daily,
                                  weather=self._weather)
        except Exception:  # noqa: BLE001 — прогноз не должен ломать опрос
            _LOGGER.exception("Кабинет: прогноз не посчитан")
            return {}

    @callback
    def set_weather(self, weather: dict[str, Any] | None) -> None:
        """Модель «расход от температуры» от хаба (или None) → прогноз пересчитывается сразу."""
        self._weather = weather
        if self.data is not None:
            self.forecast = self._build_forecast(self.data.get("customer"))
            self.data["forecast"] = self.forecast
            self.async_update_listeners()

    def osv_years(self) -> list[str]:
        years = sorted({key[:4] for key in self.osv_months})
        return years or [str(self.selected_year)]

    def selected_osv(self) -> dict[str, Any] | None:
        return self.osv_months.get(osv.period_key(self.selected_year, self.selected_month))

    def select_osv(self, *, year: int | None = None, month: int | None = None) -> None:
        if year is not None:
            self.selected_year = int(year)
        if month is not None and 1 <= int(month) <= 12:
            self.selected_month = int(month)
        self.async_update_listeners()

    async def _async_update_data(self) -> dict[str, Any]:
        if self._flags.dead:
            raise ConfigEntryAuthFailed("газ сама не вошла — нужен вход владельца")
        if self._flags.hold_data and self.data is not None:
            return self.data  # сервер может лежать часами: датчики держат последние значения
        try:
            customers = await self._api.get_customers()
            if not customers:
                raise UpdateFailed("кабинет не вернул лицевых счетов")
            customer = _pick_customer(customers, self._customers_id)
            cid = customer.get("id") or self._customers_id

            now = dt.datetime.now()
            m_rows = await self._api.get_m_accounts(cid, now.month, now.year)
            m_account = m_rows[0] if m_rows else None

            if self._chat_id is None:
                try:
                    self._chat_id = await self._api.get_user_chat_id()
                except CabinetAuthError:
                    raise
                except CabinetApiError as err:
                    _LOGGER.debug("Кабинет: чат поддержки недоступен: %s", err)
                if self._chat_id is None:
                    _LOGGER.warning("Кабинет: у учётной записи нет чата поддержки — сессию нечем продлевать")

            meters: Any = []
            try:
                meters = await self._api.get_meters(cid)
            except CabinetAuthError:
                raise
            except CabinetApiError as err:
                _LOGGER.debug("Кабинет: счётчики недоступны: %s", err)
            if meters and isinstance(meters[0], dict) and meters[0].get("id") is not None:
                self._meters_id = meters[0]["id"]

        except CabinetAuthError as err:
            now = dt_util.utcnow()
            if self.data is not None and not session.give_up(self._auth_fail_since or now, now):
                # сервер бывает даёт 401 при живом токене: пульс раз в минуту проверит ещё раз
                self._auth_fail_since = self._auth_fail_since or now
                _LOGGER.warning("Кабинет: опрос — 401 (%s); вход пока не прошу, пульс проверит ещё раз", err)
                raise UpdateFailed(f"кабинет отклонил токен, жду до {session.AUTH_GRACE.seconds // 60} мин") from err
            if self.autologin_running:
                if self.data is None:
                    return self._waiting_data()
                raise UpdateFailed("сессия кабинета умерла — газ входит сама") from err
            if self._can_autologin():
                _LOGGER.warning(
                    "Кабинет: токен отклонён сервером (401) — вхожу сама: %s; %s",
                    err, session.token_report(self._token_since, self._api.last_ok_at, dt_util.utcnow()),
                )
                self.start_autologin(manual=False)
                # первый опрос после запуска HA (часто — после отключения света): сущности поднимаются
                # с данными из кэша, настоящие — сразу после входа; иначе держим прежние
                return self._waiting_data() if self.data is None else self.data
            # наблюдение: фиксируем смерть токена — простой и возраст
            _LOGGER.warning(
                "Кабинет: токен отклонён сервером (401), нужен повторный вход: %s; %s; %s",
                err,
                session.token_report(self._token_since, self._api.last_ok_at, dt_util.utcnow()),
                self._api.cookie_note(),
            )
            self.login_since = self.login_since or dt_util.now().date().isoformat()
            raise ConfigEntryAuthFailed(str(err)) from err
        except CabinetApiError as err:
            raise UpdateFailed(str(err)) from err

        self.login_since = None
        self._auth_fail_since = None
        persistent_notification.async_dismiss(self.hass, NOTE_SERVER)  # кабинет снова отвечает
        self._keep_renewed_token()
        # наблюдение (10.12.2026): живёт ли токен мобильного входа без продлений — видно без DEBUG
        _LOGGER.info(
            "Кабинет: опрос успешен (%s); вход: %s, токен у интеграции %s мин, продлений сервером: %s",
            dt_util.now().isoformat(timespec="seconds"),
            self._api.client,
            session.minutes(dt_util.utcnow() - self._token_since),
            self._api.renewals,
        )

        period = osv.row_period(m_account)
        if period is not None:
            entry = self._cache["months"].setdefault(osv.period_key(*period), {})
            entry["row"] = osv.slim_row(m_account)
            self._rebuild_osv()
            self._save_cache()
        self.forecast = self._build_forecast(customer)

        # фоновая перестройка статистики раз в день (и при первом запуске)
        key = dt.date.today().toordinal()
        if key != self._statistics_key and not self._statistics_lock.locked():
            self.hass.async_create_task(
                self._async_update_statistics(key, cid), f"{DOMAIN}_statistics"
            )

        return {
            "customer": customer,
            "customers_id": cid,
            "m_account": m_account,
            "m_rows": m_rows,
            "meters": meters,
            "history": self._history,
            "forecast": self.forecast,
            "readings": self.readings,
            "autologin": self.autologin_last,
        }

    @property
    def waiting_login(self) -> bool:
        """Запуск HA с мёртвым токеном: сущности на данных из кэша, счёт неизвестен — газ входит сама."""
        return self.data is not None and self.data.get("customer") is None

    def press_refusal(self) -> str | None:
        return self._flags.press_refusal()

    def snapshot(self) -> dict[str, Any]:
        """Данные для оповещений и моделей (hub.py): только то, что уже есть в памяти."""
        fc = self.forecast or {}
        tariff = fc.get("tariff") or {}
        tiers = forecast.tariff_now(self._cache["months"]).get(tariff.get("season_now") or "") or []
        norm = tiers[0][1] if len(tiers) > 1 and tiers[0][1] else None
        today = dt_util.now().date()
        closed = None
        prev = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
        month = self.osv_months.get(prev)
        if month and today.day >= 3:  # строка прошлого месяца успевает устояться
            ago = self.osv_months.get(f"{int(prev[:4]) - 1}{prev[4:]}") or {}
            closed = {
                "period": prev,
                "units": month.get("gas"),
                "cost": month.get("accrual_total"),
                "paid": month.get("repayment_total"),
                "units_year_ago": ago.get("gas"),
            }
        customer = (self.data or {}).get("customer")
        return {
            "utility": "gas",
            "waiting": self.waiting_login,  # хаб не трогает оповещения газа, пока счёт неизвестен
            "login_required": self.login_since is not None,
            "login_since": self.login_since,
            "last_data": self.readings[-1]["date"][:10] if self.readings else None,
            "balance": parsing.balance({"customer": customer}) if customer else None,
            "month_used": tariff.get("used_this_month"),
            "norm": norm,
            "per_day": (fc.get("readings_daily") or {}).get("m3_per_day"),
            "forecast": fc,
            "closed_month": closed,
            "daily": self.gas_daily,
            "osv_months": self.osv_months,
        }

    @callback
    def _keep_renewed_token(self) -> None:
        """Сервер продлил сессию новым токеном — сохранить его в записи (переживёт перезапуск HA)."""
        token = self._api.token
        if not token or token == self.entry.data.get(CONF_TOKEN):
            return
        if self._api.token_renewed_at is not None:
            self._token_since = self._api.token_renewed_at
        _LOGGER.info("Кабинет: сервер продлил сессию (продлений: %s, вход: %s)", self._api.renewals, self._api.client)
        self.hass.config_entries.async_update_entry(
            self.entry,
            data={**self.entry.data, CONF_TOKEN: token, CONF_TOKEN_AT: self._token_since.isoformat()},
        )

    # ---- газ входит сама (spec 2026-12-10) ----

    @property
    def autologin_running(self) -> bool:
        return self._autologin_task is not None and not self._autologin_task.done()

    def _can_autologin(self) -> bool:
        return bool(self.entry.data.get(CONF_PASSWORD)) and self._flags.can_auto()

    @callback
    def start_autologin(self, *, manual: bool) -> bool:
        """Запустить самостоятельный вход в фоне. False — уже идёт или пароля нет."""
        if self.autologin_running or not self.entry.data.get(CONF_PASSWORD):
            return False
        self._flags.started(manual=manual)
        self._autologin_task = self.entry.async_create_background_task(
            self.hass, self._async_autologin(manual), f"{DOMAIN} gas autologin"
        )
        return True

    def _waiting_data(self) -> dict[str, Any]:
        """Данные на время входа при запуске HA: счёт неизвестен, история и прогноз — из кэша."""
        if not self.forecast:
            self.forecast = self._build_forecast(None)  # по кэшу ОСВ: прогноз без остатка на счёте
        return {
            "customer": None,
            "customers_id": self._customers_id,
            "m_account": None,
            "m_rows": [],
            "meters": [],
            "history": self._history,
            "forecast": self.forecast,
            "readings": self.readings,
            "autologin": self.autologin_last,
        }

    @callback
    def _update_entry(self, **changes: Any) -> None:
        self.hass.config_entries.async_update_entry(self.entry, data={**self.entry.data, **changes})

    async def _async_solver(self) -> Any:
        """Распознаватель — один раз, в executor (numpy и веса). Нет файла/numpy → None: сразу пуш."""
        if not self._solver_tried:
            self._solver_tried = True
            self._solver = await self.hass.async_add_executor_job(_load_solver)
        return self._solver

    async def _async_solve(self, png: bytes) -> tuple[str, bool]:
        sol = await self.hass.async_add_executor_job(self._solver.solve, png)
        return sol.text, sol.confident

    async def _async_ask_owner(self, png: bytes, reason: str) -> str | None:
        from ..hub import get_hub  # хаб импортирует газ — избегаем круга при загрузке модуля

        hub = get_hub(self.hass)
        _LOGGER.warning("Газ: прошу капчу у владельца пушем (причина: %s)", reason)
        return await hub.async_ask_captcha(png, self._login_limits.push_wait) if hub else None

    async def _async_wait_started(self) -> None:
        started = asyncio.Event()

        @callback
        def _started(_hass: HomeAssistant) -> None:
            started.set()

        unsub = async_at_started(self.hass, _started)  # уже запущен — сразу
        try:
            await started.wait()
        finally:
            unsub()

    async def _async_autologin(self, manual: bool) -> None:
        now = dt_util.utcnow()
        info = dict(self.entry.data.get(CONF_AUTOLOGIN) or {})
        deaths = autologin.recent_deaths(list(info.get("deaths") or []), now)
        if not manual and autologin.is_new_death(deaths, self._token_since):
            deaths.append(now.isoformat())
        info["deaths"] = deaths
        self._update_entry(**{CONF_AUTOLOGIN: info})
        solver = await self._async_solver()
        machine = autologin.AutoLogin(deaths_24h=len(deaths), solver_ready=solver is not None,
                                      limits=self._login_limits)
        data = self.entry.data
        io = CabinetLoginIO(
            self._api,
            **login_fields(data),  # по логину или по телефону — как выбрали в мастере (1.7.0)
            password=data[CONF_PASSWORD],
            solve=self._async_solve,
            ask_owner=self._async_ask_owner,
            # запуск HA (часто — после отключения света): службы notify.mobile_app_* и хаб появляются позже
            before_push=self._async_wait_started,
            server_down=self._server_down_note,
        )
        try:
            outcome = await autologin.run_autologin(io, machine)
        except Exception:  # noqa: BLE001 — сбой своего кода не должен оставить газ без входа навсегда
            _LOGGER.exception("Газ: самостоятельный вход упал")
            outcome = autologin.Outcome(False, "error", machine.attempts, machine.captchas, machine.pushes, "")
        if outcome.ok:
            self._autologin_done(info, outcome, manual)
            await self.async_request_refresh()
        else:
            await self._async_autologin_failed(info, outcome, manual)

    @callback
    def _server_down_note(self, since: datetime) -> None:
        """Сервер газа не работает больше часа: сказать в HA (без пуша) — делать владельцу ничего не нужно."""
        at = dt_util.as_local(since).strftime("%d.%m %H:%M")
        _LOGGER.warning("Газ: сервер кабинета не работает с %s — жду, войду сама, когда заработает", at)
        persistent_notification.async_create(
            self.hass,
            f"Сервер газовой службы не работает с {at}: войти сейчас не может никто, даже на сайте. "
            "Делать ничего не нужно — интеграция проверяет его раз в 15 минут и войдёт сама. "
            "До этого баланс и другие данные газа могут быть старыми или «неизвестно».",
            title="Газ: кабинет не работает",
            notification_id=NOTE_SERVER,
        )

    @callback
    def _autologin_done(self, info: dict[str, Any], outcome: autologin.Outcome, manual: bool) -> None:
        now = dt_util.utcnow()
        last = {"at": now.isoformat(), "attempts": outcome.attempts + 1, "captchas": outcome.captchas,
                "via": outcome.via, "manual": manual}
        info["last"] = self.autologin_last = last
        self._token_since = now
        self._auth_fail_since = None
        self.login_since = None
        self._flags.succeeded()  # пульс и самостоятельный вход снова работают (и после неудачи — вход кнопкой)
        for flow in self.entry.async_get_active_flows(self.hass, {SOURCE_REAUTH}):
            self.hass.config_entries.flow.async_abort(flow["flow_id"])  # «нужен вход» больше не нужен
        persistent_notification.async_dismiss(self.hass, f"{DOMAIN}_gas_login")
        self._update_entry(**{
            CONF_TOKEN: self._api.token, CONF_TOKEN_AT: now.isoformat(), CONF_CLIENT: CLIENT_WEB,
            CONF_USER_ID: self._api.user_id, CONF_AUTOLOGIN: info,
        })
        _LOGGER.warning("Газ: вошла сама (попытка %s, капч %s, %s)", last["attempts"], outcome.captchas,
                        "ответ владельца из пуша" if outcome.via == "push" else "распознаватель")

    async def _async_autologin_failed(self, info: dict[str, Any], outcome: autologin.Outcome, manual: bool) -> None:
        _LOGGER.warning("Газ: сама не вошла (%s; попыток %s, капч %s, пушей %s)%s", outcome.reason, outcome.attempts,
                        outcome.captchas, outcome.pushes, "" if manual else " — нужен вход в настройках HA")
        self._update_entry(**{CONF_AUTOLOGIN: info})
        reauth = self._flags.failed(outcome.reason)
        if outcome.reason == autologin.R_WRONG_PASSWORD:
            from ..hub import get_hub

            hub = get_hub(self.hass)
            if hub:
                await hub.async_push_note(
                    "Газ: кабинет не пустил",
                    "Кабинет газа не принял вход с сохранённым паролем (ответ сервера — в журнале HA). "
                    "Войдите заново: Настройки → «Коммуналка» → Газ → «Перенастроить».",
                )
        if self._flags.dead:
            # сессия мертва и сама не вошла: токеном больше не пользуемся, ждём вход владельца
            self.login_since = self.login_since or dt_util.now().date().isoformat()
        if reauth:
            self.entry.async_start_reauth(self.hass)

    async def async_keepalive(self, _now: Any = None) -> None:
        """Пульс между часовыми опросами: один лёгкий GET, если токеном давно не пользовались.

        Сессия кабинета, похоже, гаснет от простоя. Только когда последний опрос успешен или идёт
        ожидание после 401: когда запись уже просит вход владельца, токеном больше не пользуемся.
        """
        if not self._flags.pulse_allowed(self.autologin_running):
            return  # идёт самостоятельный вход или он не удался: мёртвым токеном не стучим
        if not self.last_update_success and self._auth_fail_since is None:
            return
        if not session.keepalive_due(self._api.last_ok_at, dt_util.utcnow()):
            return
        try:
            if self._chat_id is not None:
                await self._api.ping_chat(self._chat_id)  # как сайт: ответ продлевает сессию
            else:
                await self._api.get_customers()
            self._keep_renewed_token()
            if self._auth_fail_since is not None:
                _LOGGER.warning("Кабинет: сессия ожила сама через %s мин после первого 401 — вход не нужен",
                                session.minutes(dt_util.utcnow() - self._auth_fail_since))
                self._auth_fail_since = None
                if not self.last_update_success:
                    await self.async_request_refresh()
            _LOGGER.debug("Кабинет: пульс прошёл; %s; продлений сервером: %s; %s",
                          session.token_report(self._token_since, self._api.last_ok_at, dt_util.utcnow()),
                          self._api.renewals, self._api.cookie_note())
        except CabinetAuthError as err:
            now = dt_util.utcnow()
            self._auth_fail_since = self._auth_fail_since or now
            _LOGGER.warning(
                "Кабинет: пульс — токен отклонён (%s); %s; %s; 401 подряд %s мин из %s",
                err,
                session.token_report(self._token_since, self._api.last_ok_at, now),
                self._api.cookie_note(),
                session.minutes(now - self._auth_fail_since),
                session.AUTH_GRACE.seconds // 60,
            )
            if session.give_up(self._auth_fail_since, now):
                await self.async_refresh()  # опрос получит 401 и переведёт запись во «вход заново»
        except CabinetApiError as err:
            _LOGGER.debug("Кабинет: пульс не прошёл: %s", err)

    # ---- история → длинная статистика ----

    async def _collect_months(self, cid: int | str) -> list[dict[str, Any]]:
        """Помесячные строки ОСВ за всю историю.

        Закрытые месяцы берём из кэша; из кабинета — текущий и прошлый месяц.
        Полный обход назад — при пустом кэше и раз в FULL_REFRESH_DAYS.
        """
        today = dt.date.today()
        months = self._cache["months"]
        full_at = self._cache.get("full_at")
        full = not months or not full_at or (
            today - dt.date.fromisoformat(full_at)
        ).days >= FULL_REFRESH_DAYS
        recent = osv.recent_keys(today, 2)
        year, month = today.year, today.month
        empty = 0
        for _ in range(MAX_MONTHS):
            if not full and osv.period_key(year, month) not in recent:
                break
            batch = await self._api.get_m_accounts(cid, month, year)
            if batch:
                empty = 0
                for row in batch:
                    period = osv.row_period(row)
                    if period is not None:
                        months.setdefault(osv.period_key(*period), {})["row"] = osv.slim_row(row)
            else:
                empty += 1
                if empty >= MAX_EMPTY_MONTHS:
                    break
            year, month = osv.prev_month(year, month)
            await asyncio.sleep(REQUEST_PAUSE)
        if full:
            self._cache["full_at"] = today.isoformat()
        return [m["row"] for _key, m in sorted(months.items()) if m.get("row")]

    async def _collect_readings(self, cid: int | str) -> int:
        """История показаний счётчика по месяцам (как страница «Счётчик»). Закрытые месяцы — один раз."""
        if self._meters_id is None:
            _LOGGER.debug("Кабинет: id счётчика неизвестен — показания пропущены")
            return 0
        recent = osv.recent_keys(dt.date.today(), 2)
        fetched = 0
        for key, m in sorted(self._cache["months"].items(), reverse=True):
            if key not in recent and "readings" in m:
                continue
            year, month = int(key[:4]), int(key[5:7])
            try:
                data = await self._api.get_readings_month(cid, self._meters_id, month, year)
                await asyncio.sleep(REQUEST_PAUSE)
            except CabinetAuthError as err:
                # показания — необязательная часть: отказ (401/403) не должен срывать
                # импорт статистики; смерть токена и так поймает часовой опрос
                _LOGGER.warning("Кабинет: показания не загружены (%s) — пропускаю", err)
                break
            except CabinetApiError as err:
                _LOGGER.debug("Кабинет: показания за %s недоступны: %s", key, err)
                continue
            rows = osv.as_list(data)
            if rows and not self._reading_fields_logged:
                # только имена полей — для сверки разбора, без значений
                _LOGGER.info("Кабинет: поля показаний: %s", sorted(rows[0]))
                self._reading_fields_logged = True
            m["readings"] = forecast.slim_readings(rows)
            fetched += 1
        return fetched

    async def _collect_scales(self) -> int:
        """Расчёт по шкалам тарифа (2 запроса на месяц). Закрытые месяцы — один раз."""
        recent = osv.recent_keys(dt.date.today(), 2)
        fetched = 0
        for key, m in sorted(self._cache["months"].items(), reverse=True):
            mid = (m.get("row") or {}).get("id")
            if mid is None:
                continue
            if key not in recent and m.get("scales_id") == mid and "rates" in m:
                continue
            try:
                rates = await self._api.get_gas_rate(mid)
                await asyncio.sleep(REQUEST_PAUSE)
                groups = await self._api.get_gas_rate_tariff(mid)
                await asyncio.sleep(REQUEST_PAUSE)
            except CabinetAuthError:
                raise
            except CabinetApiError as err:
                _LOGGER.debug("Кабинет: шкалы за %s недоступны: %s", key, err)
                continue
            m["rates"] = osv.slim_rates(rates)
            m["groups"] = osv.slim_groups(groups)
            m["scales_id"] = mid
            fetched += 1
        return fetched

    async def _collect_payments(self, cid: int | str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for kind, path in EP_PAYMENTS.items():
            try:
                for row in await self._api.get_payments(path, cid):
                    if isinstance(row, dict):
                        row[history.CHANNEL_KEY] = kind  # канал для подписи в списке
                        rows.append(row)
            except CabinetApiError as err:
                _LOGGER.debug("Кабинет: %s недоступен: %s", path, err)
        return rows

    async def _async_update_statistics(self, key: Any, cid: int | str) -> None:
        """Скачать всю историю и перестроить статистику для графиков и «Энергии»."""
        async with self._statistics_lock:
            try:
                m_rows = await self._collect_months(cid)
                payments = await self._collect_payments(cid)
                scales_fetched = await self._collect_scales()
                readings_fetched = await self._collect_readings(cid)
            except (CabinetApiError, CabinetAuthError) as err:
                _LOGGER.warning("Кабинет: история не обновлена: %s", err)
                self._save_cache()  # что успели скачать — не терять
                return
            self._rebuild_osv()
            self._save_cache()

            consumption = history.monthly_consumption(m_rows)
            accruals = history.monthly_accruals(m_rows)
            paid = history.daily_payments(payments)
            # «Энергия» — по дням: суточный расход из показаний (итог месяца = ОСВ),
            # начисление месяца разложено по дням пропорционально расходу
            gas_daily = history.daily_consumption(self.readings, consumption)
            accruals_daily = history.daily_spread(accruals, gas_daily)
            self._paid_daily = paid
            self.gas_daily = gas_daily

            try:
                await self._import(
                    self.consumption_statistic_id,
                    "Газ: расход",
                    VolumeConverter.UNIT_CLASS,
                    UnitOfVolume.CUBIC_METERS,
                    gas_daily,
                    3,
                )
                await self._import(
                    self.accruals_statistic_id,
                    "Газ: начислено",
                    None,
                    UNIT_CURRENCY,
                    accruals_daily,
                    2,
                )
                await self._import(
                    self.payments_statistic_id,
                    "Газ: оплаты",
                    None,
                    UNIT_CURRENCY,
                    paid,
                    2,
                )
            except Exception:  # noqa: BLE001 — статистика не должна ломать сенсоры
                _LOGGER.exception("Кабинет: импорт статистики не удался")
                return

            self._statistics_key = key
            self._history = {
                "months": len(consumption),
                "gas_days": len(gas_daily),
                "payment_days": len(paid),
                "first_month": consumption[0][0].isoformat() if consumption else None,
                "last_month": consumption[-1][0].isoformat() if consumption else None,
                "payments": history.payment_list(payments),
                "years": history.year_table(consumption, accruals, paid),
            }
            if self.data is not None:
                self.forecast = self._build_forecast(self.data.get("customer"))
                self.data["history"] = self._history
                self.data["forecast"] = self.forecast
                self.data["readings"] = self.readings
                self.async_update_listeners()
            _LOGGER.info(
                "Кабинет: история — %s месяцев расхода (%s дней в статистике), %s дней оплат, "
                "ОСВ %s мес. (шкал скачано: %s), показаний: %s (месяцев скачано: %s)",
                len(consumption),
                len(gas_daily),
                len(paid),
                len(self.osv_months),
                scales_fetched,
                len(self.readings),
                readings_fetched,
            )

    async def _import(
        self,
        statistic_id: str,
        name: str,
        unit_class: str | None,
        unit: str,
        points: list[tuple[dt.date, float]],
        digits: int,
    ) -> None:
        """Записать по одной точке на дату (локальная полночь) с нарастающей суммой."""
        if not points:
            return
        tz = dt_util.get_default_time_zone()
        starts = [
            dt_util.as_utc(datetime.combine(day, time.min, tzinfo=tz)) for day, _ in points
        ]
        running = await get_instance(self.hass).async_add_executor_job(
            self._sum_before, statistic_id, starts[0]
        )
        rows: list[StatisticData] = []
        for start, (_day, value) in zip(starts, points):
            running += value
            rows.append(
                StatisticData(start=start, state=round(value, digits), sum=round(running, digits))
            )
        async_add_external_statistics(
            self.hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=name,
                source=DOMAIN,
                statistic_id=statistic_id,
                unit_class=unit_class,
                unit_of_measurement=unit,
            ),
            rows,
        )

    def _sum_before(self, statistic_id: str, first_start: datetime) -> float:
        """Сумма последней строки до перестраиваемого диапазона — для непрерывности."""
        stats = statistics_during_period(
            self.hass,
            first_start - ANCHOR_LOOKBACK,
            first_start,
            {statistic_id},
            "hour",
            None,
            {"sum"},
        )
        rows = stats.get(statistic_id) or []
        return float(rows[-1].get("sum") or 0) if rows else 0.0


def _load_solver() -> Any:
    """Распознаватель капчи (в executor). Без файла весов или numpy — None: при смерти сессии сразу пуш."""
    try:
        from .captcha_solver import CaptchaSolver

        return CaptchaSolver()
    except Exception as err:  # noqa: BLE001 — ImportError, нет файла, испорчен файл
        _LOGGER.warning("Газ: распознаватель капчи недоступен (%s) — при смерти сессии капча придёт пушем", err)
        return None


def _pick_customer(
    customers: list[dict[str, Any]], customers_id: Any
) -> dict[str, Any]:
    if customers_id is not None:
        for c in customers:
            if str(c.get("id")) == str(customers_id):
                return c
    return customers[0]
