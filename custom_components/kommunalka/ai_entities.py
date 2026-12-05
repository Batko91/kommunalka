"""Сущности ИИ: «ИИ: разбор» и кнопка «Разобрать сейчас» (по одной), «ИИ: план месяца» и «ИИ-прогноз на месяц»
(на услугу).

Создаются, только когда в «Настроить» → «ИИ» выбран ИИ-помощник; ИИ-прогноз — только с флажком.
Разбор и кнопка — у первой записи по порядку газ → свет → вода (ai_host).
Ненужные теперь сущности ИИ своей записи убираются из реестра (_drop) — как будто ИИ и не включали.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .ai import ai_settings
from .const import CONF_UTILITY, DOMAIN, UTILITY_POWER
from .core.ai_digest import UTILITIES
from .entity import device_info
from .hub import KommunalkaHub, get_hub

ANALYSIS_UID = f"{DOMAIN}_ai_analysis"
BUTTON_UID = f"{DOMAIN}_ai_analyze"


def ai_host(hass: HomeAssistant) -> str | None:
    entries = [e for e in hass.config_entries.async_entries(DOMAIN) if not e.disabled_by]
    for u in UTILITIES:
        for e in entries:
            if e.data.get(CONF_UTILITY) == u:
                return e.entry_id
    return None


def _drop(hass: HomeAssistant, entry: ConfigEntry, domain: str, uids: Iterable[str]) -> None:
    """Убрать из реестра сущности ИИ этой записи, которые сейчас не создаются (ИИ выключили, сняли флажок
    ИИ-прогноза, разбор переехал к другой записи): иначе они висят «недоступными», а панель рисует вкладку «ИИ».
    Только перечисленные unique_id ИИ и только если сущность числится за этой записью: общий разбор и кнопку,
    уже переехавшие к другой записи, и любые не-ИИ сущности (кнопка воды «Передать показание») не трогаем."""
    reg = er.async_get(hass)
    for uid in uids:
        entity_id = reg.async_get_entity_id(domain, DOMAIN, uid)
        known = reg.async_get(entity_id) if entity_id else None
        if known is not None and known.config_entry_id == entry.entry_id:
            reg.async_remove(known.entity_id)


async def async_setup_sensors(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    hub = get_hub(hass)
    settings = ai_settings(hass)
    ents: list[SensorEntity] = []
    if hub is not None and settings.get("entity"):
        utility = entry.data.get(CONF_UTILITY)
        ents.append(AIPlanSensor(hub, entry, utility))
        if settings.get("forecast"):
            ents.append(AIForecastSensor(hub, entry, utility))
        if ai_host(hass) == entry.entry_id:
            ents.append(AIAnalysisSensor(hub, entry))
    made = {e.unique_id for e in ents}
    _drop(hass, entry, "sensor", (uid for uid in (f"{entry.entry_id}_ai_plan", f"{entry.entry_id}_ai_forecast",
                                                  ANALYSIS_UID) if uid not in made))
    if ents:
        add(ents)


async def async_setup_buttons(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    hub = get_hub(hass)
    if hub is not None and ai_settings(hass).get("entity") and ai_host(hass) == entry.entry_id:
        add([AIAnalyzeButton(hub, entry)])
    else:
        _drop(hass, entry, "button", (BUTTON_UID,))


class _AIEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: KommunalkaHub, entry: ConfigEntry) -> None:
        self._hub = hub
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._hub.async_add_listener(self.async_write_ha_state))

    def _result(self) -> dict[str, Any]:
        r = self._hub.ai.state.get("result")
        return r if isinstance(r, dict) else {}

    def _part(self, utility: str) -> dict[str, Any]:
        return (self._result().get("utilities") or {}).get(utility) or {}


class AIAnalysisSensor(_AIEntity, SensorEntity):
    _attr_translation_key = "ai_analysis"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:robot-outline"
    _unrecorded_attributes = frozenset({"summary", "important_text", "utilities", "warnings", "error", "sent_keys"})

    def __init__(self, hub: KommunalkaHub, entry: ConfigEntry) -> None:
        super().__init__(hub, entry)
        self._attr_unique_id = ANALYSIS_UID

    @property
    def native_value(self) -> Any:
        at = self._hub.ai.state.get("at")
        return dt_util.parse_datetime(at) if at else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r, st = self._result(), self._hub.ai.state
        return {
            "summary": r.get("summary") or "",
            "important": bool(r.get("important")),
            "important_text": r.get("important_text") or "",
            "utilities": {u: {k: p.get(k) for k in ("comment", "tier_note", "tips")}
                          for u, p in (r.get("utilities") or {}).items()},
            "warnings": r.get("warnings") or [],
            "error": st.get("error") or "",
            "ai_entity": st.get("entity") or "",
            "running": self._hub.ai.running,
            "sent_keys": st.get("sent_keys") or [],
        }


class AIPlanSensor(_AIEntity, SensorEntity):
    _attr_icon = "mdi:target"
    _unrecorded_attributes = frozenset({"comment", "tips", "tier_note"})  # текст ИИ — в базу не пишем

    def __init__(self, hub: KommunalkaHub, entry: ConfigEntry, utility: str) -> None:
        super().__init__(hub, entry)
        self._utility = utility
        self._attr_unique_id = f"{entry.entry_id}_ai_plan"
        self._attr_translation_key = f"{utility}_ai_plan"
        self._attr_native_unit_of_measurement = (
            UnitOfEnergy.KILO_WATT_HOUR if utility == UTILITY_POWER else UnitOfVolume.CUBIC_METERS)

    @property
    def native_value(self) -> Any:
        return self._part(self._utility).get("plan_units")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        p = self._part(self._utility)
        return {k: p.get(k) for k in ("plan_sum", "per_day_units", "tier_note", "comment", "tips")}


class AIForecastSensor(_AIEntity, SensorEntity):
    _attr_icon = "mdi:crystal-ball"
    _unrecorded_attributes = frozenset({"ai_why", "forecast_note"})  # текст ИИ — в базу не пишем

    def __init__(self, hub: KommunalkaHub, entry: ConfigEntry, utility: str) -> None:
        super().__init__(hub, entry)
        self._utility = utility
        self._attr_unique_id = f"{entry.entry_id}_ai_forecast"
        self._attr_translation_key = f"{utility}_ai_forecast"
        self._attr_native_unit_of_measurement = (
            UnitOfEnergy.KILO_WATT_HOUR if utility == UTILITY_POWER else UnitOfVolume.CUBIC_METERS)

    @property
    def native_value(self) -> Any:
        return self._part(self._utility).get("ai_month_units")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        p = self._part(self._utility)
        fc = (self._hub.snapshots.get(self._utility) or {}).get("forecast") or {}
        return {
            "ai_year_units": p.get("ai_year_units"),
            "ai_why": p.get("ai_why") or "",
            "forecast_note": p.get("forecast_note") or "",
            "our_month_units": (fc.get("current") or {}).get("units"),
            "our_year_units": fc.get("total_12m_units"),
        }


class AIAnalyzeButton(_AIEntity, ButtonEntity):
    _attr_translation_key = "ai_analyze"
    _attr_icon = "mdi:robot"

    def __init__(self, hub: KommunalkaHub, entry: ConfigEntry) -> None:
        super().__init__(hub, entry)
        self._attr_unique_id = BUTTON_UID

    async def async_press(self) -> None:
        await self._hub.ai.async_run()
