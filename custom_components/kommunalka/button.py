"""Кнопки: у газа — «Войти заново»; у воды — «Передать показание»; у первой записи — «Разобрать сейчас (ИИ)», если ИИ включён."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ai_entities
from .const import CONF_UTILITY, UTILITY_GAS, UTILITY_WATER
from .gas import button as gas_button
from .water.reading import async_setup_buttons


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    if entry.data.get(CONF_UTILITY) == UTILITY_GAS:
        await gas_button.async_setup_entry(hass, entry, async_add_entities)
    if entry.data.get(CONF_UTILITY) == UTILITY_WATER:
        await async_setup_buttons(hass, entry, async_add_entities)
    await ai_entities.async_setup_buttons(hass, entry, async_add_entities)
