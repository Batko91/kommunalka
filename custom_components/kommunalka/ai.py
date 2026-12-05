"""ИИ-разбор в хабе «Коммуналки»: расписание, вызов ai_task.generate_data, хранилище kommunalka.ai.

ИИ — дополнительная функция: включается в «Настроить» → «ИИ» выбором ИИ-помощника HA (сущность ai_task).
Ключ API и модель живут в интеграции этого помощника (например, встроенной Anthropic), здесь их нет.
В ИИ уходит сводка core/ai_digest.py (только разрешённые поля); в журнал — только причина сбоя.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.core import CoreState, HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceNotFound
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .core import ai_digest, ai_result, ai_schedule, alerts

if TYPE_CHECKING:
    from .hub import KommunalkaHub

_LOGGER = logging.getLogger(__name__)

AI_KEY = "ai"
SERVICE = "ai_analyze"
TASK_NAME = "Коммуналка: разбор расходов"
CALL_TIMEOUT = 180  # с
FLAT_STRUCTURE = False  # True — если проба схемы (Задача 1 плана) показала, что вложенные поля не проходят
DEFAULTS: dict[str, Any] = {"entity": "", "frequency": ai_schedule.DEFAULT_FREQUENCY, "forecast": True}

INSTRUCTIONS = (
    "Ты помощник по коммунальным расходам частного дома в Узбекистане: газ (м³), свет (кВт·ч), вода (м³), "
    "деньги в сумах. Ниже сводка в JSON. Отвечай строго по схеме, кратко, на языке с кодом «@LANG@».\n"
    "Правила.\n"
    "1. Числа плана бери из сводки: forecast.month (наш прогноз месяца), forecast.tariff (ступени, цена, "
    "tier_end — граница ступени, remaining — сколько осталось до неё), month_used (потрачено с начала месяца). "
    "Не придумывай. Если числа нет — пропусти поле.\n"
    "2. plan_units — сколько можно потратить за весь текущий месяц, чтобы не уйти на следующую, более дорогую "
    "ступень; если ступень уже пройдена или ступеней нет — разумный предел по нашему прогнозу месяца. "
    "plan_sum — этот предел в сумах по ступеням тарифа. per_day_units — (plan_units − month_used) / days_left "
    "(дней до конца месяца, включая сегодня), не меньше 0.\n"
    "3. comment — что происходит и почему: погода против нормы (weather), сравнение с тем же месяцем год назад, "
    "изменения в доме (forecast.recent = true — за последний год дом стал тратить иначе). 2–4 предложения. "
    "tier_note — одна фраза про ступень. tips — до 3 коротких советов, каждый с новой строки.\n"
    "4. important = true только если: в этом месяце расход дойдёт до следующей ступени; месяц идёт заметно "
    "выше плана; есть необычный расход (anomalies); есть долг (balance < 0) или скоро пени. Тогда "
    "important_text — одна-две фразы: что случилось и что сделать. Иначе important = false и important_text пустой.\n"
    "5. summary — общий вывод по всем услугам, до 4 предложений.\n"
    "6. Если данных по услуге мало, так и напиши в comment.\n"
    "Поля каждой услуги: comment, plan_units, plan_sum, per_day_units, tier_note, tips."
)
FORECAST_INSTRUCTIONS = (
    "\n7. Дай и свой прогноз по каждой услуге: ai_month_units — расход за текущий месяц целиком, "
    "ai_year_units — за 12 месяцев начиная с текущего (как наш forecast.total_12m_units). Оцени сам по истории "
    "(months), погоде и тенденции, не копируй наш. ai_why — одна-две фразы: чем твоя оценка отличается от нашей "
    "и почему."
)


def ai_settings(hass: HomeAssistant) -> dict[str, Any]:
    """Настройки ИИ — общие для всех записей (сохраняются в каждую), берём из первой, где они есть."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        saved = entry.options.get(AI_KEY)
        if isinstance(saved, dict):
            return {**DEFAULTS, **saved}
    return dict(DEFAULTS)


def ai_shape(options: Any) -> tuple[bool, bool]:
    """От чего зависят сущности ИИ: включён ли ИИ, нужен ли ИИ-прогноз (при выключенном ИИ — всегда False).
    Смена → перезагрузка записи."""
    saved = options.get(AI_KEY) if options else None
    saved = saved if isinstance(saved, dict) else {}
    enabled = bool(saved.get("entity"))
    return enabled, enabled and bool(saved.get("forecast", True))


def _reason(err: BaseException) -> str:
    if isinstance(err, TimeoutError):
        return f"ИИ не ответил за {CALL_TIMEOUT // 60} мин."
    if isinstance(err, ServiceNotFound):
        return "Нет службы ai_task.generate_data (нужен Home Assistant 2025.8 или новее)."
    if isinstance(err, ValueError):
        return str(err)
    text = str(err).strip().replace("\n", " ")
    return f"ИИ: {text[:200]}" if text else f"ИИ: {type(err).__name__}"


class KommunalkaAI:
    """Состояние в .storage/kommunalka.ai: последний ответ, время, ошибка, период последнего авторазбора."""

    def __init__(self, hub: KommunalkaHub) -> None:
        self.hub = hub
        self.hass = hub.hass
        self._store: Store[dict[str, Any]] = Store(hub.hass, 1, f"{DOMAIN}.ai")
        self.state: dict[str, Any] = {"result": None, "at": None, "entity": None, "error": None,
                                      "last_period": None, "sent_keys": []}
        self.running = False

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if isinstance(data, dict):
            self.state.update(data)

    async def async_save(self) -> None:
        await self._store.async_save(self.state)

    @property
    def settings(self) -> dict[str, Any]:
        return ai_settings(self.hass)

    def host(self) -> str | None:
        """Услуга, к которой цепляется оповещение ИИ: первая подключённая по порядку газ → свет → вода."""
        return next((u for u in ai_digest.UTILITIES if u in self.hub.coordinators), None)

    async def async_tick(self, _now: Any = None) -> None:
        s = self.settings
        if not s.get("entity") or self.running:
            return
        # HA ещё запускается или записи только поднялись (первый прогон хаба ещё ждёт) — сводка была бы
        # неполной, а срок (неделя по умолчанию) сгорел бы; догоним в следующий час
        if self.hass.state is not CoreState.running or self.hub._pending is not None:  # noqa: SLF001 — свой пакет
            return
        key = ai_schedule.due(s.get("frequency") or ai_schedule.DEFAULT_FREQUENCY, dt_util.now(),
                              self.state.get("last_period"))
        if key:
            try:
                await self.async_run(period=key)
            except HomeAssistantError:
                pass  # по расписанию ошибка уже в state["error"]

    async def async_service(self, call: ServiceCall) -> None:
        await self.async_run()

    async def async_run(self, period: str | None = None) -> None:
        """period — ключ периода (по расписанию); None — по кнопке или службе: ошибка показывается человеку."""
        s = self.settings
        if not s.get("entity"):
            raise HomeAssistantError("ИИ не выбран: «Коммуналка» → Настроить → ИИ.")
        if self.running:
            raise HomeAssistantError("Разбор уже идёт.")
        self.running = True
        self.hub._notify_listeners()  # noqa: SLF001 — свой пакет
        error: str | None = None
        safe: str | None = None  # то же без цифр: только его отдаём в журнал и в исключение службы
        cancelled = False
        try:
            await self.hub.async_check()  # свежие снимки, модели, оповещения
            snaps = {u: c.snapshot() for u, c in self.hub.coordinators.items()}
            utilities = [u for u in ai_digest.UTILITIES if u in snaps]
            digest = ai_digest.build(snaps, self.hub.found, self.hub.active, self.hub.weather.get("days") or {},
                                     self.hub.weather.get("forecast") or {}, dt_util.now().date(),
                                     self.hass.config.language)
            with_fc = bool(s.get("forecast"))
            text = INSTRUCTIONS.replace("@LANG@", self.hass.config.language) + (FORECAST_INSTRUCTIONS if with_fc else "")
            text += "\n\nСводка (JSON):\n" + json.dumps(digest, ensure_ascii=False, default=str)
            async with asyncio.timeout(CALL_TIMEOUT):
                response = await self.hass.services.async_call(
                    "ai_task", "generate_data",
                    {"entity_id": s["entity"], "task_name": TASK_NAME, "instructions": text,
                     "structure": ai_result.structure(utilities, with_fc, flat=FLAT_STRUCTURE)},
                    blocking=True, return_response=True,
                )
            result = ai_result.clean((response or {}).get("data"), ai_digest.ours(snaps), utilities, with_fc)
            self.state.update(result=result, at=dt_util.now().isoformat(timespec="seconds"), entity=s["entity"],
                              error=None, sent_keys=ai_digest.key_paths(digest))
            if period is None:
                # разбор по кнопке засчитывается за текущий срок: второго платного авторазбора в нём не будет
                own = ai_schedule.period_key(s.get("frequency") or ai_schedule.DEFAULT_FREQUENCY, dt_util.now().date())
                if own:  # «только по кнопке» — срока нет
                    self.state["last_period"] = own
        except asyncio.CancelledError:
            cancelled = True  # HA останавливается: срок не сжигаем — разбор повторится после запуска
            raise
        except Exception as err:  # noqa: BLE001 — сбой ИИ не должен ломать интеграцию
            error = _reason(err)
            self.state["error"] = error  # владелец видит полный текст в атрибуте сенсора
            # в журнал и в исключение службы (его тоже пишет HA) — без цифр: чужой текст может повторять суммы
            # из сводки; два наши фиксированные сообщения чужого текста не содержат
            safe = error if isinstance(err, (TimeoutError, ServiceNotFound)) else re.sub(r"\d", "#", error)
            _LOGGER.warning("Коммуналка: ИИ-разбор не удался (%s): %s", type(err).__name__, safe)
        finally:
            if period and not cancelled:
                self.state["last_period"] = period  # и при сбое: следующая попытка — в следующий срок или по кнопке
            self.running = False
            self._store.async_delay_save(lambda: self.state, 5)
            self.hub._notify_listeners()  # noqa: SLF001
        if error is None:
            await self.hub.async_check()  # «важно» → оповещение сразу
        elif period is None:
            raise HomeAssistantError(safe or error)

    def condition(self, settings: dict[str, Any]) -> alerts.Condition | None:
        """Оповещение «ИИ: важное» — пока последний разбор важный; новый разбор снимает прежнее."""
        if "ai" not in (settings.get("kinds") or []) or not self.settings.get("entity"):
            return None
        result, at, host = self.state.get("result"), self.state.get("at"), self.host()
        got = ai_result.alert(result) if isinstance(result, dict) else None
        if not got or not at or not host:
            return None
        title, message = got
        return alerts.Condition(host, "ai", str(at)[:16], alerts.IMPORTANT, title, message)
