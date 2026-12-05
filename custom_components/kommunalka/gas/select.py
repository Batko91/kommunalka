"""Выбор периода ОСВ (год и месяц) — как переключатели на странице «ОСВ» кабинета.

Выбор общий для всех экранов и переживает перезапуск (RestoreEntity).
"""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN
from .coordinator import HududgazCabinetCoordinator
from .entity import CabinetEntity
from .osv import MONTHS_RU


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: HududgazCabinetCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([OsvYearSelect(coordinator, entry), OsvMonthSelect(coordinator, entry)])


class OsvYearSelect(CabinetEntity, SelectEntity, RestoreEntity):
    _attr_translation_key = "gas_osv_year"
    _attr_icon = "mdi:calendar-range"

    def __init__(self, coordinator: HududgazCabinetCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "osv_year")

    @property
    def options(self) -> list[str]:
        return self.coordinator.osv_years()

    @property
    def current_option(self) -> str | None:
        year = str(self.coordinator.selected_year)
        return year if year in self.options else None

    async def async_select_option(self, option: str) -> None:
        self.coordinator.select_osv(year=int(option))

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state.isdigit():
            self.coordinator.selected_year = int(last.state)
            self.coordinator.async_update_listeners()


class OsvMonthSelect(CabinetEntity, SelectEntity, RestoreEntity):
    _attr_translation_key = "gas_osv_month"
    _attr_icon = "mdi:calendar-month"
    _attr_options = list(MONTHS_RU)

    def __init__(self, coordinator: HududgazCabinetCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "osv_month")

    @property
    def current_option(self) -> str | None:
        return MONTHS_RU[self.coordinator.selected_month - 1]

    async def async_select_option(self, option: str) -> None:
        self.coordinator.select_osv(month=MONTHS_RU.index(option) + 1)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in MONTHS_RU:
            self.coordinator.selected_month = MONTHS_RU.index(last.state) + 1
            self.coordinator.async_update_listeners()
