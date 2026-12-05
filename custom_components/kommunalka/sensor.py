"""Сенсоры: газ, свет или вода — по типу записи."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ai_entities, hub_sensor
from .const import CONF_UTILITY, UTILITY_GAS, UTILITY_WATER
from .gas import sensor as gas_sensor
from .power import sensor as power_sensor
from .water import sensor as water_sensor


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    utility = entry.data.get(CONF_UTILITY)
    module = gas_sensor if utility == UTILITY_GAS else water_sensor if utility == UTILITY_WATER else power_sensor
    await module.async_setup_entry(hass, entry, async_add_entities)
    await hub_sensor.async_setup_entry(hass, entry, async_add_entities)
    await ai_entities.async_setup_sensors(hass, entry, async_add_entities)
