"""Сенсоры света (HET.uz)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from ..entity import device_info, prefixed
from .const import DOMAIN, PAYMENTS_IN_ATTRIBUTES, UNIT_CURRENCY
from .coordinator import HetUzDataUpdateCoordinator, HetUzHistoryCoordinator
from .history import (
    TIYIN_PER_SUM,
    WH_PER_KWH,
    export_totals,
    month_start,
    month_tiers,
    parse_date,
    tier_price,
)


@dataclass(frozen=True, kw_only=True)
class HetUzSensorEntityDescription(SensorEntityDescription):
    """Describe a HET.uz sensor entity."""

    value_key: str
    transform: Callable[[Any], Any] | None = None


def _divide(value: Any, divisor: float) -> float | None:
    """Divide API integer value, returning None for null inputs."""
    if value is None:
        return None
    return float(value) / divisor


SENSOR_TYPES: tuple[HetUzSensorEntityDescription, ...] = (
    HetUzSensorEntityDescription(
        key="balance",
        translation_key="balance",
        value_key="balance",
        transform=lambda v: _divide(v, 100),
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UNIT_CURRENCY,
    ),
    HetUzSensorEntityDescription(
        key="last_crawl_reading",
        translation_key="last_crawl_reading",
        value_key="lastCrawlReading",
        transform=lambda v: _divide(v, 1000),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    HetUzSensorEntityDescription(
        key="last_crawl_date",
        translation_key="last_crawl_date",
        value_key="lastCrawlDate",
    ),
    HetUzSensorEntityDescription(
        key="last_payment",
        translation_key="last_payment",
        value_key="lastPayment",
        transform=lambda v: _divide(v, 100),
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UNIT_CURRENCY,
    ),
    HetUzSensorEntityDescription(
        key="last_payment_date",
        translation_key="last_payment_date",
        value_key="lastPaymentDate",
    ),
    HetUzSensorEntityDescription(
        key="current_month_calc_kwh",
        translation_key="current_month_calc_kwh",
        value_key="currentMonthCalcKwh",
        transform=lambda v: _divide(v, 1000),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    HetUzSensorEntityDescription(
        key="current_month_calc_sum",
        translation_key="current_month_calc_sum",
        value_key="currentMonthCalcSum",
        transform=lambda v: _divide(v, 100),
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UNIT_CURRENCY,
    ),
    HetUzSensorEntityDescription(
        key="eco_current_month_calc_kwh",
        translation_key="eco_current_month_calc_kwh",
        value_key="ecoCurrentMonthCalcKwh",
        transform=lambda v: _divide(v, 1000),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
)


@dataclass(frozen=True, kw_only=True)
class HetUzHistorySensorEntityDescription(SensorEntityDescription):
    """A sensor computed from history data (history) and the current state (state)."""

    value_fn: Callable[[dict[str, Any], dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None


def _month_kwh(month: dict[str, Any] | None) -> float | None:
    if not month or month.get("totalCalcKwh") is None:
        return None
    return round(month["totalCalcKwh"] / WH_PER_KWH, 3)


def _month_sum(month: dict[str, Any] | None) -> float | None:
    if not month or month.get("totalSum") is None:
        return None
    return round(month["totalSum"] / TIYIN_PER_SUM, 2)


def _current_kwh(state: dict[str, Any]) -> float:
    return (state.get("currentMonthCalcKwh") or 0) / WH_PER_KWH


def _open_month_counted(history: dict[str, Any], state: dict[str, Any]) -> bool:
    """The current month is not yet in the closed-month list (normal case)."""
    current = (state.get("currentPeriod") or "")[:7]
    return bool(current) and all(m["period"][:7] != current for m in history.get("year_months", []))


def _year_kwh(history: dict[str, Any], state: dict[str, Any]) -> float:
    total = sum(_month_kwh(m) or 0 for m in history.get("year_months", []))
    if _open_month_counted(history, state):
        total += _current_kwh(state)
    return round(total, 3)


def _year_sum(history: dict[str, Any], state: dict[str, Any]) -> float:
    total = sum(_month_sum(m) or 0 for m in history.get("year_months", []))
    if _open_month_counted(history, state):
        total += (state.get("currentMonthCalcSum") or 0) / TIYIN_PER_SUM
    return round(total, 2)


def _tariff_price(history: dict[str, Any], state: dict[str, Any]) -> float | None:
    return tier_price(month_tiers(history.get("tiers_month") or {}), _current_kwh(state))


def _tariff_attrs(history: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    month = history.get("tiers_month") or {}
    tiers = month_tiers(month)
    used = _current_kwh(state)
    next_end = next((t.end for t in tiers if t.end is not None and used < t.end), None)
    return {
        "tiers_from_month": (month.get("period") or "")[:7] or None,
        "steps": [{"from_kwh": t.start, "to_kwh": t.end, "price": t.price} for t in tiers],
        "month_kwh": round(used, 3),
        "kwh_to_next_step": None if next_end is None else round(next_end - used, 3),
    }


def _last_month_attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
    month = history.get("last_month") or {}
    steps = (
        month.get("newMonthlyTariffAndSpendedKwhs")
        or month.get("oldMonthlyTariffAndSpendedKwhs")
        or []
    )
    return {
        "month": (month.get("period") or "")[:7] or None,
        "steps": [
            {
                "price": s.get("tarifPrice", 0) / TIYIN_PER_SUM,
                "kwh": round((s.get("consumedKwh") or 0) / WH_PER_KWH, 3),
                "sum": round((s.get("totalSumByTariff") or 0) / TIYIN_PER_SUM, 2),
            }
            for s in steps
        ],
    }


def _year_attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
    return {
        "months": [
            {"month": m["period"][:7], "kwh": _month_kwh(m), "sum": _month_sum(m)}
            for m in history.get("year_months", [])
        ]
    }


def _payments_in(history: dict[str, Any], prefix: str) -> float:
    return round(sum(p["amount"] for p in history.get("payments", []) if p["date"].startswith(prefix)), 2)


def _this_month_prefix(state: dict[str, Any]) -> str:
    return (state.get("currentPeriod") or "")[:7] or "?"


def _this_year_prefix(state: dict[str, Any]) -> str:
    return (state.get("currentPeriod") or "")[:4] or "?"


def _payments_attrs(history: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    year = [p for p in history.get("payments", []) if p["date"].startswith(_this_year_prefix(state))]
    return {"count": len(year), "last_payments": year[:PAYMENTS_IN_ATTRIBUTES]}


def _yesterday(history: dict[str, Any], _state: dict[str, Any]) -> float | None:
    day = history.get("yesterday")
    return None if day is None else round(day.kwh, 3)


def _yesterday_attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
    day = history.get("yesterday")
    return {} if day is None else {"date": day.day.isoformat(), "cost": round(day.cost, 2)}


def _full(history: dict[str, Any]) -> dict[str, Any]:
    return history.get("full") or {}


def _loaded_to(history: dict[str, Any], _state: dict[str, Any]) -> date | None:
    last = _full(history).get("last_day")
    return date.fromisoformat(last) if last else None


def _loaded_attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
    full = _full(history)
    return {"first_month": full.get("first_month"), "years": full.get("years") or {}}


def _year_ago(period: str) -> Callable[[dict[str, Any], dict[str, Any]], Any]:
    def value(history: dict[str, Any], _state: dict[str, Any]) -> float | None:
        return ((_full(history).get("compare") or {}).get(period) or {}).get("prev_kwh")

    return value


def _year_ago_attrs(period: str) -> Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]:
    def attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
        return dict((_full(history).get("compare") or {}).get(period) or {})

    return attrs


def _fc(history: dict[str, Any]) -> dict[str, Any]:
    f = history.get("forecast")
    return f if isinstance(f, dict) else {}


def _fc_current(history: dict[str, Any]) -> dict[str, Any]:
    return _fc(history).get("current") or {}


def _fc_current_attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
    cur = _fc_current(history)
    return {
        "period": cur.get("name"),
        "so_far": cur.get("so_far"),
        "last_year_units": cur.get("last_year_units"),
        "basis": cur.get("basis"),
        "trend": _fc(history).get("trend"),
    }


def _fc_year_attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
    f = _fc(history)
    return {
        "months": f.get("months") or [],
        "trend": f.get("trend"),
        "paid_12m": f.get("paid_12m"),
        "avg_payment_12m": f.get("avg_payment_12m"),
        "balance_in_12m": f.get("balance_in_12m"),
        "tiers": (f.get("tariff") or {}).get("tiers"),
        "method": f.get("method"),
        "model": f.get("model"),
    }


def _fc_enough_until(history: dict[str, Any], _state: dict[str, Any]) -> date | None:
    v = _fc(history).get("enough_until")
    return date.fromisoformat(v) if v else None


def _export(history: dict[str, Any]) -> dict[str, Any]:
    exp = history.get("export")
    return exp if isinstance(exp, dict) else {}


def _export_totals(history: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """Отдано в сеть: прошлый месяц и с начала года (закрытые месяцы + текущий из кабинета)."""
    period = state.get("currentPeriod")
    current = month_start(parse_date(period)) if period else dt_util.now().date().replace(day=1)
    raw = state.get("ecoCurrentMonthCalcKwh")
    return export_totals(_export(history).get("months") or [], current, None if raw is None else raw / WH_PER_KWH)


def _export_yesterday(history: dict[str, Any], _state: dict[str, Any]) -> float | None:
    day = _export(history).get("yesterday")
    return None if day is None else round(day.kwh, 3)


def _export_yesterday_attrs(history: dict[str, Any], _state: dict[str, Any]) -> dict[str, Any]:
    day = _export(history).get("yesterday")
    return {} if day is None else {"date": day.day.isoformat()}


def _export_last_month(history: dict[str, Any], state: dict[str, Any]) -> float | None:
    return (_export_totals(history, state)["last_month"] or {}).get("kwh")


def _export_last_month_attrs(history: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    return {"month": (_export_totals(history, state)["last_month"] or {}).get("month")}


def _export_year(history: dict[str, Any], state: dict[str, Any]) -> float | None:
    if not _export(history):
        return None
    return _export_totals(history, state)["year"]


def _export_year_attrs(history: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    return {"months": _export_totals(history, state)["year_months"]}


HISTORY_SENSOR_TYPES: tuple[HetUzHistorySensorEntityDescription, ...] = (
    HetUzHistorySensorEntityDescription(
        key="current_tariff_price",
        translation_key="current_tariff_price",
        native_unit_of_measurement=f"{UNIT_CURRENCY}/{UnitOfEnergy.KILO_WATT_HOUR}",
        value_fn=_tariff_price,
        attrs_fn=_tariff_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="yesterday_consumption",
        translation_key="yesterday_consumption",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=_yesterday,
        attrs_fn=_yesterday_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="last_month_consumption",
        translation_key="last_month_consumption",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda h, _s: _month_kwh(h.get("last_month")),
        attrs_fn=_last_month_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="last_month_charge",
        translation_key="last_month_charge",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=UNIT_CURRENCY,
        value_fn=lambda h, _s: _month_sum(h.get("last_month")),
        attrs_fn=_last_month_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="year_consumption",
        translation_key="year_consumption",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=_year_kwh,
        attrs_fn=_year_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="year_charge",
        translation_key="year_charge",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=UNIT_CURRENCY,
        value_fn=_year_sum,
        attrs_fn=_year_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="month_payments",
        translation_key="month_payments",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=UNIT_CURRENCY,
        value_fn=lambda h, s: _payments_in(h, _this_month_prefix(s)),
    ),
    HetUzHistorySensorEntityDescription(
        key="year_payments",
        translation_key="year_payments",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=UNIT_CURRENCY,
        value_fn=lambda h, s: _payments_in(h, _this_year_prefix(s)),
        attrs_fn=_payments_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="history_loaded_to",
        translation_key="history_loaded_to",
        device_class=SensorDeviceClass.DATE,
        value_fn=_loaded_to,
        attrs_fn=_loaded_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="month_to_date_year_ago",
        translation_key="month_to_date_year_ago",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=_year_ago("month"),
        attrs_fn=_year_ago_attrs("month"),
    ),
    HetUzHistorySensorEntityDescription(
        key="year_to_date_year_ago",
        translation_key="year_to_date_year_ago",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=_year_ago("year"),
        attrs_fn=_year_ago_attrs("year"),
    ),
    HetUzHistorySensorEntityDescription(
        key="forecast_month_energy",
        translation_key="forecast_month_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        icon="mdi:crystal-ball",
        value_fn=lambda h, _s: _fc_current(h).get("units"),
        attrs_fn=_fc_current_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="forecast_month_cost",
        translation_key="forecast_month_cost",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=UNIT_CURRENCY,
        icon="mdi:crystal-ball",
        value_fn=lambda h, _s: _fc_current(h).get("cost"),
    ),
    HetUzHistorySensorEntityDescription(
        key="forecast_year_energy",
        translation_key="forecast_year_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        icon="mdi:calendar-clock",
        value_fn=lambda h, _s: _fc(h).get("total_12m_units"),
    ),
    HetUzHistorySensorEntityDescription(
        key="forecast_year_cost",
        translation_key="forecast_year_cost",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=UNIT_CURRENCY,
        icon="mdi:calendar-clock",
        value_fn=lambda h, _s: _fc(h).get("total_12m_cost"),
        attrs_fn=_fc_year_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="balance_enough_until",
        translation_key="balance_enough_until",
        device_class=SensorDeviceClass.DATE,
        icon="mdi:calendar-end",
        value_fn=_fc_enough_until,
        attrs_fn=lambda h, _s: {"months": _fc(h).get("enough_months")},
    ),
    HetUzHistorySensorEntityDescription(
        key="recommended_payment",
        translation_key="recommended_payment",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=UNIT_CURRENCY,
        icon="mdi:cash-check",
        value_fn=lambda h, _s: _fc(h).get("recommended_payment"),
    ),
)

# Только у счетов с отдачей в сеть (солнечные панели): у остальных эти сенсоры не создаются.
EXPORT_SENSOR_TYPES: tuple[HetUzHistorySensorEntityDescription, ...] = (
    HetUzHistorySensorEntityDescription(
        key="export_yesterday",
        translation_key="export_yesterday",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        icon="mdi:solar-power",
        value_fn=_export_yesterday,
        attrs_fn=_export_yesterday_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="export_last_month",
        translation_key="export_last_month",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        icon="mdi:solar-power",
        value_fn=_export_last_month,
        attrs_fn=_export_last_month_attrs,
    ),
    HetUzHistorySensorEntityDescription(
        key="export_year",
        translation_key="export_year",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        icon="mdi:solar-power",
        value_fn=_export_year,
        attrs_fn=_export_year_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HET.uz sensors from a config entry."""
    coordinator: HetUzDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities: list[SensorEntity] = [
        HetUzSensor(coordinator, prefixed(description, "power"), entry)
        for description in SENSOR_TYPES
    ]
    history: HetUzHistoryCoordinator | None = getattr(coordinator, "history", None)
    if history is not None:
        entities.extend(
            HetUzHistorySensor(history, coordinator, prefixed(description, "power"), entry)
            for description in HISTORY_SENSOR_TYPES
        )
        history.export_entities = history.has_export
        if history.has_export:
            entities.extend(
                HetUzHistorySensor(history, coordinator, prefixed(description, "power"), entry)
                for description in EXPORT_SENSOR_TYPES
            )
    async_add_entities(entities)


class HetUzSensor(CoordinatorEntity[HetUzDataUpdateCoordinator], SensorEntity):
    """Representation of a HET.uz sensor."""

    entity_description: HetUzSensorEntityDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HetUzDataUpdateCoordinator,
        description: HetUzSensorEntityDescription,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = device_info(entry)

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        if not self.coordinator.data:
            return None

        raw_value = self.coordinator.data.get(self.entity_description.value_key)
        if raw_value is None:
            return None

        if self.entity_description.transform:
            return self.entity_description.transform(raw_value)

        return raw_value


class HetUzHistorySensor(CoordinatorEntity[HetUzHistoryCoordinator], SensorEntity):
    """A HET.uz sensor from bills, payments and daily readings."""

    entity_description: HetUzHistorySensorEntityDescription
    _attr_has_entity_name = True
    # Tables and payment lists are for the dashboard, not for the state history database.
    _unrecorded_attributes = frozenset({"years", "last_payments", "months", "steps", "basis", "model"})

    def __init__(
        self,
        history: HetUzHistoryCoordinator,
        state: HetUzDataUpdateCoordinator,
        description: HetUzHistorySensorEntityDescription,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(history)
        self._state_coordinator = state
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        """Also refresh when the current-month state changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._state_coordinator.async_add_listener(self._handle_coordinator_update)
        )

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        return self.entity_description.value_fn(
            self.coordinator.data or {}, self._state_coordinator.data or {}
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return details such as tariff steps, months or recent payments."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(
            self.coordinator.data or {}, self._state_coordinator.data or {}
        )
