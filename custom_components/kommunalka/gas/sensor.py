"""Сенсоры газа."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import parsing
from .const import DOMAIN, UNIT_CURRENCY
from .coordinator import HududgazCabinetCoordinator
from ..entity import prefixed
from .entity import CabinetEntity


@dataclass(frozen=True, kw_only=True)
class CabinetSensor(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None


def _history(data: dict[str, Any]) -> dict[str, Any]:
    h = data.get("history")
    return h if isinstance(h, dict) else {}


def _payments_attrs(data: dict[str, Any]) -> dict[str, Any]:
    return {"payments": _history(data).get("payments") or []}


def _years_attrs(data: dict[str, Any]) -> dict[str, Any]:
    h = _history(data)
    return {
        "years": h.get("years") or {},
        "first_month": h.get("first_month"),
        "last_month": h.get("last_month"),
        "months": h.get("months"),
        "payment_days": h.get("payment_days"),
    }


def _fc(data: dict[str, Any]) -> dict[str, Any]:
    f = data.get("forecast")
    return f if isinstance(f, dict) else {}


def _tariff(data: dict[str, Any]) -> dict[str, Any]:
    return _fc(data).get("tariff") or {}


def _enough_until(data: dict[str, Any]) -> date | None:
    v = _fc(data).get("enough_until")
    return date.fromisoformat(v) if v else None


def _current_attrs(data: dict[str, Any]) -> dict[str, Any]:
    cur = _fc(data).get("current") or {}
    return {
        "period": cur.get("name"),
        "season": cur.get("season"),
        "last_year_units": cur.get("last_year_units"),
        "basis": cur.get("basis"),
        "trend": _fc(data).get("trend"),
    }


def _year_attrs(data: dict[str, Any]) -> dict[str, Any]:
    f = _fc(data)
    return {
        "months": f.get("months") or [],
        "trend": f.get("trend"),
        "paid_12m": f.get("paid_12m"),
        "avg_payment_12m": f.get("avg_payment_12m"),
        "balance_in_12m": f.get("balance_in_12m"),
        "method": f.get("method"),
        "model": f.get("model"),
    }


def _tariff_attrs(data: dict[str, Any]) -> dict[str, Any]:
    t = _tariff(data)
    return {
        "season_now": t.get("season_now"),
        "tier_now": t.get("tier_now"),
        "used_this_month": t.get("used_this_month"),
        "winter": t.get("winter"),
        "summer": t.get("summer"),
        "winter_months": t.get("winter_months"),
        "tariff_history": _fc(data).get("tariff_history") or [],
    }


def _readings_attrs(data: dict[str, Any]) -> dict[str, Any]:
    r = data.get("readings") or []
    return {"readings": list(reversed(r))[:24], "readings_total": len(r)}


def _autologin(data: dict[str, Any]) -> dict[str, Any]:
    a = data.get("autologin")
    return a if isinstance(a, dict) else {}


def _autologin_at(data: dict[str, Any]) -> datetime | None:
    at = _autologin(data).get("at")
    return datetime.fromisoformat(at) if at else None


def _autologin_attrs(data: dict[str, Any]) -> dict[str, Any]:
    a = _autologin(data)
    return {k: a.get(k) for k in ("attempts", "captchas", "via", "manual")} if a else {}


def _daily(data: dict[str, Any]) -> dict[str, Any]:
    return _fc(data).get("readings_daily") or {}


SENSORS: tuple[CabinetSensor, ...] = (
    CabinetSensor(
        key="balance",
        translation_key="balance",
        native_unit_of_measurement=UNIT_CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        value_fn=parsing.balance,
        attrs_fn=parsing.balance_attrs,
    ),
    CabinetSensor(
        key="last_payment",
        translation_key="last_payment",
        native_unit_of_measurement=UNIT_CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        value_fn=parsing.last_payment,
        attrs_fn=_payments_attrs,
    ),
    CabinetSensor(
        key="last_payment_date",
        translation_key="last_payment_date",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=parsing.last_payment_date,
    ),
    CabinetSensor(
        key="accrued_this_month",
        translation_key="accrued_this_month",
        native_unit_of_measurement=UNIT_CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        value_fn=parsing.accrued_this_month,
        attrs_fn=parsing.month_details,
    ),
    CabinetSensor(
        key="paid_this_month",
        translation_key="paid_this_month",
        native_unit_of_measurement=UNIT_CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        value_fn=parsing.paid_this_month,
    ),
    CabinetSensor(
        key="used_gas_this_month",
        translation_key="used_gas_this_month",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        device_class=SensorDeviceClass.GAS,
        state_class=SensorStateClass.TOTAL,
        value_fn=parsing.used_gas_this_month,
        attrs_fn=_years_attrs,
    ),
    CabinetSensor(
        key="meter_reading",
        translation_key="meter_reading",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        device_class=SensorDeviceClass.GAS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=parsing.meter_reading,
        attrs_fn=_readings_attrs,
    ),
    CabinetSensor(
        key="meter_last_check",
        translation_key="meter_last_check",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=parsing.meter_last_check,
    ),
    CabinetSensor(
        key="forecast_month_gas",
        translation_key="forecast_month_gas",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        device_class=SensorDeviceClass.GAS,
        icon="mdi:crystal-ball",
        value_fn=lambda d: (_fc(d).get("current") or {}).get("units"),
        attrs_fn=_current_attrs,
    ),
    CabinetSensor(
        key="forecast_month_cost",
        translation_key="forecast_month_cost",
        native_unit_of_measurement=UNIT_CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        icon="mdi:crystal-ball",
        value_fn=lambda d: (_fc(d).get("current") or {}).get("cost"),
    ),
    CabinetSensor(
        key="forecast_year_gas",
        translation_key="forecast_year_gas",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        device_class=SensorDeviceClass.GAS,
        icon="mdi:calendar-clock",
        value_fn=lambda d: _fc(d).get("total_12m_units"),
    ),
    CabinetSensor(
        key="forecast_year_cost",
        translation_key="forecast_year_cost",
        native_unit_of_measurement=UNIT_CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        icon="mdi:calendar-clock",
        value_fn=lambda d: _fc(d).get("total_12m_cost"),
        attrs_fn=_year_attrs,
    ),
    CabinetSensor(
        key="balance_enough_until",
        translation_key="balance_enough_until",
        device_class=SensorDeviceClass.DATE,
        icon="mdi:calendar-end",
        value_fn=_enough_until,
        attrs_fn=lambda d: {"months": _fc(d).get("enough_months")},
    ),
    CabinetSensor(
        key="recommended_payment",
        translation_key="recommended_payment",
        native_unit_of_measurement=UNIT_CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        icon="mdi:cash-check",
        value_fn=lambda d: _fc(d).get("recommended_payment"),
    ),
    CabinetSensor(
        key="tariff_price",
        translation_key="tariff_price",
        native_unit_of_measurement="UZS/m³",
        icon="mdi:cash-multiple",
        value_fn=lambda d: _tariff(d).get("price_now"),
        attrs_fn=_tariff_attrs,
    ),
    CabinetSensor(
        key="tariff_tier_limit",
        translation_key="tariff_tier_limit",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        icon="mdi:stairs-up",
        value_fn=lambda d: _tariff(d).get("tier_end"),
    ),
    CabinetSensor(
        key="tariff_remaining",
        translation_key="tariff_remaining",
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        icon="mdi:arrow-collapse-right",
        value_fn=lambda d: _tariff(d).get("remaining"),
    ),
    CabinetSensor(
        key="readings_daily",
        translation_key="readings_daily",
        native_unit_of_measurement="m³/d",
        icon="mdi:speedometer",
        value_fn=lambda d: _daily(d).get("m3_per_day"),
        attrs_fn=lambda d: {k: _daily(d).get(k) for k in ("from", "to", "days")},
    ),
    # газ входит сама (1.6.0): когда и как вошла в последний раз
    CabinetSensor(
        key="autologin_last",
        translation_key="autologin_last",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:robot-outline",
        value_fn=_autologin_at,
        attrs_fn=_autologin_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: HududgazCabinetCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SensorEntity] = [CabinetSensorEntity(coordinator, entry, prefixed(d, "gas")) for d in SENSORS]
    entities.append(OsvSensor(coordinator, entry))
    async_add_entities(entities)


class CabinetSensorEntity(CabinetEntity, SensorEntity):
    # таблицы большие и меняются раз в день — в базу состояний не пишем
    _unrecorded_attributes = frozenset(
        {"payments", "years", "months", "tariff_history", "readings", "basis", "model"}
    )

    entity_description: CabinetSensor

    def __init__(
        self,
        coordinator: HududgazCabinetCoordinator,
        entry: ConfigEntry,
        description: CabinetSensor,
    ) -> None:
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data or {}
        try:
            return self.entity_description.value_fn(data)
        except Exception:  # noqa: BLE001
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        if fn is None:
            return None
        try:
            return fn(self.coordinator.data or {}) or None
        except Exception:  # noqa: BLE001
            return None


class OsvSensor(CabinetEntity, SensorEntity):
    """ОСВ за месяц, выбранный в select «ОСВ: год/месяц»: состояние — «Ноябрь 2026»,
    атрибут osv — вся страница ОСВ (сальдо, начисления, шкалы, оплаты)."""

    _attr_translation_key = "gas_osv"
    _attr_icon = "mdi:wallet-outline"
    _unrecorded_attributes = frozenset({"osv"})

    def __init__(self, coordinator: HududgazCabinetCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "osv")

    @property
    def native_value(self) -> str:
        from .osv import MONTHS_RU

        c = self.coordinator
        return f"{MONTHS_RU[c.selected_month - 1]} {c.selected_year}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        first = next(iter(c.osv_months), None)
        return {
            "osv": c.selected_osv(),
            "first_period": first,
            "months_available": len(c.osv_months),
        }
