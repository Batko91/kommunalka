"""Хаб «Коммуналки»: один на все записи. Погода, модели, оповещения, Navien.

Записи «Газ» и «Свет» регистрируют здесь свои координаторы; хаб раз в час (и через 2 минуты после
того, как запись поднялась: старт HA, повторный вход) берёт их снимки, считает модели (core/analysis.py, в executor) и проверяет правила
оповещений (core/alerts.py). Состояние — в .storage: kommunalka.alerts / .weather / .models / .navien,
поэтому после перезагрузки ничего не повторяется и не теряется.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import aiohttp

from homeassistant.components import persistent_notification
from homeassistant.components.recorder import get_instance, history as rec_history
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_change, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_UTILITY, DOMAIN, UTILITY_GAS, UTILITY_POWER, UTILITY_WATER
from .ai import SERVICE as AI_SERVICE, KommunalkaAI
from .core import alerts, analysis, weather
from .gas import captcha_push
from .power.forecast import EXCLUDED as POWER_GAP, billing_ratio

_LOGGER = logging.getLogger(__name__)

HUB_KEY = "_hub"
OPTIONS_KEY = "alerts"
EVENT_ALERT = f"{DOMAIN}_alert"
EVENT_MONTH_CLOSED = f"{DOMAIN}_month_closed"
ACK_PREFIX = "KOMMUNALKA_ACK|"
PANEL_ALERTS = "/kommunalka-panel/alerts"
CHECK_EVERY = timedelta(hours=1)
FIRST_CHECK_DELAY = 120  # с — координаторы успевают поднять кэш и историю
WEATHER_EVERY = timedelta(hours=12)
ARCHIVE_EVERY = timedelta(days=7)
HISTORY_LIMIT = 50
NAVIEN_DAYS = 9  # recorder по умолчанию хранит 10 дней
CAPTCHA_DIR = ("www", "kommunalka")  # /config/www/kommunalka → /local/kommunalka (www должна быть при старте HA)


async def async_get_hub(hass: HomeAssistant) -> KommunalkaHub:
    data = hass.data.setdefault(DOMAIN, {})
    hub = data.get(HUB_KEY)
    if hub is None:
        hub = KommunalkaHub(hass)
        data[HUB_KEY] = hub
        await hub.async_start()
    return hub


def get_hub(hass: HomeAssistant) -> KommunalkaHub | None:
    return hass.data.get(DOMAIN, {}).get(HUB_KEY)


class KommunalkaHub:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.coordinators: dict[str, Any] = {}  # utility -> координатор (газ / история света)
        self.entries: dict[str, ConfigEntry] = {}  # utility -> запись
        self._alert_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.alerts")
        self._weather_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.weather")
        self._models_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.models")
        self._navien_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.navien")
        self.alert_state: dict[str, Any] = {"records": {}, "history": []}
        self.weather: dict[str, Any] = {"days": {}, "forecast": {}}
        self.models_cache: dict[str, Any] = {}
        self.navien: dict[str, Any] = {"days": {}}
        self.found: dict[str, dict[str, Any]] = {}  # utility -> результат analysis
        self.active: dict[str, list[dict[str, Any]]] = {}
        self.snapshots: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()
        self._pending: Callable[[], None] | None = None  # отложенный полный прогон (один на все записи)
        self._captcha_waiters: dict[str, asyncio.Future[str]] = {}  # пуш с капчей: nonce → ответ владельца
        self.ai = KommunalkaAI(self)  # ИИ-разбор (ai.py) — дополнительная функция, по умолчанию выключена

    # ---------- жизненный цикл ----------

    async def async_start(self) -> None:
        for store, attr in (
            (self._alert_store, "alert_state"),
            (self._weather_store, "weather"),
            (self._models_store, "models_cache"),
            (self._navien_store, "navien"),
        ):
            data = await store.async_load()
            if isinstance(data, dict):
                setattr(self, attr, {**getattr(self, attr), **data})
        await self.ai.async_load()
        self._unsubs += [
            async_track_time_interval(self.hass, self.async_check, CHECK_EVERY, name="kommunalka alerts"),
            async_track_time_change(self.hass, self._async_weather_tick, hour=[6, 18], minute=5, second=0),
            async_track_time_change(self.hass, self._async_navien_tick, hour=0, minute=20, second=0),
            async_track_time_change(self.hass, self.ai.async_tick, minute=30, second=0),
            self.hass.bus.async_listen("mobile_app_notification_action", self._async_on_action),
        ]
        self.hass.services.async_register(DOMAIN, "acknowledge", self._async_service_ack)
        self.hass.services.async_register(DOMAIN, AI_SERVICE, self.ai.async_service)
        await self.hass.async_add_executor_job(_drop_captchas, Path(self.hass.config.path(*CAPTCHA_DIR)))
        _LOGGER.info("Коммуналка: хаб запущен — сделано в ACDC.uz ⚡")

    async def async_stop(self) -> None:
        if self._pending:
            self._pending()
            self._pending = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self.hass.services.async_remove(DOMAIN, "acknowledge")
        self.hass.services.async_remove(DOMAIN, AI_SERVICE)
        await self.ai.async_save()
        await self._alert_store.async_save(self.alert_state)

    def register(self, entry: ConfigEntry, coordinator: Any) -> None:
        utility = entry.data.get(CONF_UTILITY)
        self.entries[utility] = entry
        self.coordinators[utility] = coordinator
        # запись поднялась (старт HA или повторный вход): прогон через 2 мин — история успеет загрузиться
        self._schedule_run()

    @callback
    def _schedule_run(self) -> None:
        if self._pending:
            self._pending()
        self._pending = async_call_later(self.hass, FIRST_CHECK_DELAY, self._async_first_run)

    def unregister(self, entry: ConfigEntry) -> bool:
        """True — записей не осталось, хаб можно остановить."""
        utility = entry.data.get(CONF_UTILITY)
        if self.entries.get(utility) is entry:
            self.entries.pop(utility, None)
            self.coordinators.pop(utility, None)
        return not self.entries

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(update)

        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    @callback
    def _notify_listeners(self) -> None:
        for update in list(self._listeners):
            update()

    # ---------- настройки ----------

    @property
    def settings(self) -> dict[str, Any]:
        """Общие настройки оповещений — из первой записи, где они сохранены."""
        saved: dict[str, Any] = {}
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if isinstance(entry.options.get(OPTIONS_KEY), dict):
                saved = entry.options[OPTIONS_KEY]
                break
        s = {**alerts.DEFAULTS, **alerts.upgrade_kinds(saved)}
        # пока владелец не сохранил настройки: пуш — на все телефоны, голос — все Яндекс Станции
        if "notify" not in saved:
            s["notify"] = self.default_notify()
        if "voice" not in saved:
            s["voice"] = self.default_voice()
        if not s.get("flame_entity"):
            s["flame_entity"] = self.default_flame()
        return s

    def default_notify(self) -> list[str]:
        return sorted(s for s in self.hass.services.async_services().get("notify", {}) if s.startswith("mobile_app_"))

    def default_voice(self) -> list[str]:
        reg = er.async_get(self.hass)
        return sorted(e.entity_id for e in reg.entities.values()
                      if e.domain == "media_player" and e.platform == "yandex_station" and not e.disabled_by)

    def default_flame(self) -> str:
        ids = sorted(s.entity_id for s in self.hass.states.async_all("binary_sensor")
                     if "navien" in s.entity_id and "flame" in s.entity_id)
        return ids[0] if ids else ""

    # ---------- проверка ----------

    async def _async_first_run(self, _now: Any = None) -> None:
        self._pending = None
        if self._weather_due():
            await self.async_update_weather()
        elif self.weather.get("days"):
            # погода свежая (из кэша) — статистику всё равно обновить: она могла не записаться
            await self._import_weather_statistics()
        await self.async_update_navien()
        await self.async_check()

    async def async_check(self, _now: Any = None) -> None:
        """Снимки → модели → правила → доставка. Раз в час и при смене настроек."""
        if self._lock.locked():
            return
        async with self._lock:
            try:
                await self._async_check()
            except Exception:  # noqa: BLE001 — проверка не должна ломать интеграцию
                _LOGGER.exception("Коммуналка: проверка оповещений не удалась")

    async def _apply_forecast_model(self, utility: str, coord: Any, snap: dict[str, Any],
                                    temps: dict[date, float], fc: dict[date, float],
                                    norm: dict[tuple[int, int], float], today: date) -> None:
        """Модель «расход от температуры» (раз в месяц) → прогноз ресурса пересчитывается по ней."""
        if not hasattr(coord, "set_weather"):
            return
        store = self.models_cache.setdefault("forecast", {})
        try:
            got = await self.hass.async_add_executor_job(
                lambda: analysis.forecast_model(utility, snap, temps, store.get(utility), today,
                                                exclude=POWER_GAP if utility == UTILITY_POWER else None))
        except Exception:  # noqa: BLE001 — без модели прогноз считается прежним способом
            _LOGGER.exception("Коммуналка: модель прогноза (%s) не подобрана", utility)
            return
        if got is not store.get(utility):
            first = store.get(utility) is None
            store[utility] = got
            model = got.get("model")
            if not model and not first:
                pass  # уже писали в журнал, что модели нет
            elif model:
                _LOGGER.info("Коммуналка: модель прогноза %s на %s — %s, порог холода %s, жары %s, R² %s, уровень %s",
                             utility, got["month"], model["kind"], model.get("t_heat"), model.get("t_cool"),
                             model.get("r2"), model.get("level"))
            else:
                _LOGGER.info("Коммуналка: модель прогноза %s не подобрана (мало данных или нет погоды) — прежний способ",
                             utility)
        model = (store.get(utility) or {}).get("model")
        if model and utility == UTILITY_POWER:
            model = {**model, "bill_ratio": billing_ratio(snap.get("months") or [], snap.get("daily") or [], today)}
        coord.set_weather({"model": model, "temps": temps, "forecast": fc, "norm": norm} if model else None)

    async def _async_check(self) -> None:
        settings = self.settings
        now = dt_util.now()
        today = now.date()
        temps = {date.fromisoformat(k): v for k, v in (self.weather.get("days") or {}).items()}
        fc = {date.fromisoformat(k): v for k, v in (self.weather.get("forecast") or {}).items()}
        norm = weather.normals(temps) if temps else {}
        conditions: list[alerts.Condition] = []
        frozen: set[str] = set()
        for utility, coord in list(self.coordinators.items()):
            snap = coord.snapshot()
            if snap.get("waiting"):
                # газ входит сама после запуска HA: долга/остатка ещё нет — иначе «долг» снялся бы и прозвучал снова.
                # «Нужен вход» (сама не смогла) — всё равно: запись осталась на данных ожидания
                frozen.add(utility)
                conds = alerts.login_rule(snap, settings, today)
                self.active[utility] = [r for r in self._active_records(utility, skip={c.key for c in conds})
                                        if r["kind"] != "login"] + [c.as_dict() for c in conds]
                conditions += conds
                continue
            await self._apply_forecast_model(utility, coord, snap, temps, fc, norm, today)
            snap = coord.snapshot()
            cache = (self.models_cache.get(utility) or {})
            if utility == UTILITY_GAS:
                found = await self.hass.async_add_executor_job(analysis.gas, snap, temps, fc, cache, today)
            elif utility == UTILITY_WATER:
                found = {}  # у воды показания раз в месяц — моделей и аномалий нет
            else:
                found = await self.hass.async_add_executor_job(analysis.power, snap, temps, cache, today)
            self.models_cache[utility] = found.pop("cache", {})
            if utility == UTILITY_GAS:
                # «прогноз месяца по погоде» = текущий месяц основного прогноза (одна модель на всё)
                cur = (snap.get("forecast") or {}).get("current") or {}
                if (snap.get("forecast") or {}).get("method") == "weather" and cur.get("units") is not None:
                    found["weather_month"] = {**(found.get("weather_month") or {}), "units": cur["units"],
                                              "fact": cur.get("so_far"), "temp": cur.get("temp"), "source": "forecast"}
            self.found[utility] = found
            self.snapshots[utility] = {k: v for k, v in snap.items() if k not in (
                "daily", "osv_months", "months", "reading_dates", "month_rows", "export_months")}
            snap.update(analysis.for_alerts(found))
            conds = alerts.rules(snap, settings, today)
            self.active[utility] = [c.as_dict() for c in conds]
            conditions += conds
        # запись не поднялась, потому что кабинет ждёт входа (протух токен газа)
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            utility = entry.data.get(CONF_UTILITY)
            if utility in self.coordinators or utility not in alerts.NAMES:
                continue
            # async_get_active_flows — генератор (всегда «истинный»), поэтому any()
            if any(entry.async_get_active_flows(self.hass, {"reauth"})) and "login" in settings["kinds"]:
                conditions.append(alerts.Condition(
                    utility, "login", "setup", alerts.IMPORTANT, f"{alerts.NAMES[utility]}: нужен вход",
                    "Кабинет просит войти заново. Настройки → Устройства и службы → Коммуналка."))
        ai_cond = self.ai.condition(settings)
        if ai_cond:
            conditions.append(ai_cond)
            # и в список активных услуги — его показывают «Активные оповещения» и вкладка «Оповещения»
            self.active.setdefault(ai_cond.utility, []).append(ai_cond.as_dict())
        self._models_store.async_delay_save(lambda: self.models_cache, 10)
        await self._deliver_all(conditions, settings, now, frozen)
        self._notify_listeners()

    def _active_records(self, utility: str, skip: set[str]) -> list[dict[str, Any]]:
        """Активные оповещения услуги из хранилища — в виде Condition.as_dict() (для панели, пока услуга заморожена)."""
        out = []
        for key, rec in (self.alert_state.get("records") or {}).items():
            if rec.get("active") and rec.get("utility") == utility and key not in skip:
                out.append({"utility": utility, "kind": rec.get("kind"), "period": key.split(":", 2)[-1],
                            "level": rec.get("level"), "title": rec.get("title"), "message": rec.get("message"),
                            "data": {}, "key": key})
        return out

    async def _deliver_all(
        self, conditions: list[alerts.Condition], settings: dict[str, Any], now: datetime, frozen: set[str] = frozenset()
    ) -> None:
        records: dict[str, dict[str, Any]] = self.alert_state.setdefault("records", {})
        seen = set()
        for cond in conditions:
            seen.add(cond.key)
            rec = records.get(cond.key)
            plan = alerts.plan(cond.as_dict(), rec if rec and rec.get("active") else None, now, settings)
            if plan["new"]:
                rec = records[cond.key] = {"first": now.isoformat(), "voiced": False, "acked": False}
            rec.update(active=True, level=cond.level, kind=cond.kind, utility=cond.utility,
                       title=cond.title, message=cond.message)
            if plan["notify"] or plan["push"] or plan["voice"]:
                await self._send(cond, plan, settings)
                rec["last_sent"] = now.isoformat()
                if plan["voice"]:
                    rec["voiced"] = True
                if plan["new"]:
                    self._history(cond, now)
            if cond.kind == "login":
                ir.async_create_issue(
                    self.hass, DOMAIN, f"login_{cond.utility}", is_fixable=False,
                    severity=ir.IssueSeverity.ERROR, translation_key="login_required",
                    translation_placeholders={"name": alerts.NAMES[cond.utility]},
                )
        # причины, которые исчезли
        for key, rec in list(records.items()):
            # «нужен вход» проверяется и у замороженной услуги: газ снова входит сама — старый призыв снять
            if (rec.get("active") and key not in seen and rec.get("utility") in self.coordinators
                    and (rec.get("utility") not in frozen or rec.get("kind") == "login")):
                rec.update(active=False, cleared=now.isoformat())
                persistent_notification.async_dismiss(self.hass, _nid(key))
                if rec.get("kind") == "login":
                    ir.async_delete_issue(self.hass, DOMAIN, f"login_{rec['utility']}")
                if rec.get("kind") == "stale":
                    water = rec["utility"] == UTILITY_WATER
                    ok = alerts.Condition(rec["utility"], "stale_ok", key.split(":", 2)[2], alerts.INFO,
                                          f"{alerts.NAMES[rec['utility']]}: "
                                          + ("показание передано" if water else "данные снова идут"),
                                          "Показание счётчика за этот месяц есть в кабинете." if water
                                          else "Кабинет снова отдаёт свежие показания.")
                    await self._send(ok, {"notify": True, "push": False, "voice": False}, settings)
                    self._history(ok, now)
        # старые неактивные — не копим
        limit = (now - timedelta(days=400)).isoformat()
        for key in [k for k, r in records.items() if not r.get("active") and (r.get("cleared") or "") < limit]:
            records.pop(key)
        self._alert_store.async_delay_save(lambda: self.alert_state, 5)

    def _history(self, cond: alerts.Condition, now: datetime) -> None:
        hist = self.alert_state.setdefault("history", [])
        hist.insert(0, {"time": now.isoformat(timespec="minutes"), "utility": cond.utility, "kind": cond.kind,
                        "level": cond.level, "title": cond.title, "message": cond.message, "key": cond.key})
        del hist[HISTORY_LIMIT:]

    async def _send(self, cond: alerts.Condition, plan: dict[str, Any], settings: dict[str, Any]) -> None:
        payload = {"utility": cond.utility, "kind": cond.kind, "level": cond.level,
                   "title": cond.title, "message": cond.message, "key": cond.key}
        self.hass.bus.async_fire(EVENT_ALERT, payload)
        if cond.kind == "report":
            self.hass.bus.async_fire(EVENT_MONTH_CLOSED, {"utility": cond.utility, **cond.data})
        if plan.get("notify"):
            persistent_notification.async_create(self.hass, cond.message, title=cond.title, notification_id=_nid(cond.key))
        if plan.get("push"):
            for target in settings.get("notify") or []:
                data: dict[str, Any] = {"title": cond.title, "message": cond.message}
                if target.startswith("mobile_app_"):
                    data["data"] = {
                        "url": PANEL_ALERTS,
                        "tag": cond.key,
                        "push": {"interruption-level": "time-sensitive" if cond.level == alerts.CRITICAL else "active"},
                        "actions": [
                            {"action": ACK_PREFIX + cond.key, "title": "Понял"},
                            {"action": "URI", "title": "Открыть", "uri": PANEL_ALERTS},
                        ],
                    }
                try:
                    await self.hass.services.async_call("notify", target, data, blocking=False)
                except Exception as err:  # noqa: BLE001 — нет службы и т. п.
                    _LOGGER.warning("Коммуналка: пуш через notify.%s не отправлен: %s", target, err)
        if plan.get("voice") and settings.get("voice"):
            try:
                await self.hass.services.async_call(
                    "media_player", "play_media",
                    {"entity_id": settings["voice"], "media_content_id": f"{cond.title}. {cond.message}",
                     "media_content_type": "text"},
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Коммуналка: Алиса не сказала: %s", err)

    # ---------- «Понял» ----------

    async def _async_on_action(self, event: Event) -> None:
        action = str(event.data.get("action") or "")
        nonce = captcha_push.nonce_of(action)
        if nonce is not None:
            future = self._captcha_waiters.get(nonce)
            if future is not None and not future.done():
                future.set_result(captcha_push.normalize_answer(event.data.get("reply_text")))
            return
        if action.startswith(ACK_PREFIX):
            self.acknowledge(action[len(ACK_PREFIX):])

    async def _async_service_ack(self, call: ServiceCall) -> None:
        self.acknowledge(call.data.get("key"))

    @callback
    def acknowledge(self, key: str | None = None) -> int:
        """Отметить «Понял»: один ключ или все активные. Критичные больше не повторяются."""
        count = 0
        for k, rec in self.alert_state.get("records", {}).items():
            if rec.get("active") and (key is None or k == key) and not rec.get("acked"):
                rec["acked"] = True
                persistent_notification.async_dismiss(self.hass, _nid(k))
                count += 1
        self._alert_store.async_delay_save(lambda: self.alert_state, 5)
        self._notify_listeners()
        return count

    def records_for(self, utility: str) -> list[dict[str, Any]]:
        out = []
        for key, rec in self.alert_state.get("records", {}).items():
            if rec.get("active") and rec.get("utility") == utility:
                out.append({"key": key, "level": rec.get("level"), "title": rec.get("title"),
                            "message": rec.get("message"), "since": (rec.get("first") or "")[:16],
                            "acked": bool(rec.get("acked"))})
        order = {alerts.CRITICAL: 0, alerts.IMPORTANT: 1, alerts.INFO: 2}
        return sorted(out, key=lambda r: (order.get(r["level"], 3), r["since"]))

    # ---------- газ: капча владельцу ----------

    def push_targets(self) -> list[str]:
        return [t for t in self.settings.get("notify") or [] if str(t).startswith("mobile_app_")]

    async def async_ask_captcha(self, png: bytes, wait: float) -> str | None:
        """Пуш с картинкой капчи и полем ввода на телефоны из оповещений; ответ или None (нет телефонов / тишина)."""
        targets = self.push_targets()
        if not targets:
            _LOGGER.warning("Газ: некому прислать капчу — в оповещениях «Коммуналки» нет телефонов")
            return None
        nonce = secrets.token_urlsafe(12)
        name = f"captcha_{nonce}.png"
        path = Path(self.hass.config.path(*CAPTCHA_DIR, name))
        future: asyncio.Future[str] = self.hass.loop.create_future()
        self._captcha_waiters[nonce] = future
        try:
            await self.hass.async_add_executor_job(_write_file, path, png)
            data = captcha_push.payload(f"/local/kommunalka/{name}", nonce)
            sent = 0
            for target in targets:
                try:
                    await self.hass.services.async_call("notify", target, data, blocking=False)
                    sent += 1
                except Exception as err:  # noqa: BLE001 — нет службы и т. п.
                    _LOGGER.warning("Газ: пуш с капчей через notify.%s не отправлен: %s", target, err)
            if not sent:
                _LOGGER.warning("Газ: пуш с капчей не ушёл ни на один телефон — ответа ждать нечего")
                return None
            answer = await asyncio.wait_for(future, wait)
            _LOGGER.warning("Газ: владелец ответил на капчу из пуша")
            return answer or None
        except TimeoutError:
            _LOGGER.warning("Газ: на пуш с капчей не ответили за %s мин", int(wait // 60))
            return None
        finally:
            self._captcha_waiters.pop(nonce, None)
            await self.hass.async_add_executor_job(_remove_file, path)
            for target in targets:
                try:
                    await self.hass.services.async_call(
                        "notify", target, {"message": "clear_notification", "data": {"tag": captcha_push.TAG}},
                        blocking=False,
                    )
                except Exception:  # noqa: BLE001
                    pass

    async def async_push_note(self, title: str, message: str) -> None:
        """Простое оповещение о газе: в HA и пушем на телефоны из оповещений."""
        persistent_notification.async_create(self.hass, message, title=title, notification_id=f"{DOMAIN}_gas_login")
        for target in self.push_targets():
            try:
                await self.hass.services.async_call(
                    "notify", target,
                    {"title": title, "message": message,
                     "data": {"tag": "kommunalka_gas_login", "url": "/config/integrations/integration/kommunalka"}},
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Газ: пуш через notify.%s не отправлен: %s", target, err)

    # ---------- погода ----------

    def _weather_due(self) -> bool:
        at = self.weather.get("fetched_at")
        return not at or dt_util.parse_datetime(at) is None or dt_util.utcnow() - dt_util.parse_datetime(at) > WEATHER_EVERY

    async def _async_weather_tick(self, _now: Any = None) -> None:
        await self.async_update_weather()

    async def async_update_weather(self) -> None:
        """Open-Meteo: архив — один раз (и догоняет пропуски не чаще раза в неделю), прогноз — 2 раза в сутки."""
        hass = self.hass
        lat, lon = weather.round_coord(hass.config.latitude), weather.round_coord(hass.config.longitude)
        if (self.weather.get("lat"), self.weather.get("lon")) != (lat, lon):
            self.weather = {"lat": lat, "lon": lon, "days": {}, "forecast": {}}
        tz = str(hass.config.time_zone)
        session = async_get_clientsession(hass)
        today = dt_util.now().date()
        days: dict[str, float] = dict(self.weather.get("days") or {})
        try:
            end = today - timedelta(days=weather.ARCHIVE_LAG_DAYS)
            gaps = weather.missing_ranges({date.fromisoformat(d) for d in days}, weather.HISTORY_START, end)
            arch_at = self.weather.get("archive_at")
            arch_due = not days or not arch_at or (today - date.fromisoformat(arch_at)) >= ARCHIVE_EVERY
            if gaps and arch_due:
                params = weather.archive_params(lat, lon, gaps[0][0], gaps[-1][1], tz)
                got = weather.parse_daily(await _get_json(session, weather.ARCHIVE_URL, params))
                days.update({d.isoformat(): t for d, t in got.items()})
                self.weather["archive_at"] = today.isoformat()
                _LOGGER.info("Коммуналка: погода — архив, %s дней", len(got))
            got = weather.parse_daily(await _get_json(session, weather.FORECAST_URL, weather.forecast_params(lat, lon, tz)))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            _LOGGER.warning("Коммуналка: погода не обновлена: %s", err)
            return
        forecast = {}
        for d, t in got.items():
            if d < today:
                days[d.isoformat()] = t
            else:
                forecast[d.isoformat()] = t
        self.weather.update(days=dict(sorted(days.items())), forecast=forecast,
                            fetched_at=dt_util.utcnow().isoformat())
        await self._weather_store.async_save(self.weather)
        await self._import_weather_statistics()
        self._notify_listeners()

    async def _import_weather_statistics(self) -> None:
        tz = dt_util.get_default_time_zone()
        temps = sorted((date.fromisoformat(d), t) for d, t in (self.weather.get("days") or {}).items())
        if not temps:
            return
        def start(d: date) -> datetime:
            return dt_util.as_utc(datetime.combine(d, time.min, tzinfo=tz))
        async_add_external_statistics(
            self.hass,
            StatisticMetaData(mean_type=StatisticMeanType.ARITHMETIC, has_sum=False, name="Погода: средняя температура",
                              source=DOMAIN, statistic_id=f"{DOMAIN}:weather_temperature",
                              unit_class="temperature", unit_of_measurement="°C"),
            [StatisticData(start=start(d), mean=t, min=t, max=t) for d, t in temps],
        )
        for key, name, fn in (("hdd", "Погода: градусо-дни отопления (18 °C)", weather.hdd),
                              ("cdd", "Погода: градусо-дни охлаждения (22 °C)", weather.cdd)):
            total, rows = 0.0, []
            for d, t in temps:
                v = fn(t)
                total += v
                rows.append(StatisticData(start=start(d), state=round(v, 1), sum=round(total, 1)))
            async_add_external_statistics(
                self.hass,
                StatisticMetaData(mean_type=StatisticMeanType.NONE, has_sum=True, name=name, source=DOMAIN,
                                  statistic_id=f"{DOMAIN}:weather_{key}", unit_class=None, unit_of_measurement="°C·d"),
                rows,
            )

    # ---------- Navien: часы горения ----------

    async def _async_navien_tick(self, _now: Any = None) -> None:
        await self.async_update_navien()

    async def async_update_navien(self) -> None:
        entity = self.settings.get("flame_entity")
        if not entity:
            return
        days: dict[str, float] = self.navien.setdefault("days", {})
        today = dt_util.now().date()
        changed = False
        for back in range(1, NAVIEN_DAYS + 1):
            day = today - timedelta(days=back)
            if day.isoformat() in days:
                continue
            hours = await get_instance(self.hass).async_add_executor_job(_on_hours, self.hass, entity, day)
            if hours is not None:
                days[day.isoformat()] = hours
                changed = True
        if changed:
            self.navien["days"] = dict(sorted(days.items())[-400:])
            await self._navien_store.async_save(self.navien)
            self._notify_listeners()

    def navien_rate(self, days: int = 30) -> dict[str, Any] | None:
        """м³ газа на час горения за последние дни, где есть и часы, и суточный расход."""
        coord = self.coordinators.get(UTILITY_GAS)
        gas_daily = dict(getattr(coord, "gas_daily", []) or [])
        hours = self.navien.get("days") or {}
        pairs = [(gas_daily[date.fromisoformat(d)], h) for d, h in sorted(hours.items())[-days:]
                 if date.fromisoformat(d) in gas_daily and h > 0]
        if not pairs:
            return None
        gas_sum, h_sum = sum(g for g, _ in pairs), sum(h for _, h in pairs)
        return {"m3_per_hour": round(gas_sum / h_sum, 3), "days": len(pairs), "hours": round(h_sum, 1),
                "gas": round(gas_sum, 2)}


def _nid(key: str) -> str:
    return "kommunalka_" + "".join(ch if ch.isalnum() else "_" for ch in key)


def _write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _remove_file(path: Path) -> None:
    path.unlink(missing_ok=True)


def _drop_captchas(folder: Path) -> None:
    """Запуск хаба: ни одного живого ожидания капчи нет — все картинки капч прочь."""
    if not folder.is_dir():
        return
    for path in folder.glob("captcha_*.png"):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


async def _get_json(session: aiohttp.ClientSession, url: str, params: dict[str, str]) -> Any:
    async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=60)) as resp:
        resp.raise_for_status()
        return await resp.json()


def _on_hours(hass: HomeAssistant, entity_id: str, day: date) -> float | None:
    """Часы во «вкл» за сутки по базе recorder; None — если за сутки нет полной истории."""
    tz = dt_util.get_default_time_zone()
    start = dt_util.as_utc(datetime.combine(day, time.min, tzinfo=tz))
    end = start + timedelta(days=1)
    states = rec_history.state_changes_during_period(
        hass, start, end, entity_id, include_start_time_state=True, no_attributes=True
    ).get(entity_id) or []
    if not states or states[0].last_changed > start + timedelta(minutes=5):
        return None  # сущности ещё не было в начале суток
    total = 0.0
    for i, st in enumerate(states):
        begin = max(st.last_changed, start)
        stop = states[i + 1].last_changed if i + 1 < len(states) else end
        if st.state == "on":
            total += (stop - begin).total_seconds()
    return round(total / 3600, 2)
