"""Сенсоры хаба: оповещения, вход, пеня, погода и модели, Navien, сверка, фон дома.

Прицеплены к устройству своей записи («Газ» или «Свет»), значения берут из хаба (hub.py).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature, UnitOfTime, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_UTILITY, UTILITY_GAS
from .core import alerts
from .gas.const import UNIT_CURRENCY
from .entity import device_info, prefixed
from .hub import KommunalkaHub, get_hub

CURRENCY = UNIT_CURRENCY


@dataclass(frozen=True, kw_only=True)
class HubSensor(SensorEntityDescription):
    value_fn: Callable[[KommunalkaHub, str], Any]
    attrs_fn: Callable[[KommunalkaHub, str], dict[str, Any] | None] | None = None
    utilities: tuple[str, ...] = ("gas", "power")


def _found(hub: KommunalkaHub, u: str) -> dict[str, Any]:
    return hub.found.get(u) or {}


def _cache(hub: KommunalkaHub, u: str) -> dict[str, Any]:
    return hub.models_cache.get(u) or {}


def _fit(hub: KommunalkaHub, u: str, key: str = "fit") -> dict[str, Any]:
    return _cache(hub, u).get(key) or {}


def _snap(hub: KommunalkaHub, u: str) -> dict[str, Any]:
    return hub.snapshots.get(u) or {}


def _alerts_attrs(hub: KommunalkaHub, u: str) -> dict[str, Any]:
    return {
        "alerts": hub.records_for(u),
        "history": [h for h in hub.alert_state.get("history", []) if h.get("utility") == u],
    }


def _penalty(hub: KommunalkaHub, u: str) -> float | None:
    bal = _snap(hub, u).get("balance")
    return None if bal is None else alerts.penalty(bal, date.today())


def _last_anomaly(hub: KommunalkaHub, u: str) -> str | None:
    hist = [h for h in hub.alert_state.get("history", []) if h.get("utility") == u and h.get("kind") in ("anomaly", "rule")]
    return hist[0]["key"].split(":", 2)[2][-10:] if hist else None


def _temp_yesterday(hub: KommunalkaHub, _u: str) -> float | None:
    days = hub.weather.get("days") or {}
    return days[max(days)] if days else None


def _weather_attrs(hub: KommunalkaHub, _u: str) -> dict[str, Any]:
    days = hub.weather.get("days") or {}
    return {
        "date": max(days) if days else None,
        "forecast": hub.weather.get("forecast") or {},
        "history_from": min(days) if days else None,
        "history_days": len(days),
        "source": "Open-Meteo (координаты дома, округлены до 0,1°)",
    }


def _model_attrs(hub: KommunalkaHub, u: str) -> dict[str, Any]:
    fit = _fit(hub, u)
    return {
        "t_base": fit.get("t_base"), "b": fit.get("b"), "h": fit.get("h"), "cv_rmse": fit.get("cv_rmse"),
        "r2": fit.get("r2"), "days": fit.get("n"), "from": fit.get("from"), "to": fit.get("to"),
        "seasons": _cache(hub, u).get("seasons") or {},
        "month": _cache(hub, u).get("month"),
    }


def _split(hub: KommunalkaHub, u: str, key: str) -> dict[str, Any]:
    return _found(hub, u).get(key) or {}


def _anomaly_attrs(hub: KommunalkaHub, u: str) -> dict[str, Any]:
    c = _cache(hub, u)
    return {
        "recent": _found(hub, u).get("anomalies") or [],
        "rules": _found(hub, u).get("rule_events") or [],
        "backtest_per_year": c.get("backtest") or {},
        "backtest_rules_per_year": c.get("backtest_rules") or {},
    }


def _reconcile(hub: KommunalkaHub, u: str) -> dict[str, Any]:
    return _found(hub, u).get("reconcile") or {}


SENSORS: tuple[HubSensor, ...] = (
    HubSensor(key="alerts_active", icon="mdi:bell-alert", state_class=SensorStateClass.MEASUREMENT,
              utilities=("gas", "power", "water"),
              value_fn=lambda h, u: len(h.records_for(u)), attrs_fn=_alerts_attrs),
    HubSensor(key="login_ok", icon="mdi:account-key", device_class=SensorDeviceClass.ENUM,
              options=["ok", "login_required"], utilities=("gas", "power", "water"),
              value_fn=lambda h, u: "login_required" if _snap(h, u).get("login_required") else "ok"),
    HubSensor(key="penalty_estimate", icon="mdi:cash-clock", native_unit_of_measurement=CURRENCY,
              device_class=SensorDeviceClass.MONETARY, utilities=("gas", "power", "water"), value_fn=_penalty),
    HubSensor(key="anomaly_last", icon="mdi:chart-bell-curve", value_fn=_last_anomaly, attrs_fn=_anomaly_attrs),
    HubSensor(key="reconcile_last", icon="mdi:scale-balance", native_unit_of_measurement="%",
              value_fn=lambda h, u: (_reconcile(h, u).get("last") or {}).get("percent"),
              attrs_fn=lambda h, u: {"period": (_reconcile(h, u).get("last") or {}).get("period"),
                                     "checked": _reconcile(h, u).get("checked"),
                                     "mismatched": _reconcile(h, u).get("mismatched"),
                                     "mismatches": _reconcile(h, u).get("mismatches") or []}),
    # ---- газ: погода и модель ----
    HubSensor(key="weather_temperature", utilities=("gas",), device_class=SensorDeviceClass.TEMPERATURE,
              native_unit_of_measurement=UnitOfTemperature.CELSIUS, value_fn=_temp_yesterday, attrs_fn=_weather_attrs),
    HubSensor(key="model_heat_rate", utilities=("gas",), icon="mdi:home-thermometer",
              native_unit_of_measurement="m³/°C·d", value_fn=lambda h, u: _fit(h, u).get("h"), attrs_fn=_model_attrs),
    HubSensor(key="model_base_load", utilities=("gas",), icon="mdi:water-boiler",
              native_unit_of_measurement="m³/d", value_fn=lambda h, u: _fit(h, u).get("b")),
    HubSensor(key="model_balance_temp", utilities=("gas",), icon="mdi:thermometer-lines",
              native_unit_of_measurement=UnitOfTemperature.CELSIUS, device_class=SensorDeviceClass.TEMPERATURE,
              value_fn=lambda h, u: _fit(h, u).get("t_base")),
    HubSensor(key="model_error", utilities=("gas",), icon="mdi:target", native_unit_of_measurement="%",
              value_fn=lambda h, u: _fit(h, u).get("cv_rmse")),
    HubSensor(key="normalized_year", utilities=("gas",), icon="mdi:calendar-sync",
              native_unit_of_measurement=UnitOfVolume.CUBIC_METERS, value_fn=lambda h, u: _cache(h, u).get("nac")),
    HubSensor(key="change_without_weather", utilities=("gas",), icon="mdi:trending-up", native_unit_of_measurement="%",
              value_fn=lambda h, u: (_cache(h, u).get("change") or {}).get("percent"),
              attrs_fn=lambda h, u: _cache(h, u).get("change") or {}),
    HubSensor(key="forecast_month_weather", utilities=("gas",), icon="mdi:weather-snowy-heavy",
              native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
              value_fn=lambda h, u: _split(h, u, "weather_month").get("units"),
              attrs_fn=lambda h, u: _split(h, u, "weather_month")),
    HubSensor(key="heating_month", utilities=("gas",), icon="mdi:radiator",
              native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
              value_fn=lambda h, u: _split(h, u, "split_month").get("heating"),
              attrs_fn=lambda h, u: {"month": _split(h, u, "split_month"), "year": _split(h, u, "split_year")}),
    HubSensor(key="base_month", utilities=("gas",), icon="mdi:stove",
              native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
              value_fn=lambda h, u: _split(h, u, "split_month").get("base")),
    HubSensor(key="heating_share_year", utilities=("gas",), icon="mdi:chart-donut", native_unit_of_measurement="%",
              value_fn=lambda h, u: _split(h, u, "split_year").get("heating_share")),
    HubSensor(key="navien_gas_per_hour", utilities=("gas",), icon="mdi:fire",
              native_unit_of_measurement="m³/h", value_fn=lambda h, u: (h.navien_rate() or {}).get("m3_per_hour"),
              attrs_fn=lambda h, u: {**(h.navien_rate() or {}), "flame_entity": h.settings.get("flame_entity")}),
    HubSensor(key="flame_hours_yesterday", utilities=("gas",), icon="mdi:fire-circle",
              native_unit_of_measurement=UnitOfTime.HOURS, device_class=SensorDeviceClass.DURATION,
              value_fn=lambda h, u: (h.navien.get("days") or {}).get(max(h.navien.get("days") or {"": None})),
              attrs_fn=lambda h, u: {"days": dict(sorted((h.navien.get("days") or {}).items())[-31:])}),
    # ---- свет ----
    HubSensor(key="baseload", utilities=("power",), icon="mdi:home-lightning-bolt", native_unit_of_measurement="W",
              device_class=SensorDeviceClass.POWER, value_fn=lambda h, u: _found(h, u).get("baseload_w"),
              attrs_fn=lambda h, u: _found(h, u).get("growth") or {}),
    HubSensor(key="cooling_rate", utilities=("power",), icon="mdi:air-conditioner",
              native_unit_of_measurement="kWh/°C·d", value_fn=lambda h, u: _fit(h, u, "summer_fit").get("h"),
              attrs_fn=lambda h, u: _fit(h, u, "summer_fit")),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = get_hub(hass)
    if hub is None:
        return
    utility = entry.data.get(CONF_UTILITY)
    async_add_entities(
        HubSensorEntity(hub, entry, prefixed(d, utility)) for d in SENSORS if utility in d.utilities
    )


class HubSensorEntity(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _unrecorded_attributes = frozenset(
        {"alerts", "history", "forecast", "seasons", "recent", "rules", "backtest_per_year",
         "backtest_rules_per_year", "mismatches", "days", "month", "year"}
    )
    entity_description: HubSensor

    def __init__(self, hub: KommunalkaHub, entry: ConfigEntry, description: HubSensor) -> None:
        self._hub = hub
        self._utility = entry.data.get(CONF_UTILITY) or UTILITY_GAS
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._hub.async_add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> Any:
        try:
            return self.entity_description.value_fn(self._hub, self._utility)
        except Exception:  # noqa: BLE001
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        if fn is None:
            return None
        try:
            return fn(self._hub, self._utility)
        except Exception:  # noqa: BLE001
            return None
