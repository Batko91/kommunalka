"""Кнопка газа «Войти заново»: самостоятельный вход сразу (живая проверка распознавателя и пароля)."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PASSWORD, DOMAIN
from .coordinator import HududgazCabinetCoordinator
from .entity import CabinetEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([GasReloginButton(hass.data[DOMAIN][entry.entry_id], entry)])


class GasReloginButton(CabinetEntity, ButtonEntity):
    _attr_translation_key = "gas_relogin"
    _attr_icon = "mdi:login-variant"

    def __init__(self, coordinator: HududgazCabinetCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "relogin")

    @property
    def available(self) -> bool:
        return True  # кнопка нужна и тогда, когда опрос не проходит (сессия умерла)

    async def async_press(self) -> None:
        if not self.coordinator.entry.data.get(CONF_PASSWORD):
            raise HomeAssistantError("Пароль газа не сохранён — войдите один раз: «Коммуналка» → Газ → «Перенастроить».")
        refusal = self.coordinator.press_refusal()
        if refusal:
            raise HomeAssistantError(refusal)  # не пробовать пароль, который кабинет уже не принял
        if not self.coordinator.start_autologin(manual=True):
            raise HomeAssistantError("Газ уже входит сама — подождите пару минут.")
