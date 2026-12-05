"""Прогноз расхода и денег по месячной истории — общий для газа и света. Чистый stdlib.

cons    — {(год, месяц): расход за месяц} (м³ или кВт·ч, модели всё равно);
seasons — {календарный месяц: сезон} ("winter"/"summer" у газа, "all" у света);
tiers   — {сезон: [(начало, конец|None, цена), ...]} — последние известные ступени.

Прогноз месяца = годовой уровень × сезонная доля месяца:
  уровень — расход последних 12 закрытых месяцев;
  доля — часть месяца в 12-месячном окне того же расположения, за 3 окна (сдвиг 0/1/2 года, веса 3/2/1).
Так снижение или рост расхода учитывается сразу, а форма сезона берётся из истории.
Текущий месяц = факт (so_far по last_day) + оценка × доля оставшихся дней.

С моделью по погоде (core/weather_model.py, с 1.3.0) расход месяцев берётся из model_units:
{(год, месяц): {"units", "temp", "rest"}} — сумма по дням модели «расход от температуры»;
текущий месяц = факт + модель на оставшиеся дни. Без модели (нет погоды или мало данных) —
прежний способ. Деньги — всегда по ступеням своего месяца (tier_cost от объёма месяца).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from .periods import MONTHS_RU, days_in_month, next_month, period_key, prev_month

Tier = tuple[float, float | None, float]

YEAR_WEIGHTS = (3, 2, 1)  # окно 0 (последние 12 мес.), 1 (год назад), 2 (два года назад)
MIN_MONTHS = 11           # окно полное, если в нём не меньше 11 месяцев с данными
HORIZON = 12
RUNWAY_HORIZON = 24


# ---------- ступени тарифа ----------

def tier_cost(units: float, tiers: list[Tier]) -> float:
    """Стоимость объёма по ступеням; сверх последней границы — по цене последней ступени."""
    if not tiers or units <= 0:
        return 0.0
    cost = 0.0
    for i, (start, end, price) in enumerate(tiers):
        last = i == len(tiers) - 1
        top = None if last else end
        if units <= start:
            break
        portion = (min(units, top) if top is not None else units) - start
        cost += max(portion, 0.0) * price
    return round(cost, 2)


def tier_status(units: float, tiers: list[Tier]) -> dict[str, Any]:
    """Цена на текущей ступени, её граница и сколько осталось до следующей."""
    if not tiers:
        return {"price": None, "tier": None, "tier_end": None, "remaining": None}
    for i, (_start, end, price) in enumerate(tiers):
        last = i == len(tiers) - 1
        if last or end is None or units < end:
            return {
                "price": price,
                "tier": i + 1,
                "tier_end": None if last else end,
                "remaining": None if last or end is None else round(end - units, 3),
            }
    return {"price": tiers[-1][2], "tier": len(tiers), "tier_end": None, "remaining": None}


def tiers_text(tiers: list[Tier], unit: str) -> str:
    parts = []
    for start, end, price in tiers:
        rng = f"{start:g}–{end:g}" if end is not None else f"от {start:g}"
        parts.append(f"{rng} {unit}: {price:g}")
    return "; ".join(parts)


def _pick(tiers: dict[str, list[Tier]], season: str) -> list[Tier]:
    """Ступени сезона; если их нет — первые известные."""
    return tiers.get(season) or next((t for t in tiers.values() if t), [])


# ---------- окна и оценка месяца ----------

def _sum_window(cons: dict[tuple[int, int], float], end: tuple[int, int], count: int) -> tuple[float, int]:
    y, m = end
    total, have = 0.0, 0
    for _ in range(count):
        if (y, m) in cons:
            total += cons[(y, m)]
            have += 1
        y, m = prev_month(y, m)
    return total, have


def windows(cons: dict[tuple[int, int], float], current: tuple[int, int]) -> list[dict[str, Any]]:
    """12-месячные окна, заканчивающиеся месяцем перед текущим, сдвинутые на 0/1/2 года назад."""
    end_y, end_m = prev_month(*current)
    out = []
    for k in range(len(YEAR_WEIGHTS)):
        end = (end_y - k, end_m)
        total, have = _sum_window(cons, end, 12)
        out.append({"k": k, "end": end, "total": total, "full": have >= MIN_MONTHS and total > 0})
    return out


def trend_factor(cons: dict[tuple[int, int], float], current: tuple[int, int]) -> float:
    """Расход последних 12 закрытых месяцев к 12 месяцам перед ними (1.0, если данных мало)."""
    w = windows(cons, current)
    if not (w[0]["full"] and w[1]["full"]):
        return 1.0
    return round(w[0]["total"] / w[1]["total"], 3)


def _in_window(month: int, end: tuple[int, int]) -> tuple[int, int]:
    """Год, в котором календарный месяц month попадает в 12-месячное окно, кончающееся end."""
    end_y, end_m = end
    return (end_y if month <= end_m else end_y - 1, month)


def month_estimate(cons: dict[tuple[int, int], float], month: int, wins: list[dict[str, Any]]) -> dict[str, Any]:
    """Оценка календарного месяца: уровень окна 0 × взвешенная доля месяца в полных окнах.

    Если полного окна 0 нет (истории меньше года) — взвешенное среднее того же месяца."""
    basis: dict[str, float] = {}
    share, share_w, plain, plain_w = 0.0, 0, 0.0, 0
    for win, w in zip(wins, YEAR_WEIGHTS):
        ym = _in_window(month, win["end"])
        v = cons.get(ym)
        if v is None:
            continue
        basis[str(ym[0])] = v
        plain += v * w
        plain_w += w
        if win["full"]:
            share += v / win["total"] * w
            share_w += w
    if wins and wins[0]["full"] and share_w:
        units = wins[0]["total"] * share / share_w
    elif plain_w:
        units = plain / plain_w
    else:
        return {"units": None, "basis": basis}
    return {"units": round(units, 1), "basis": basis}


# ---------- прогноз ----------

def build(
    cons: dict[tuple[int, int], float],
    today: date,
    *,
    seasons: dict[int, str],
    tiers: dict[str, list[Tier]],
    balance: float | None,
    paid_daily: list[tuple[date, float]] | None = None,
    so_far: float = 0.0,
    last_day: int = 0,
    model_units: dict[tuple[int, int], dict[str, Any]] | None = None,
    model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Прогноз на 12 (и запас до 24) месяцев. balance: + = переплата."""
    current = (today.year, today.month)
    wins = windows(cons, current)
    trend = trend_factor(cons, current)

    forecast = []
    y, m = current
    for i in range(RUNWAY_HORIZON):
        mu = (model_units or {}).get((y, m))
        est = {"units": round(mu["units"], 1), "basis": {"model": "weather"}} if mu else month_estimate(cons, m, wins)
        season = seasons.get(m, "all")
        units = est["units"]
        if i == 0:
            # текущий месяц: факт + оценка на оставшиеся дни (по модели — по дням и их погоде)
            days = days_in_month(y, m)
            fact = max(so_far, cons.get((y, m)) or 0.0)
            if mu and "rest" in mu:
                rest = mu["rest"] if last_day < days else 0.0
            else:
                rest = (units or 0.0) * (days - last_day) / days
            units = round(fact + rest, 1) if (units is not None or fact) else None
        forecast.append(
            {
                "period": period_key(y, m),
                "name": f"{MONTHS_RU[m - 1]} {y}",
                "season": season,
                "units": units,
                "cost": None if units is None else tier_cost(units, _pick(tiers, season)),
                "last_year_units": cons.get((y - 1, m)),
                "basis": est["basis"],
                "so_far": so_far if i == 0 else None,
                "temp": mu.get("temp") if mu else None,
            }
        )
        y, m = next_month(y, m)

    year12 = forecast[:HORIZON]
    total_units = round(sum(f["units"] or 0 for f in year12), 1)
    total_cost = round(sum(f["cost"] or 0 for f in year12), 2)

    enough_until = None
    enough_months = None
    if balance is not None:
        left = balance
        for i, f in enumerate(forecast):
            cost = f["cost"] or 0
            if left - cost < 0:
                # день месяца, когда деньги кончатся: пропорционально доле начисления
                fy, fm = int(f["period"][:4]), int(f["period"][5:7])
                days = days_in_month(fy, fm)
                day = int(days * max(left, 0.0) / cost) if cost else days
                enough_until = date(fy, fm, min(max(day, 1), days)).isoformat()
                enough_months = i
                break
            left -= cost

    since = date(today.year - 1, today.month, 1)
    paid12 = round(sum(v for d, v in (paid_daily or []) if d >= since), 2)

    season_now = seasons.get(today.month, "all")
    cur_actual = max(so_far, cons.get(current) or 0.0)
    status = tier_status(cur_actual, tiers.get(season_now) or [])
    recommended = None
    if balance is not None:
        need = max(0.0, total_cost - balance) / HORIZON
        recommended = float(-(-int(need) // 1000) * 1000)  # вверх до 1000 сум

    return {
        "method": "weather" if model_units else "history",
        "model": model,
        "trend": trend,
        "current": forecast[0],
        "months": year12,
        "total_12m_units": total_units,
        "total_12m_cost": total_cost,
        "enough_until": enough_until,
        "enough_months": enough_months,
        "recommended_payment": recommended,
        "paid_12m": paid12,
        "avg_payment_12m": round(paid12 / 12, 2),
        "balance_in_12m": None if balance is None else round(balance + paid12 - total_cost, 2),
        "tier": {
            "season_now": season_now,
            "used_this_month": cur_actual,
            "price_now": status["price"],
            "tier_now": status["tier"],
            "tier_end": status["tier_end"],
            "remaining": status["remaining"],
        },
        "level_12m": round(wins[0]["total"], 1) if wins[0]["full"] else None,
    }
