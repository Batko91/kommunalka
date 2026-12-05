"""Передача показаний с панели: поле «Показание для передачи» на каждый счётчик и кнопка «Передать».

Поле после запуска HA и после отправки пустое — случайное нажатие кнопки ничего не отправит.
Проверки — в parse.check_reading: целые м³, не меньше прошлого, без скачка больше 100 м³.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ..const import DOMAIN
from ..entity import device_info
from .coordinator import WaterCoordinator


async def async_setup_numbers(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coordinator: WaterCoordinator = hass.data[DOMAIN][entry.entry_id]
    meters = (coordinator.data or {}).get("meters") or []
    add(WaterReadingNumber(coordinator, entry, m["loc_id"], m.get("location"), len(meters) > 1) for m in meters)


async def async_setup_buttons(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coordinator: WaterCoordinator = hass.data[DOMAIN][entry.entry_id]
    if (coordinator.data or {}).get("meters"):
        add([WaterSendButton(coordinator, entry)])


class WaterReadingNumber(CoordinatorEntity[WaterCoordinator], NumberEntity):
    """Что сейчас показывает счётчик (вводит владелец)."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 9_999_999
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_icon = "mdi:counter"

    def __init__(self, coordinator: WaterCoordinator, entry: ConfigEntry, loc_id: Any, location: str | None,
                 several: bool) -> None:
        super().__init__(coordinator)
        self._loc_id = loc_id
        self.entity_description = NumberEntityDescription(key=f"reading_input_{loc_id}",
                                                          translation_key="water_reading_input")
        self._attr_unique_id = f"{entry.entry_id}_reading_input_{loc_id}"
        self._attr_device_info = device_info(entry)
        if several and location:
            self._attr_translation_placeholders = {"meter": f" ({location})"}
        else:
            self._attr_translation_placeholders = {"meter": ""}

    @property
    def native_value(self) -> float | None:
        return self.coordinator.pending.get(self._loc_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        meter = next((m for m in (self.coordinator.data or {}).get("meters") or [] if m["loc_id"] == self._loc_id), {})
        return {"last_reading": meter.get("reading"), "location": meter.get("location")}

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.pending[self._loc_id] = int(value)
        self.async_write_ha_state()


class WaterSendButton(CoordinatorEntity[WaterCoordinator], ButtonEntity):
    """Передать введённые показания в кабинет."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:send"

    def __init__(self, coordinator: WaterCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self.entity_description = ButtonEntityDescription(key="send_reading", translation_key="water_send_reading")
        self._attr_unique_id = f"{entry.entry_id}_send_reading"
        self._attr_device_info = device_info(entry)

    async def async_press(self) -> None:
        await self.coordinator.async_send_reading(dict(self.coordinator.pending))
