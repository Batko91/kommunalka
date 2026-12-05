"""Вода: опрос кабинета cabinet.uzsuv.uz, статистика и передача показаний.

Раз в час: профиль (баланс, тариф), сальдо по месяцам, начисления месяцев (кэш в .storage —
кабинет отдаёт их по одному месяцу), счётчики, история показаний, платежи.
Пропуск протух: если в записи есть PIN — входим заново сами, иначе «нужен вход» (код из SMS).
Показания передаются ТОЛЬКО по команде владельца: кнопка на панели или действие
kommunalka.send_water_reading.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_add_external_statistics, statistics_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from ..const import DOMAIN
from . import forecast as water_forecast
from . import parse
from .api import UzsuvApi, WaterApiError, WaterAuthError, WaterServerError
from .const import CONF_ACCOUNT, CONF_PIN, CONF_TOKEN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)
CACHE_VERSION = 1
ANCHOR_LOOKBACK = timedelta(days=400)

READING_ERRORS = {
    "not_number": "Введите показание числом.",
    "not_integer": "Только целые кубометры: цифры чёрного цвета, без красных.",
    "less_than_last": "Показание {value} м³ меньше прошлого ({last} м³).",
    "too_big": ("Скачок {delta} м³ с прошлого показания ({last} м³) — похоже на лишнюю цифру. "
                "Если всё верно, передайте через действие «Вода: передать показание» с отметкой «Да, проверил»."),
}


class WaterCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Один лицевой счёт воды."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name="kommunalka water", update_interval=SCAN_INTERVAL,
                         config_entry=entry)
        self.entry = entry
        self._account: str = entry.data[CONF_ACCOUNT]
        self._api = UzsuvApi(async_get_clientsession(hass), token=entry.data.get(CONF_TOKEN))
        prefix = entry.entry_id.lower()
        self.consumption_statistic_id = f"{DOMAIN}:{prefix}_water_consumption"
        self.accruals_statistic_id = f"{DOMAIN}:{prefix}_accruals"
        self.payments_statistic_id = f"{DOMAIN}:{prefix}_payments"
        self._store: Store[dict[str, Any]] = Store(hass, CACHE_VERSION, f"{DOMAIN}.{entry.entry_id}.water")
        self._details: dict[int, dict[str, Any]] = {}  # prd_id -> {"sig": [...], "data": CHRG_DTL}
        self._stats_key: Any = None
        self._send_lock = asyncio.Lock()
        self.login_since: str | None = None
        self.pending: dict[Any, Any] = {}  # loc_id -> показание из поля на панели (до нажатия кнопки)
        self._weather: dict[str, Any] | None = None  # модель прогноза от хаба (по показаниям счётчика)

    async def async_load_cache(self) -> None:
        raw = await self._store.async_load() or {}
        self._details = {int(k): v for k, v in (raw.get("details") or {}).items()}

    # ---------- опрос ----------

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            try:
                data = await self._fetch()
            except WaterAuthError:
                if not await self._relogin():
                    raise
                data = await self._fetch()
        except WaterAuthError as err:
            self.login_since = self.login_since or dt_util.now().date().isoformat()
            _LOGGER.warning("Вода: кабинет не принял пропуск — нужен вход (код из SMS)")
            raise ConfigEntryAuthFailed(str(err)) from err
        except WaterApiError as err:
            raise UpdateFailed(str(err)) from err
        self.login_since = None
        self._keep_token()
        return data

    async def _relogin(self) -> bool:
        """Сами входим заново, если владелец задал PIN (с кодом из SMS так нельзя)."""
        pin = self.entry.data.get(CONF_PIN)
        if not pin:
            return False
        try:
            await self._api.login_pin(self._account, pin)
        except WaterApiError as err:
            _LOGGER.warning("Вода: повторный вход по PIN не удался: %s", err)
            return False
        _LOGGER.info("Вода: пропуск протух, вошли заново по PIN")
        return True

    @callback
    def _keep_token(self) -> None:
        token = self._api.token
        if token and token != self.entry.data.get(CONF_TOKEN):
            self.hass.config_entries.async_update_entry(self.entry, data={**self.entry.data, CONF_TOKEN: token})

    async def _fetch(self) -> dict[str, Any]:
        profile = await self._api.profile()
        saldo = await self._api.saldo()
        meters_raw = await self._api.meters() if profile.get("cmd") == 2 else {}
        reads_raw = await self._api.readings()
        try:
            payments = await self._api.payments(self._account)
        except WaterAuthError:
            raise
        except WaterApiError as err:
            _LOGGER.debug("Вода: платежи не получены: %s", err)
            payments = []
        await self._refresh_details(saldo, profile.get("cprd"))

        today = dt_util.now().date()
        pub = parse.profile_public(profile)
        months = parse.months(saldo, {k: v["data"] for k, v in self._details.items()})
        meters = parse.meters(meters_raw)
        reads = parse.readings(reads_raw)
        last = parse.last_reading(reads)
        last_day = parse.parse_day(meters_raw.get("rdt")) or (last["date"] if last else None)
        fc = self._build_forecast(months, pub, today)
        await self._update_statistics(months)
        return {
            "profile": pub,
            "months": months,
            "meters": meters,
            "meters_total": meters_raw.get("tot_rt"),
            "readings": reads,
            "intervals": parse.intervals(reads),
            "last_reading": last,
            "last_reading_day": last_day,
            "reading_due": parse.reading_due(last_day, today),
            "payments": [
                {"date": parse.parse_day(p.get("pdt")), "sum": parse.money(p.get("psum")),
                 "via": p.get("ptp"), "status": p.get("pst")}
                for p in payments
            ],
            "forecast": fc,
            "updated": dt_util.now().isoformat(timespec="minutes"),
        }

    async def _refresh_details(self, saldo: list[dict[str, Any]], current: Any) -> None:
        """Начисления месяцев: только новые и изменившиеся (и всегда текущий месяц)."""
        changed = False
        for row in saldo:
            try:
                prd = int(row.get("prd_id"))
            except (TypeError, ValueError):
                continue
            sig = [row.get("chrg"), row.get("corr")]
            cached = self._details.get(prd)
            if cached and cached.get("sig") == sig and str(prd) != str(current):
                continue
            try:
                detail = await self._api.charge(prd)
            except WaterAuthError:
                raise
            except WaterApiError as err:
                _LOGGER.debug("Вода: начисления %s не получены: %s", prd, err)
                continue
            if not cached or cached.get("data") != detail or cached.get("sig") != sig:
                changed = True
            self._details[prd] = {"sig": sig, "data": detail}
        if changed:
            await self._store.async_save({"details": {str(k): v for k, v in self._details.items()}})

    # ---------- статистика для «Энергии» ----------

    async def _update_statistics(self, months: list[dict[str, Any]]) -> None:
        key = tuple((m["period"], m["m3_total"], m["charged"], m["paid"]) for m in months)
        if key == self._stats_key or not months:
            return
        water = [(m["start"], m["m3_total"]) for m in months if m["m3_total"] is not None]
        await self._import(self.consumption_statistic_id, "Вода: расход по начислениям", water, 3, volume=True)
        await self._import(self.accruals_statistic_id, "Вода: начислено", [(m["start"], m["charged"]) for m in months], 2)
        await self._import(self.payments_statistic_id, "Вода: оплачено", [(m["start"], m["paid"]) for m in months], 2)
        self._stats_key = key
        _LOGGER.info("Вода: статистика за %s мес. записана", len(months))

    async def _import(self, statistic_id: str, name: str, points: list[tuple[date, float]], digits: int,
                      *, volume: bool = False) -> None:
        """По точке на 1-е число месяца (местная полночь), с нарастающей суммой."""
        if not points:
            return
        tz = dt_util.get_default_time_zone()
        starts = [dt_util.as_utc(datetime.combine(day, time.min, tzinfo=tz)) for day, _ in points]
        running = await get_instance(self.hass).async_add_executor_job(self._sum_before, statistic_id, starts[0])
        rows: list[StatisticData] = []
        for start, (_day, value) in zip(starts, points):
            running += value
            rows.append(StatisticData(start=start, state=round(value, digits), sum=round(running, digits)))
        async_add_external_statistics(
            self.hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE, has_sum=True, name=name, source=DOMAIN,
                statistic_id=statistic_id,
                unit_class=VolumeConverter.UNIT_CLASS if volume else None,
                unit_of_measurement=UnitOfVolume.CUBIC_METERS if volume else None,
            ),
            rows,
        )

    def _sum_before(self, statistic_id: str, first_start: datetime) -> float:
        stats = statistics_during_period(self.hass, first_start - ANCHOR_LOOKBACK, first_start,
                                         {statistic_id}, "hour", None, {"sum"})
        rows = stats.get(statistic_id) or []
        return float(rows[-1].get("sum") or 0) if rows else 0.0

    # ---------- для хаба (оповещения) ----------

    def _build_forecast(self, months: list[dict[str, Any]], pub: dict[str, Any], today: date) -> dict[str, Any]:
        paid_monthly = [(m["start"], m["paid"]) for m in months if m["paid"]]
        return water_forecast.build(months, today, balance=pub.get("balance"), tariff=pub.get("tariff"),
                                    paid_daily=paid_monthly, weather=self._weather)

    @callback
    def set_weather(self, weather: dict[str, Any] | None) -> None:
        """Модель «расход от температуры» от хаба (или None) → прогноз пересчитывается сразу."""
        self._weather = weather
        if self.data is not None:
            try:
                self.data["forecast"] = self._build_forecast(self.data.get("months") or [],
                                                             self.data.get("profile") or {}, dt_util.now().date())
            except Exception:  # noqa: BLE001 — прогноз не должен ломать сенсоры
                _LOGGER.exception("Вода: прогноз не посчитан")
                return
            self.async_update_listeners()

    def snapshot(self) -> dict[str, Any]:
        data = self.data or {}
        months = data.get("months") or []
        today = dt_util.now().date()
        prev = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        bill = next((m for m in months if m["start"] == prev), None)
        closed = None
        if bill and bill.get("m3_total") is not None:
            ago = next((m for m in months if m["start"] == prev.replace(year=prev.year - 1)), None)
            closed = {"period": prev.strftime("%Y-%m"), "units": bill["m3_total"], "cost": bill["charged"],
                      "paid": bill["paid"], "units_year_ago": ago.get("m3_total") if ago else None}
        cur = next((m for m in months if m["start"] == today.replace(day=1)), None)
        last = data.get("last_reading") or {}
        last_day = data.get("last_reading_day")
        return {
            "utility": "water",
            "login_required": self.login_since is not None,
            "login_since": self.login_since,
            "balance": (data.get("profile") or {}).get("balance"),
            "forecast": data.get("forecast") or {},
            "month_used": cur.get("m3_total") if cur else None,
            "closed_month": closed,
            "reading_due": parse.reading_due(last_day, today) if data else False,
            "intervals": data.get("intervals") or [],
            "month_rows": parse.month_rows(months),
            "last_reading": {"date": last_day.isoformat() if last_day else None, "value": last.get("value")},
        }

    # ---------- передача показаний (только по команде владельца) ----------

    async def async_send_reading(self, values: dict[Any, Any], *, force: bool = False) -> list[tuple[Any, int]]:
        meters = (self.data or {}).get("meters") or []
        if not meters:
            raise HomeAssistantError("В кабинете воды нет счётчика — передавать некуда.")
        out: list[tuple[Any, int]] = []
        for m in meters:
            if values.get(m["loc_id"]) is None:
                raise HomeAssistantError(f"Нет показания для счётчика «{m['location']}».")
            n, err = parse.check_reading(values[m["loc_id"]], m["reading"], force=force)
            if err:
                last, raw = m["reading"], values[m["loc_id"]]
                try:
                    shown = _m3(float(raw))
                    delta = _m3(float(raw) - float(last)) if last is not None else "?"
                except (TypeError, ValueError):
                    shown, delta = str(raw), "?"
                raise HomeAssistantError(READING_ERRORS[err].format(value=shown, last=_m3(last), delta=delta))
            out.append((m["loc_id"], n))
        async with self._send_lock:
            try:
                try:
                    await self._api.send_readings(dt_util.now().date(), out)
                except WaterAuthError:
                    if not await self._relogin():
                        raise
                    await self._api.send_readings(dt_util.now().date(), out)
            except WaterAuthError as err:
                raise HomeAssistantError("Кабинет воды просит войти заново — показание не передано.") from err
            except WaterServerError as err:
                raise HomeAssistantError(f"Кабинет не принял показание: {err}") from err
            except WaterApiError as err:
                raise HomeAssistantError(f"Показание не передано: {err}") from err
        self._keep_token()
        _LOGGER.info("Вода: показание передано — %s", ", ".join(f"{n} м³" for _, n in out))
        self.pending.clear()
        await self.async_request_refresh()
        return out


def _m3(value: Any) -> str:
    if value is None:
        return "—"
    return str(int(value)) if float(value) == int(value) else f"{value:g}"
