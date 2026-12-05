"""ИИ-разбор: схема ответа для ai_task.generate_data, проверка ответа, «важно» → текст оповещения.

Чистый stdlib, без относительных импортов: файл грузят и отдельно (tools/ai_schema_check.py в контейнере HA).
"""
from __future__ import annotations

import math
from typing import Any

UTILITIES = ("gas", "power", "water")
NAMES = {"gas": "газ", "power": "свет", "water": "вода"}
SUMMARY_MAX = 1000
TEXT_MAX = 500
IMPORTANT_MAX = 300
TIPS_MAX = 3
RATIO_MAX = 5.0
BAD_NUMBERS = "ИИ ошибся в числах"
ALERT_TITLE = "ИИ: важное"

_TEXT = {"text": {"multiline": True}}
_NUM = {"number": {"mode": "box"}}


def _field(selector: dict[str, Any], required: bool) -> dict[str, Any]:
    return {"selector": selector, "required": required}


def utility_fields(with_forecast: bool) -> dict[str, Any]:
    """Поля одной услуги. Числа необязательны: если данных нет, ИИ их пропускает."""
    fields = {
        "comment": _field(_TEXT, True),
        "plan_units": _field(_NUM, False),
        "plan_sum": _field(_NUM, False),
        "per_day_units": _field(_NUM, False),
        "tier_note": _field(_TEXT, True),
        "tips": _field(_TEXT, True),
    }
    if with_forecast:
        fields.update(
            ai_month_units=_field(_NUM, False),
            ai_year_units=_field(_NUM, False),
            ai_why=_field(_TEXT, True),
        )
    return fields


def structure(utilities: list[str], with_forecast: bool, flat: bool = False) -> dict[str, Any]:
    """Поле structure службы ai_task.generate_data: {имя: {description, required, selector}}.

    flat=True — поля услуг на верхнем уровне (gas_plan_units …), если вложенные объекты не проходят."""
    out: dict[str, Any] = {
        "summary": {"description": "Общий вывод по всем услугам, до 4 предложений.",
                    "required": True, "selector": _TEXT},
        "important": {"description": "Есть ли что-то важное (правило 4 задания).",
                      "required": True, "selector": {"boolean": {}}},
        "important_text": {"description": "Если important — одна-две фразы, что сделать; иначе пусто.",
                           "required": True, "selector": _TEXT},
    }
    for u in UTILITIES:
        if u not in utilities:
            continue
        fields = utility_fields(with_forecast)
        if flat:
            for name, f in fields.items():
                out[f"{u}_{name}"] = {"description": f"{NAMES[u]}: {name}", **f}
        else:
            out[u] = {"description": f"Разбор: {NAMES[u]}.", "required": True,
                      "selector": {"object": {"fields": fields}}}
    return out


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _num(value: Any) -> float | None:
    """Только конечные неотрицательные числа."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return round(float(value), 1)


def _sane(ai: float | None, ours: float | None) -> bool:
    """ИИ-прогноз не дальше чем в RATIO_MAX раз от нашего (в обе стороны); без нашего — верим."""
    if ai is None or not ours:
        return True
    ratio = ai / ours
    return 1 / RATIO_MAX < ratio < RATIO_MAX


def _tips(value: Any) -> list[str]:
    lines = (line.strip().lstrip("-•*").strip() for line in _text(value, TEXT_MAX).splitlines())
    return [line for line in lines if line][:TIPS_MAX]


def clean(raw: Any, ours: dict[str, dict[str, float | None]], utilities: list[str],
          with_forecast: bool) -> dict[str, Any]:
    """Ответ ИИ → то, что показываем. Битые числа отбрасываются; пустой/не-JSON ответ — ValueError."""
    if not isinstance(raw, dict):
        raise ValueError("Ответ ИИ — не JSON-объект.")
    out: dict[str, Any] = {
        "summary": _text(raw.get("summary"), SUMMARY_MAX),
        "important": raw.get("important") is True,
        "important_text": _text(raw.get("important_text"), IMPORTANT_MAX),
        "utilities": {},
        "warnings": [],
    }
    for u in utilities:
        part = raw.get(u)
        if not isinstance(part, dict):  # плоская схема: gas_plan_units …
            part = {k[len(u) + 1:]: v for k, v in raw.items() if isinstance(k, str) and k.startswith(u + "_")}
        if not part:
            continue
        item: dict[str, Any] = {
            "comment": _text(part.get("comment"), TEXT_MAX),
            "plan_units": _num(part.get("plan_units")),
            "plan_sum": _num(part.get("plan_sum")),
            "per_day_units": _num(part.get("per_day_units")),
            "tier_note": _text(part.get("tier_note"), TEXT_MAX),
            "tips": _tips(part.get("tips")),
        }
        if with_forecast:
            month, year = _num(part.get("ai_month_units")), _num(part.get("ai_year_units"))
            mine = ours.get(u) or {}
            bad = not _sane(month, mine.get("month_units")) or not _sane(year, mine.get("year_units"))
            if bad:
                month = year = None
                out["warnings"].append(f"{NAMES[u].capitalize()}: {BAD_NUMBERS}")
            item.update(ai_month_units=month, ai_year_units=year, ai_why=_text(part.get("ai_why"), TEXT_MAX),
                        forecast_note=BAD_NUMBERS if bad else "")
        out["utilities"][u] = item
    if not out["summary"] and not out["utilities"]:
        raise ValueError("Ответ ИИ пустой.")
    return out


def alert(result: dict[str, Any]) -> tuple[str, str] | None:
    """«Важно» → (заголовок, текст) оповещения; иначе None."""
    if not result.get("important"):
        return None
    text = result.get("important_text") or result.get("summary") or ""
    return (ALERT_TITLE, text) if text else None
