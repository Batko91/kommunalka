"""Коммуналка: газ (Hududgaz), свет (HET.uz) и вода (Сувсоз) в одной интеграции. Сделано в ACDC.uz ⚡"""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_interval

from .ai import AI_KEY, ai_settings, ai_shape
from .const import CONF_UTILITY, DOMAIN, UTILITY_GAS, UTILITY_WATER
from .gas.coordinator import HududgazCabinetCoordinator
from .gas.session import KEEPALIVE
from .hub import async_get_hub, get_hub
from .power.coordinator import HetUzDataUpdateCoordinator, HetUzHistoryCoordinator
from .water.coordinator import WaterCoordinator

GAS_PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.SELECT, Platform.BUTTON]
POWER_PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BUTTON]
WATER_PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.NUMBER, Platform.BUTTON]
SERVICE_SEND_WATER = "send_water_reading"
SEND_WATER_SCHEMA = vol.Schema(
    {vol.Required("reading"): vol.Coerce(float), vol.Optional("force", default=False): cv.boolean}
)


def _is_gas(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_UTILITY) == UTILITY_GAS


def _is_water(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_UTILITY) == UTILITY_WATER


def _platforms(entry: ConfigEntry) -> list[Platform]:
    if _is_gas(entry):
        return GAS_PLATFORMS
    return WATER_PLATFORMS if _is_water(entry) else POWER_PLATFORMS


def _ai_shape(hass: HomeAssistant, entry: ConfigEntry) -> tuple[bool, bool]:
    """Форма сущностей ИИ записи — по общим настройкам ИИ, как их создаёт ai_entities.py.

    Своя копия настроек записи (шаг «ИИ» пишет её в каждую запись) идёт первой: слушатель записи стартует сразу
    при её обновлении, когда запись, из которой берутся общие (первая по порядку), может быть ещё прежней.
    У записи, добавленной после настройки ИИ, своей копии нет — берём общие. Вне сохранения шага «ИИ» оба
    источника совпадают, поэтому без смены ИИ форма та же и перезагрузки по кругу нет."""
    own = entry.options.get(AI_KEY)
    return ai_shape({AI_KEY: own if isinstance(own, dict) else ai_settings(hass)})


def _water_coordinators(hass: HomeAssistant) -> list[WaterCoordinator]:
    return [c for c in hass.data.get(DOMAIN, {}).values() if isinstance(c, WaterCoordinator)]


async def _async_send_water(call: ServiceCall) -> None:
    """Действие «Вода: передать показание» — для голоса и автоматизаций, с теми же проверками."""
    coords = _water_coordinators(call.hass)
    if not coords:
        raise HomeAssistantError("Вода в «Коммуналке» не подключена.")
    meters = (coords[0].data or {}).get("meters") or []
    if len(meters) != 1:
        raise HomeAssistantError("У счёта несколько счётчиков — передайте показания с панели «Коммуналка» → Вода.")
    await coords[0].async_send_reading({meters[0]["loc_id"]: call.data["reading"]}, force=call.data["force"])


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if _is_gas(entry):
        coordinator = HududgazCabinetCoordinator(hass, entry)
        await coordinator.async_load_cache()  # ОСВ из .storage — до первого опроса
        await coordinator.async_config_entry_first_refresh()
        # пульс между часовыми опросами — сессия кабинета гаснет от простоя (gas/session.py)
        entry.async_on_unload(
            async_track_time_interval(
                hass, coordinator.async_keepalive, KEEPALIVE, name="kommunalka gas keepalive"
            )
        )
    elif _is_water(entry):
        coordinator = WaterCoordinator(hass, entry)
        await coordinator.async_load_cache()  # начисления по месяцам из .storage — до первого опроса
        await coordinator.async_config_entry_first_refresh()
        if not hass.services.has_service(DOMAIN, SERVICE_SEND_WATER):
            hass.services.async_register(DOMAIN, SERVICE_SEND_WATER, _async_send_water, schema=SEND_WATER_SCHEMA)
    else:
        coordinator = HetUzDataUpdateCoordinator(hass, entry)
        await coordinator._async_setup()
        await coordinator.async_config_entry_first_refresh()
        # счета, оплаты, показания: сбой истории не мешает основным сенсорам
        history = HetUzHistoryCoordinator(hass, entry, coordinator.api, coordinator)
        await history.async_refresh()
        coordinator.history = history
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    # хаб — один на все записи: погода, модели, оповещения (hub.py)
    hub = await async_get_hub(hass)
    hub.register(entry, coordinator if _is_gas(entry) or _is_water(entry) else coordinator.history)
    hass.data[DOMAIN][f"{entry.entry_id}_scan"] = entry.options.get("scan_interval")
    hass.data[DOMAIN][f"{entry.entry_id}_alerts"] = entry.options.get("alerts")
    hass.data[DOMAIN][f"{entry.entry_id}_ai"] = _ai_shape(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, _platforms(entry))
    if unloaded:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        hass.data[DOMAIN].pop(f"{entry.entry_id}_scan", None)
        hass.data[DOMAIN].pop(f"{entry.entry_id}_alerts", None)
        hass.data[DOMAIN].pop(f"{entry.entry_id}_ai", None)
        if coordinator is not None and not _is_gas(entry) and not _is_water(entry):
            await coordinator.async_shutdown()
        if _is_water(entry) and not _water_coordinators(hass):
            hass.services.async_remove(DOMAIN, SERVICE_SEND_WATER)
        hub = get_hub(hass)
        if hub is not None and hub.unregister(entry):
            await hub.async_stop()
            hass.data[DOMAIN].pop("_hub", None)
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Опрос света изменился — перезагрузить запись; изменились оповещения — только перепроверить.

    Повторной загрузки газа избегаем: она лишний раз трогает кабинет."""
    if entry.options.get("scan_interval") != hass.data.get(DOMAIN, {}).get(f"{entry.entry_id}_scan"):
        await hass.config_entries.async_reload(entry.entry_id)
        return
    if _ai_shape(hass, entry) != hass.data.get(DOMAIN, {}).get(f"{entry.entry_id}_ai"):
        await hass.config_entries.async_reload(entry.entry_id)  # сущности ИИ появляются / исчезают
        return
    if entry.options.get("alerts") == hass.data.get(DOMAIN, {}).get(f"{entry.entry_id}_alerts"):
        return  # поменялись только данные записи (сервер газа продлил токен) — проверять нечего
    hass.data[DOMAIN][f"{entry.entry_id}_alerts"] = entry.options.get("alerts")
    hub = get_hub(hass)
    if hub is not None:
        hass.async_create_task(hub.async_check(), "kommunalka settings changed")
