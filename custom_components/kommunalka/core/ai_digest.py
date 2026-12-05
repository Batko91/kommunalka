"""Сводка для ИИ-разбора: только поля из списка разрешённых. Чистый stdlib, без относительных импортов.

Сводка не копирует снимки, а собирается заново по списку полей: новые поля кабинетов (личные данные,
номера счётчиков) сами в неё не попадают. Контракт — ALLOWED_PATHS; tests/test_ai_digest.py проверяет,
что сводка в него укладывается и личного в ней нет, tools/ai_live_check.py — то же на живом HA.
"""
from __future__ import annotations

import calendar
from datetime import date
from typing import Any

UTILITIES = ("gas", "power", "water")
UNITS = {"gas": "м³", "power": "кВт·ч", "water": "м³"}
MONTHS_BACK = 24
NEXT_MONTHS = 12
WEATHER_DAYS = 16
LIST_MAX = 10
BALANCE_NOTE = "balance: плюс — переплата, минус — долг"

ROW_KEYS = ("month", "units", "accrued", "paid")
FORECAST_KEYS = ("method", "total_12m_units", "total_12m_cost", "recommended_payment", "enough_until",
                 "balance_in_12m", "level_12m")
MONTH_KEYS = ("period", "units", "cost", "so_far", "temp", "last_year_units")
NEXT_KEYS = ("period", "units", "cost", "temp")
TARIFF_KEYS = ("season_now", "used_this_month", "price_now", "tier_now", "tier_end", "remaining",
               "tiers", "winter", "summer")
CLOSED_KEYS = ("period", "units", "cost", "paid", "units_year_ago")
ANOMALY_KEYS = ("date", "rule", "z")
ALERT_KEYS = ("kind", "level", "title", "message")
EXPORT_KEYS = ("month", "taken_kwh", "exported_kwh")

_UTILITY_PATHS = (
    ("unit", "balance", "month_used", "last_data", "norm", "reading_due", "last_reading_date")
    + tuple(f"months[].{k}" for k in ROW_KEYS)
    + tuple(f"forecast.{k}" for k in FORECAST_KEYS + ("recent",))
    + tuple(f"forecast.month.{k}" for k in MONTH_KEYS)
    + tuple(f"forecast.next_months[].{k}" for k in NEXT_KEYS)
    + tuple(f"forecast.tariff.{k}" for k in TARIFF_KEYS) + ("forecast.tariff.winter_months[]",)
    + tuple(f"closed_month.{k}" for k in CLOSED_KEYS)
    + tuple(f"anomalies[].{k}" for k in ANOMALY_KEYS)
    + tuple(f"alerts[].{k}" for k in ALERT_KEYS)
    + tuple(f"export_months[].{k}" for k in EXPORT_KEYS)
)
ALLOWED_PATHS = frozenset(
    ("today", "days_in_month", "days_left", "language", "currency", "balance_note",
     "weather.months[].month", "weather.months[].t",
     "weather.months[].norm", "weather.forecast[].day", "weather.forecast[].t")
    + tuple(f"utilities.{u}.{p}" for u in UTILITIES for p in _UTILITY_PATHS)
)


def _value(v: Any) -> Any:
    """Только простые значения; дробные — с 2 знаками (меньше токенов)."""
    if v is None or isinstance(v, (bool, str, int)):
        return v
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, date):
        return v.isoformat()
    return None


def pick(src: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(src, dict):
        return {}
    out = {}
    for k in keys:
        v = _value(src.get(k))
        if v is not None:
            out[k] = v
    return out


def pick_list(src: Any, keys: tuple[str, ...], limit: int, last: bool = False) -> list[dict[str, Any]]:
    rows = [r for r in (pick(x, keys) for x in (src if isinstance(src, list) else [])) if r]
    return rows[-limit:] if last else rows[:limit]


def _month_back(today: date, n: int) -> str:
    y, m = today.year, today.month - n
    while m <= 0:
        m += 12
        y -= 1
    return f"{y:04d}-{m:02d}"


def gas_rows(osv_months: Any) -> list[dict[str, Any]]:
    """ОСВ газа {«ГГГГ-ММ»: строка} → месяцы сводки."""
    if not isinstance(osv_months, dict):
        return []
    return [{"month": k, "units": v.get("gas"), "accrued": v.get("accrual_total"), "paid": v.get("repayment_total")}
            for k, v in sorted(osv_months.items()) if isinstance(k, str) and len(k) == 7 and isinstance(v, dict)]


def weather_part(days: dict[str, Any], forecast: dict[str, Any], today: date) -> dict[str, Any]:
    by_month: dict[str, list[float]] = {}
    for day, t in (days or {}).items():
        if isinstance(day, str) and len(day) >= 7 and isinstance(t, (int, float)) and not isinstance(t, bool):
            by_month.setdefault(day[:7], []).append(float(t))
    by_cal: dict[str, list[float]] = {}
    for key, ts in by_month.items():
        by_cal.setdefault(key[5:7], []).extend(ts)
    norm = {m: sum(ts) / len(ts) for m, ts in by_cal.items()}
    first = _month_back(today, MONTHS_BACK - 1)
    months = [{"month": k, "t": round(sum(ts) / len(ts), 1), "norm": round(norm[k[5:7]], 1)}
              for k, ts in sorted(by_month.items()) if k >= first]
    start = today.isoformat()
    fc = [{"day": d, "t": round(float(t), 1)} for d, t in sorted((forecast or {}).items())
          if isinstance(d, str) and d >= start and isinstance(t, (int, float)) and not isinstance(t, bool)]
    return {"months": months, "forecast": fc[:WEATHER_DAYS]}


def forecast_part(fc: Any) -> dict[str, Any]:
    if not isinstance(fc, dict) or not fc:
        return {}
    out = pick(fc, FORECAST_KEYS)
    model = fc.get("model")
    out["recent"] = bool(isinstance(model, dict) and model.get("recent"))
    month = pick(fc.get("current"), MONTH_KEYS)
    if month:
        out["month"] = month
    rest = fc.get("months")
    nxt = pick_list(rest[1:NEXT_MONTHS + 1] if isinstance(rest, list) else [], NEXT_KEYS, NEXT_MONTHS)
    if nxt:
        out["next_months"] = nxt
    tariff = fc.get("tariff") if isinstance(fc.get("tariff"), dict) else {}
    t = pick(tariff, TARIFF_KEYS)
    winter = [x for x in (tariff.get("winter_months") or []) if isinstance(x, str)]
    if winter:
        t["winter_months"] = winter
    if t:
        out["tariff"] = t
    return out


def utility_part(u: str, snap: dict[str, Any], found: dict[str, Any], active: list[Any]) -> dict[str, Any]:
    rows = gas_rows(snap.get("osv_months")) if u == "gas" else snap.get("month_rows")
    out: dict[str, Any] = {"unit": UNITS[u], "months": pick_list(rows, ROW_KEYS, MONTHS_BACK, last=True)}
    out.update(pick(snap, ("balance", "month_used", "last_data")))
    fc = forecast_part(snap.get("forecast"))
    if fc:
        out["forecast"] = fc
    closed = pick(snap.get("closed_month"), CLOSED_KEYS)
    if closed:
        out["closed_month"] = closed
    out["anomalies"] = pick_list((found or {}).get("anomalies"), ANOMALY_KEYS, LIST_MAX)
    # своё же прошлое «ИИ: важное» в ИИ не отправляем — иначе он спорит сам с собой
    out["alerts"] = pick_list([a for a in active if isinstance(a, dict) and a.get("kind") != "ai"],
                              ALERT_KEYS, LIST_MAX)
    if u == "gas":
        out.update(pick(snap, ("norm",)))
    elif u == "water":
        out["reading_due"] = bool(snap.get("reading_due"))
        last = snap.get("last_reading")
        day = last.get("date") if isinstance(last, dict) else None
        if isinstance(day, str):
            out["last_reading_date"] = day
    elif u == "power":
        exported = pick_list(snap.get("export_months"), EXPORT_KEYS, MONTHS_BACK, last=True)
        if exported:
            out["export_months"] = exported
    return out


def build(snaps: dict[str, dict[str, Any]], found: dict[str, Any], active: dict[str, list[Any]],
          weather_days: dict[str, Any], weather_forecast: dict[str, Any], today: date, language: str) -> dict[str, Any]:
    days = calendar.monthrange(today.year, today.month)[1]
    return {
        "today": today.isoformat(),
        "days_in_month": days,
        # осталось, включая сегодня: month_used обычно по вчера; прошло = days_in_month − days_left
        "days_left": days - today.day + 1,
        "language": language,
        "currency": "сум",
        "balance_note": BALANCE_NOTE,
        "weather": weather_part(weather_days, weather_forecast, today),
        "utilities": {u: utility_part(u, snaps[u], (found or {}).get(u) or {}, (active or {}).get(u) or [])
                      for u in UTILITIES if u in snaps},
    }


def ours(snaps: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Наш прогноз месяца и 12 месяцев — для проверки ИИ-прогноза (ai_result.clean)."""
    out = {}
    for u in UTILITIES:
        fc = (snaps.get(u) or {}).get("forecast") or {}
        cur = fc.get("current") or {}
        out[u] = {"month_units": cur.get("units"), "year_units": fc.get("total_12m_units")}
    return out


def key_paths(obj: Any, prefix: str = "") -> list[str]:
    """Пути к листьям: utilities.gas.months[].units. Пустые списки и словари путей не дают."""
    out: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (dict, list)):
                out.update(key_paths(v, p))
            else:
                out.add(p)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                out.update(key_paths(v, prefix + "[]"))
            else:
                out.add(prefix + "[]")
    return sorted(out)
