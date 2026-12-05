"""Основа газовых сущностей: устройство «Газ», одно на запись."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ..entity import device_info
from .coordinator import HududgazCabinetCoordinator


class CabinetEntity(CoordinatorEntity[HududgazCabinetCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: HududgazCabinetCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info(entry)
