"""Устройства «Газ», «Свет» и «Вода» и ключи переводов с префиксом ресурса."""
from __future__ import annotations

from dataclasses import replace
from typing import TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription

from .const import CONF_UTILITY, DOMAIN, UTILITY_GAS, UTILITY_WATER

D = TypeVar("D", bound=EntityDescription)


def device_info(entry: ConfigEntry) -> DeviceInfo:
    if entry.data.get(CONF_UTILITY) == UTILITY_GAS:
        return DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Газ",
            manufacturer="Hududgaztaʼminot",
            model="Веб-кабинет",
        )
    if entry.data.get(CONF_UTILITY) == UTILITY_WATER:
        return DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Вода",
            manufacturer="Сувсоз (uzsuv.uz)",
            model="Веб-кабинет",
        )
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Свет",
        manufacturer="HET.uz",
        model="Household Consumer",
    )


def prefixed(desc: D, utility: str) -> D:
    """gas_balance / power_balance / water_balance: у ресурсов одинаковые ключи, а подписи разные."""
    return replace(desc, translation_key=f"{utility}_{desc.translation_key or desc.key}")
