"""Газ: показания счётчика, шкалы тарифа ОСВ и прогноз (адаптер над core.forecast). Чистый stdlib.

Вход — кэш ОСВ координатора: {"ГГГГ-ММ": {"row": строка m-accounts, "rates": [...], "groups": [...],
"readings": [...]}}. Модель прогноза общая с электричеством — см. core/forecast.py:
уровень последних 12 закрытых месяцев × сезонная доля; текущий месяц = факт по суточным показаниям
+ оценка × доля оставшихся дней. Начисление — по ступеням своего сезона (последние известные цены).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from ..core import forecast as core
from ..core import weather_model as wm
from ..core.forecast import month_estimate, tier_cost, tier_status, trend_factor, windows  # noqa: F401
from ..core.periods import MONTHS_RU, next_month  # noqa: F401
from .osv import OLD_TARIFF, as_list, period_key, row_period
from .parsing import _TASHKENT, _num, parse_dt

DAILY_WINDOW = 7
DEFAULT_WINTER = {11, 12, 1, 2, 3}

# поля строки показаний, которые храним (сайт: reading_date, reading_value, created_date,
# corrected_reading, last_reading_value, gas_consume, status_name)
READING_FIELDS = (
    "reading_date", "reading_value", "created_date", "corrected_reading",
    "last_reading_value", "gas_consume", "consume", "status_name", "readings_date", "readings_value",
)


def _key_ym(key: str) -> tuple[int, int]:
    return int(key[:4]), int(key[5:7])


def slim_readings(rows: Any) -> list[dict[str, Any]]:
    return [{k: r.get(k) for k in READING_FIELDS if r.get(k) not in (None, "")} for r in as_list(rows)]


def reading_points(months: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Все показания из кэша: [{date ISO, value м³, consume м³|None}], по возрастанию даты, без дублей."""
    seen: dict[str, dict[str, Any]] = {}
    for m in months.values():
        for r in m.get("readings") or []:
            dt = parse_dt(r.get("reading_date") or r.get("readings_date") or r.get("created_date"))
            value = _num(r.get("reading_value"))
            if value is None:
                value = _num(r.get("corrected_reading"))
            if value is None:
                value = _num(r.get("readings_value"))
            if dt is None or value is None:
                continue
            day = dt.astimezone(_TASHKENT).date().isoformat()
            consume = _num(r.get("gas_consume"))
            if consume is None:
                consume = _num(r.get("consume"))
            created = _num(r.get("created_date")) or 0.0
            old = seen.get(day)
            if old is None or created >= old["_created"]:
                seen[day] = {"date": day, "value": value, "consume": consume, "_created": created}
    return [{k: v for k, v in p.items() if k != "_created"} for _, p in sorted(seen.items())]


def daily_rate(points: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Средний суточный расход за последние DAILY_WINDOW дней с показаниями.

    Если суточного расхода в показаниях нет — по разнице двух последних показаний."""
    with_consume = [p for p in points if p.get("consume") is not None]
    if with_consume:
        last = with_consume[-DAILY_WINDOW:]
        first_day = date.fromisoformat(last[0]["date"])
        last_day = date.fromisoformat(last[-1]["date"])
        days = (last_day - first_day).days + 1
        return {
            "m3_per_day": round(sum(p["consume"] for p in last) / max(days, 1), 2),
            "from": last[0]["date"],
            "to": last[-1]["date"],
            "days": days,
        }
    if len(points) < 2:
        return None
    last = points[-1]
    for prev in reversed(points[:-1]):
        days = (date.fromisoformat(last["date"]) - date.fromisoformat(prev["date"])).days
        if days > 0 and last["value"] >= prev["value"]:
            return {
                "m3_per_day": round((last["value"] - prev["value"]) / days, 2),
                "from": prev["date"],
                "to": last["date"],
                "days": days,
            }
    return None


def month_so_far(points: list[dict[str, Any]], year: int, month: int) -> tuple[float, int]:
    """(м³ по суточным показаниям в этом месяце, последний день месяца с показанием или 0)."""
    key = period_key(year, month)
    mine = [p for p in points if p["date"][:7] == key and p.get("consume") is not None]
    if not mine:
        return 0.0, 0
    return round(sum(p["consume"] for p in mine), 3), int(mine[-1]["date"][8:10])


def _groups_of(m: dict[str, Any]) -> list[dict[str, Any]]:
    return [g for g in as_list(m.get("groups")) if _num(g.get("tariff_amount")) is not None]


def _tiers(groups: list[dict[str, Any]]) -> list[tuple[float, float | None, float]]:
    out = []
    for g in groups:
        price = _num(g.get("tariff_amount")) or 0.0
        start = _num(g.get("consume_start")) or 0.0
        end = _num(g.get("consume_end"))
        out.append((start, end, price))
    return sorted(out)


def season_map(months: dict[str, dict[str, Any]]) -> dict[int, bool]:
    """Календарный месяц → зима? (по последнему году, где у месяца были шкалы)."""
    seen: dict[int, bool] = {}
    for key in sorted(months):
        groups = _groups_of(months[key])
        if groups:
            seen[_key_ym(key)[1]] = any(_num(g.get("is_winter")) == 1 for g in groups)
    return {m: seen.get(m, m in DEFAULT_WINTER) for m in range(1, 13)}


def tariff_now(months: dict[str, dict[str, Any]]) -> dict[str, list[tuple[float, float | None, float]]]:
    """Последние известные ступени для зимы и лета (без «старого тарифа» 380)."""
    out: dict[str, list[tuple[float, float | None, float]]] = {}
    for key in sorted(months, reverse=True):
        groups = [g for g in _groups_of(months[key]) if _num(g.get("tariff_amount")) != OLD_TARIFF]
        if not groups:
            continue
        season = "winter" if any(_num(g.get("is_winter")) == 1 for g in groups) else "summer"
        out.setdefault(season, _tiers(groups))
        if len(out) == 2:
            break
    return out


def tariff_history(months: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Периоды с одинаковыми ступенями (по сезонам), от старых к новым."""
    out: list[dict[str, Any]] = []
    for key in sorted(months):
        groups = _groups_of(months[key])
        if not groups:
            continue
        season = "winter" if any(_num(g.get("is_winter")) == 1 for g in groups) else "summer"
        text = tiers_text(_tiers(groups))
        same = next((h for h in reversed(out) if h["season"] == season), None)
        if same is not None and same["tiers"] == text:
            same["to"] = key
        else:
            out.append({"season": season, "from": key, "to": key, "tiers": text})
    return out


def monthly_consumption(months: dict[str, dict[str, Any]]) -> dict[tuple[int, int], float]:
    out: dict[tuple[int, int], float] = {}
    for m in months.values():
        row = m.get("row") or {}
        period = row_period(row)
        if period is None:
            continue
        gas = _num(row.get("gas_consume_meter"))
        if gas is None:
            gas = _num(row.get("gas_consume_standart"))
        if gas is not None:
            out[period] = gas
    return out


def tiers_text(tiers: list[core.Tier]) -> str:
    return core.tiers_text(tiers, "м³")


def build(
    months: dict[str, dict[str, Any]],
    today: date,
    balance: float | None,
    paid_daily: list[tuple[date, float]] | None = None,
    weather: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Прогноз газа: core.build по ОСВ + сезоны, шкалы и суточные показания кабинета.

    balance — как на сайте (+ = переплата). weather — модель «расход от температуры» от хаба:
    объём месяцев по ней, деньги — по шкале соцнормы своего сезона."""
    cons = monthly_consumption(months)
    flags = season_map(months)
    found = tariff_now(months)
    tiers = {"winter": found.get("winter") or [], "summer": found.get("summer") or []}
    points = reading_points(months)
    so_far, last_day = month_so_far(points, today.year, today.month)
    model_units, model = wm.for_forecast(weather, today, last_day=last_day)
    res = core.build(
        cons,
        today,
        seasons={m: "winter" if flags[m] else "summer" for m in range(1, 13)},
        tiers=tiers,
        balance=balance,
        paid_daily=paid_daily,
        so_far=so_far,
        last_day=last_day,
        model_units=model_units,
        model=model,
    )
    res["tariff"] = {
        **res.pop("tier"),
        "winter": tiers_text(tiers["winter"]),
        "summer": tiers_text(tiers["summer"]),
        "winter_months": [MONTHS_RU[m - 1] for m in range(1, 13) if flags[m]],
    }
    res["tariff_history"] = tariff_history(months)
    res["readings_daily"] = daily_rate(points)
    return res
