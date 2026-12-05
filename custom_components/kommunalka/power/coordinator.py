"""Data update coordinator for HET.uz."""

from __future__ import annotations

import logging
from typing import Any

import asyncio
from datetime import date, datetime, time, timedelta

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
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from . import forecast as power_forecast
from .api import HetUzApi, HetUzApiError, HetUzAuthError
from .const import (
    BALANCE_SIGN,
    CONF_LOGIN,
    CONF_PASSWORD,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    HISTORY_SCAN_INTERVAL,
    PAYMENTS_PAGE_SIZE,
    READINGS_PAGE_SIZE,
    RECENT_READINGS,
    STORAGE_AUTH,
)
from .history import (
    TIYIN_PER_SUM,
    WH_PER_KWH,
    compare_with_last_year,
    daily_consumption,
    daily_export,
    daily_payments,
    export_months,
    has_export,
    month_bills,
    month_rows,
    month_start,
    month_tiers,
    parse_date,
    payment_rows,
    price_days,
    year_table,
)

_LOGGER = logging.getLogger(__name__)

# Rows before a rebuilt range are looked up this far back (monthly series have one row a month).
ANCHOR_LOOKBACK = timedelta(days=400)


class HetUzDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for het.uz consumer state updates."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        self.entry = entry
        self.login_since: str | None = None  # пароль не принят с этой даты
        self.api = HetUzApi(
            login=entry.data[CONF_LOGIN],
            password=entry.data[CONF_PASSWORD],
            session=async_get_clientsession(hass),
        )
        self._auth_store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{STORAGE_AUTH}")

        scan_interval = entry.options.get(
            "scan_interval",
            int(DEFAULT_SCAN_INTERVAL.total_seconds()),
        )

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )

    async def _async_setup(self) -> None:
        """Load cached authentication token."""
        auth_data = await self._auth_store.async_load()
        if auth_data:
            self.api.update_auth_from_storage(auth_data)

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from the API."""
        try:
            data = await self.api.get_consumer_state()
        except HetUzAuthError as err:
            # пароль не принят (например, сменился после входа через ONE.ID) — оповещение «нужен вход»
            self.login_since = self.login_since or dt_util.now().date().isoformat()
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except HetUzApiError as err:
            raise UpdateFailed(str(err)) from err

        self.login_since = None
        await self._auth_store.async_save(self.api.get_auth_for_storage())
        return data

    async def async_shutdown(self) -> None:
        """Shutdown the coordinator."""
        await self.api.close()


class HetUzHistoryCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Bills by month, payments and daily readings; keeps long-term statistics for the Energy panel.

    On the first refresh after setup (and whenever a new reading, bill or payment appears)
    the whole history is downloaded in the background and turned into statistics and a
    month-by-year table.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: HetUzApi,
        state: HetUzDataUpdateCoordinator,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_history",
            update_interval=HISTORY_SCAN_INTERVAL,
            config_entry=entry,
        )
        self.api = api
        self.state = state
        prefix = entry.entry_id.lower()
        self.consumption_statistic_id = f"{DOMAIN}:{prefix}_energy_consumption"
        self.cost_statistic_id = f"{DOMAIN}:{prefix}_energy_cost"
        self.billed_statistic_id = f"{DOMAIN}:{prefix}_billed_energy"
        self.payments_statistic_id = f"{DOMAIN}:{prefix}_payments"
        self.export_statistic_id = f"{DOMAIN}:{prefix}_energy_export"
        # Отдача в сеть (солнечные панели): признак липкий — однажды увиденный, остаётся.
        # export_entities — созданы ли сенсоры отдачи (ставит sensor.py); False + отдача → перезагрузка записи.
        self.has_export = False
        self.export_entities: bool | None = None
        self._export_months: list[dict[str, Any]] = []
        self._statistics_key: tuple[Any, ...] | None = None
        self._statistics_lock = asyncio.Lock()
        self._full: dict[str, Any] | None = None
        # вся история счетов и оплат — для прогноза (до её загрузки — счета этого года)
        self._all_months: list[dict[str, Any]] = []
        self._paid_daily: list[tuple[date, float]] = []
        # для оповещений и моделей (hub.py)
        self.days_all: list[tuple[date, float]] = []
        self._weather: dict[str, Any] | None = None  # модель прогноза от хаба
        self.reading_dates: set[date] = set()

    async def _async_update_data(self) -> dict[str, Any]:
        today = dt_util.now().date()
        try:
            months = await self.api.get_monthly_by_tariff(today.year)
            if today.month == 1 or not months:
                months = await self.api.get_monthly_by_tariff(today.year - 1) + months
            recent = (await self.api.get_readings_page(0, RECENT_READINGS)).get("content") or []
            payments = await self._payments_since(date(today.year, 1, 1))
        except HetUzAuthError as err:
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except HetUzApiError as err:
            raise UpdateFailed(str(err)) from err

        months.sort(key=lambda month: month["period"])
        days = price_days(daily_consumption(recent), months)
        export = await self._export(today, recent)
        self.reading_dates |= {parse_date(r["readingDate"]) for r in recent if r.get("readingDate")}
        latest_reading = max((r.get("readingDate") or "" for r in recent), default="")
        latest_payment = max((p.get("createdAt") or p.get("paymentDate") or "" for p in payments), default="")
        key = (
            latest_reading,
            tuple((m["period"], m.get("totalSum")) for m in months),
            len(payments),
            latest_payment,
        )
        if key != self._statistics_key and not self._statistics_lock.locked():
            self.config_entry.async_create_background_task(
                self.hass, self._async_update_statistics(key, today), f"{DOMAIN}_statistics"
            )

        tiers_month = next((m for m in reversed(months) if month_tiers(m)), None)
        return {
            "months": months,
            "year_months": [m for m in months if parse_date(m["period"]).year == today.year],
            "last_month": months[-1] if months else None,
            "tiers_month": tiers_month,
            "yesterday": days[-1] if days else None,
            "payments": payment_rows(payments),
            "full": self._full,
            "_days": days,
            "forecast": self._forecast(today, days, months),
            "export": export,
        }

    async def _export(self, today: date, recent: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Отдача в сеть (солнечные панели): вчера — по показанию A−, по месяцам — со страницы кабинета.

        Только у счетов с отдачей; у остальных — None и ни одного лишнего запроса. Ошибка страницы
        по месяцам не ломает остальные сенсоры света: остаются прежние месяцы.
        """
        if not self.has_export and has_export(recent):
            self.has_export = True
            if self.export_entities is False:
                # сенсоров отдачи нет (панели появились после настройки) — создать их перезагрузкой записи
                _LOGGER.info("Свет: у счёта появилась отдача в сеть — запись перезагружается")
                self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
        if not self.has_export:
            return None
        try:
            rows = await self.api.get_eco_monthly(today.year)
            if today.month == 1:
                rows = await self.api.get_eco_monthly(today.year - 1) + rows
            self._export_months = export_months(rows)
        except (HetUzApiError, HetUzAuthError, TimeoutError) as err:
            _LOGGER.warning("Свет: отдача в сеть по месяцам не обновлена: %s", err)
        days = daily_export(recent)
        return {"yesterday": days[-1] if days else None, "months": self._export_months}

    def _forecast(
        self, today: date, days: list[Any], fallback_months: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Прогноз света по всей истории счетов (до её загрузки — по счетам этого года)."""
        state = self.state.data or {}
        raw = state.get("balance")
        balance = None if raw is None else raw / TIYIN_PER_SUM * BALANCE_SIGN
        open_month = self._open_month()
        this_month = today.replace(day=1)
        so_far = 0.0
        if open_month and month_start(parse_date(open_month["period"])) == this_month:
            so_far = open_month["kwh"]
        last_day = days[-1].day.day if days and month_start(days[-1].day) == this_month else 0
        try:
            return power_forecast.build(
                self._all_months or fallback_months,
                today,
                balance=balance,
                paid_daily=self._paid_daily,
                so_far=so_far,
                last_day=last_day,
                weather=self._weather,
            )
        except Exception:  # noqa: BLE001 — прогноз не должен ломать сенсоры
            _LOGGER.exception("Прогноз света не посчитан")
            return None

    @callback
    def set_weather(self, weather: dict[str, Any] | None) -> None:
        """Модель «расход от температуры» от хаба (или None) → прогноз пересчитывается сразу."""
        self._weather = weather
        if self.data is not None:
            today = dt_util.now().date()
            self.data["forecast"] = self._forecast(today, self.data.get("_days") or [], self.data.get("months") or [])
            self.async_update_listeners()

    def snapshot(self) -> dict[str, Any]:
        """Данные для оповещений и моделей (hub.py): только то, что уже есть в памяти."""
        data = self.data or {}
        state = self.state.data or {}
        today = dt_util.now().date()
        days = data.get("_days") or []
        last = [days[-1].day.isoformat()] if days else []
        if self._full and self._full.get("last_day"):
            last.append(self._full["last_day"])
        raw = state.get("balance")
        open_month = self._open_month()
        used = None
        if open_month and month_start(parse_date(open_month["period"])) == today.replace(day=1):
            used = open_month["kwh"]
        months = self._all_months or data.get("months") or []
        closed = None
        prev = month_start(today.replace(day=1) - timedelta(days=1))
        bill = next((m for m in months if month_start(parse_date(m["period"])) == prev), None)
        if bill and bill.get("totalCalcKwh") is not None:
            ago = next((m for m in months if month_start(parse_date(m["period"])) == prev.replace(year=prev.year - 1)), None)
            closed = {
                "period": prev.strftime("%Y-%m"),
                "units": bill["totalCalcKwh"] / WH_PER_KWH,
                "cost": (bill.get("totalSum") or 0) / TIYIN_PER_SUM,
                "paid": round(sum(v for d, v in self._paid_daily if month_start(d) == prev), 2),
                "units_year_ago": None if not ago or ago.get("totalCalcKwh") is None else ago["totalCalcKwh"] / WH_PER_KWH,
            }
        fc = data.get("forecast") or {}
        return {
            "utility": "power",
            "login_required": getattr(self.state, "login_since", None) is not None,
            "login_since": getattr(self.state, "login_since", None),
            "last_data": max(last) if last else None,
            "balance": None if raw is None else raw / TIYIN_PER_SUM * BALANCE_SIGN,
            "month_used": used,
            "price_now": (fc.get("tariff") or {}).get("price_now"),
            "forecast": fc,
            "closed_month": closed,
            "daily": self.days_all,
            "reading_dates": self.reading_dates,
            "months": months,
            "month_rows": month_rows(months, self._paid_daily),
            "export_months": ((data.get("export") or {}).get("months") or []),
        }

    async def _payments_since(self, start: date) -> list[dict[str, Any]]:
        """All payments from `start` on (pages are newest first)."""
        rows: list[dict[str, Any]] = []
        for page in range(50):
            data = await self.api.get_payments_page(page, PAYMENTS_PAGE_SIZE)
            content = data.get("content") or []
            rows.extend(content)
            dates = [parse_date(p["paymentDate"]) for p in content if p.get("paymentDate")]
            if data.get("last", True) or not content or (dates and min(dates) < start):
                break
        return [p for p in rows if p.get("paymentDate") and parse_date(p["paymentDate"]) >= start]

    def _open_month(self) -> dict[str, Any] | None:
        """The cabinet's running figures for the month that has no bill yet."""
        data = self.state.data or {}
        if not data.get("currentPeriod") or data.get("currentMonthCalcKwh") is None:
            return None
        return {
            "period": data["currentPeriod"],
            "kwh": data["currentMonthCalcKwh"] / WH_PER_KWH,
            "sum": (data.get("currentMonthCalcSum") or 0) / TIYIN_PER_SUM,
        }

    async def _async_update_statistics(self, key: tuple[Any, ...], today: date) -> None:
        """Download the whole history and rebuild statistics and the month-by-year table."""
        async with self._statistics_lock:
            try:
                readings: list[dict[str, Any]] = []
                for page in range(40):
                    data = await self.api.get_readings_page(page, READINGS_PAGE_SIZE)
                    content = data.get("content") or []
                    readings.extend(content)
                    if data.get("last", True) or not content:
                        break
                days = daily_consumption(readings)
                if not days:
                    return
                months: list[dict[str, Any]] = []
                for year in range(days[0].day.year, today.year + 1):
                    months.extend(await self.api.get_monthly_by_tariff(year))
                payments = await self._payments_since(date.min)
            except (HetUzApiError, HetUzAuthError) as err:
                _LOGGER.warning("HET.uz history not updated: %s", err)
                return

            priced = price_days(days, months)
            exported = daily_export(readings) if self.has_export or has_export(readings) else []
            self.days_all = [(d.day, d.kwh) for d in priced]
            self.reading_dates = {parse_date(r["readingDate"]) for r in readings if r.get("readingDate")}
            bills = month_bills(months, self._open_month())
            paid = daily_payments(payments)
            self._all_months = months
            self._paid_daily = list(paid.items())
            try:
                await self._import(
                    self.consumption_statistic_id,
                    "Свет: потребление",
                    True,
                    [(d.day, d.kwh) for d in priced],
                    3,
                )
                await self._import(
                    self.cost_statistic_id,
                    "Свет: стоимость",
                    False,
                    [(d.day, d.cost) for d in priced],
                    2,
                )
                await self._import(
                    self.billed_statistic_id,
                    "Свет: начислено кВт·ч (по счетам)",
                    True,
                    [(start, kwh) for start, (kwh, _sum) in bills.items()],
                    3,
                )
                await self._import(
                    self.payments_statistic_id,
                    "Свет: оплаты",
                    False,
                    list(paid.items()),
                    2,
                )
                if exported:
                    await self._import(
                        self.export_statistic_id,
                        "Свет: отдано в сеть",
                        True,
                        [(d.day, d.kwh) for d in exported],
                        3,
                    )
            except Exception:  # noqa: BLE001 - statistics must never break the sensors
                _LOGGER.exception("HET.uz statistics import failed")
                return

            self._full = {
                "first_month": priced[0].day.strftime("%Y-%m"),
                "last_day": priced[-1].day.isoformat(),
                "years": year_table(bills, priced, paid),
                "compare": compare_with_last_year(priced),
            }
            self._statistics_key = key
            if self.data is not None:
                self.data["full"] = self._full
                self.data["forecast"] = self._forecast(today, self.data.get("_days") or [], months)
                self.async_update_listeners()
            _LOGGER.info(
                "HET.uz history: %s days from %s to %s, %s bills, %s payment days",
                len(priced),
                priced[0].day,
                priced[-1].day,
                len(bills),
                len(paid),
            )

    async def _import(
        self,
        statistic_id: str,
        name: str,
        energy: bool,
        points: list[tuple[date, float]],
        digits: int,
    ) -> None:
        """Write one value per date (at local midnight) as a statistic with a running sum."""
        if not points:
            return
        tz = dt_util.get_default_time_zone()
        starts = [dt_util.as_utc(datetime.combine(day, time.min, tzinfo=tz)) for day, _ in points]
        running = await get_instance(self.hass).async_add_executor_job(
            self._sum_before, statistic_id, starts[0]
        )
        rows: list[StatisticData] = []
        for start, (_day, value) in zip(starts, points):
            running += value
            rows.append(StatisticData(start=start, state=round(value, digits), sum=round(running, digits)))
        async_add_external_statistics(
            self.hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=name,
                source=DOMAIN,
                statistic_id=statistic_id,
                unit_class=EnergyConverter.UNIT_CLASS if energy else None,
                unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR if energy else None,
            ),
            rows,
        )

    def _sum_before(self, statistic_id: str, first_start: datetime) -> float:
        """Sum of the last row before the rebuilt range, so older rows stay continuous."""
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
