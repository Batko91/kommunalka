"""Сенсоры воды. Личные данные профиля (ФИО, паспорт, ИНН, адрес, телефон) сюда не попадают."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..entity import device_info, prefixed
from .coordinator import WaterCoordinator

CURRENCY = "UZS"
PER_M3 = "UZS/m³"


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def _month(data: dict[str, Any], offset: int) -> dict[str, Any]:
    """Строка месяца: 0 — текущий, -1 — прошлый."""
    first = dt_util.now().date().replace(day=1)
    for _ in range(-offset):
        first = (first - timedelta(days=1)).replace(day=1)
    return next((m for m in data.get("months") or [] if m["start"] == first), {})


def _year(data: dict[str, Any], key: str) -> float | None:
    year = dt_util.now().year
    vals = [m[key] for m in data.get("months") or [] if m["start"].year == year and m.get(key) is not None]
    return round(sum(vals), 3) if vals else None


def _profile(key: str) -> Callable[[dict[str, Any]], Any]:
    return lambda d: (d.get("profile") or {}).get(key)


def _months_attrs(d: dict[str, Any]) -> dict[str, Any]:
    return {"months": [{**{k: _iso(v) for k, v in m.items() if k != "start"}} for m in (d.get("months") or [])[-36:]]}


def _meter_attrs(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "meters": [{k: _iso(v) for k, v in m.items()} for m in d.get("meters") or []],
        "last_reading_date": _iso(d.get("last_reading_day")),
        "reading_due": d.get("reading_due"),
        "history": [{"date": _iso(r["date"]), "value": r["value"], "status": r["status"]}
                    for r in (d.get("readings") or [])[-24:]],
        "intervals": [{"from": _iso(i["from"]), "to": _iso(i["to"]), "m3": i["m3"], "days": i["days"]}
                      for i in (d.get("intervals") or [])[-12:]],
    }


def _forecast(key: str) -> Callable[[dict[str, Any]], Any]:
    return lambda d: (d.get("forecast") or {}).get(key)


def _forecast_attrs(d: dict[str, Any]) -> dict[str, Any]:
    fc = d.get("forecast") or {}
    return {"months": fc.get("months") or [], "trend": fc.get("trend"), "tariff": fc.get("tariff"),
            "paid_12m": fc.get("paid_12m"), "avg_payment_12m": fc.get("avg_payment_12m"),
            "balance_in_12m": fc.get("balance_in_12m"), "method": fc.get("method"), "model": fc.get("model")}


@dataclass(frozen=True, kw_only=True)
class WaterSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None


MONEY = {"native_unit_of_measurement": CURRENCY, "device_class": SensorDeviceClass.MONETARY}
VOLUME = {"native_unit_of_measurement": UnitOfVolume.CUBIC_METERS, "device_class": SensorDeviceClass.WATER}

SENSORS: tuple[WaterSensorDescription, ...] = (
    WaterSensorDescription(key="balance", icon="mdi:cash", **MONEY, state_class=SensorStateClass.TOTAL,
                           value_fn=_profile("balance"),
                           attrs_fn=lambda d: {"status": (d.get("profile") or {}).get("balance_status")}),
    WaterSensorDescription(key="tariff_price", icon="mdi:tag", native_unit_of_measurement=PER_M3,
                           value_fn=_profile("tariff")),
    WaterSensorDescription(key="month_water", icon="mdi:water", **VOLUME,
                           value_fn=lambda d: _month(d, 0).get("m3_total")),
    WaterSensorDescription(key="month_charge", icon="mdi:receipt-text", **MONEY,
                           value_fn=lambda d: _month(d, 0).get("charged")),
    WaterSensorDescription(key="last_month_water", icon="mdi:water-outline", **VOLUME,
                           value_fn=lambda d: _month(d, -1).get("m3_total")),
    WaterSensorDescription(key="last_month_charge", icon="mdi:receipt-text-outline", **MONEY,
                           value_fn=lambda d: _month(d, -1).get("charged")),
    WaterSensorDescription(key="year_water", icon="mdi:calendar", **VOLUME,
                           value_fn=lambda d: _year(d, "m3_total"), attrs_fn=_months_attrs),
    WaterSensorDescription(key="year_charge", icon="mdi:calendar-text", **MONEY,
                           value_fn=lambda d: _year(d, "charged")),
    WaterSensorDescription(key="year_payments", icon="mdi:cash-check", **MONEY,
                           value_fn=lambda d: _year(d, "paid")),
    WaterSensorDescription(key="last_payment", icon="mdi:cash-plus", **MONEY,
                           value_fn=_profile("last_payment"),
                           attrs_fn=lambda d: {"via": (d.get("profile") or {}).get("last_payment_via"),
                                               "payments": [{k: _iso(v) for k, v in p.items()}
                                                            for p in (d.get("payments") or [])[:10]]}),
    WaterSensorDescription(key="last_payment_date", icon="mdi:calendar-check", device_class=SensorDeviceClass.DATE,
                           value_fn=_profile("last_payment_date")),
    WaterSensorDescription(key="meter_reading", icon="mdi:counter", **VOLUME,
                           value_fn=lambda d: (d.get("last_reading") or {}).get("value"), attrs_fn=_meter_attrs),
    WaterSensorDescription(key="last_reading_date", icon="mdi:calendar-clock", device_class=SensorDeviceClass.DATE,
                           value_fn=lambda d: d.get("last_reading_day")),
    WaterSensorDescription(key="inspect_until", icon="mdi:shield-check", device_class=SensorDeviceClass.DATE,
                           value_fn=lambda d: min((m["inspect_until"] for m in d.get("meters") or []
                                                   if m.get("inspect_until")), default=None)),
    WaterSensorDescription(key="forecast_month_cost", icon="mdi:crystal-ball", **MONEY,
                           value_fn=lambda d: ((d.get("forecast") or {}).get("current") or {}).get("cost")),
    WaterSensorDescription(key="forecast_year_cost", icon="mdi:calendar-arrow-right", **MONEY,
                           value_fn=_forecast("total_12m_cost"), attrs_fn=_forecast_attrs),
    WaterSensorDescription(key="forecast_year_water", icon="mdi:water-sync", **VOLUME,
                           value_fn=_forecast("total_12m_units")),
    WaterSensorDescription(key="balance_enough_until", icon="mdi:calendar-end", device_class=SensorDeviceClass.DATE,
                           value_fn=lambda d: date.fromisoformat(v) if (v := (d.get("forecast") or {}).get("enough_until")) else None),
    WaterSensorDescription(key="recommended_payment", icon="mdi:cash-fast", **MONEY,
                           value_fn=_forecast("recommended_payment")),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: WaterCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(WaterSensor(coordinator, prefixed(d, "water"), entry) for d in SENSORS)


class WaterSensor(CoordinatorEntity[WaterCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"months", "meters", "history", "intervals", "payments", "tariff", "model"})
    entity_description: WaterSensorDescription

    def __init__(self, coordinator: WaterCoordinator, description: WaterSensorDescription, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = device_info(entry)

    @property
    def native_value(self) -> Any:
        if not self.coordinator.data:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not self.coordinator.data or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)
