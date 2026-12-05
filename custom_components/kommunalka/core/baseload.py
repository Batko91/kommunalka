"""«Фон дома» по суточному расходу света. Чистый stdlib.

Без почасовых данных фон = расход самых тихих дней: 7,5-й перцентиль суток за 90 дней → Вт
(кВт·ч / 24 ч). Рост: тихие дни последних 14 суток (10-й перцентиль) выше прежнего фона на 25 %
и не меньше чем на 30 Вт — и так же выше тех же дней год назад: в доме появилось что-то,
что работает всегда.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

PCT_BASE = 7.5
PCT_RECENT = 10.0
GROWTH = 1.25
GROWTH_MIN_W = 30.0


def percentile(values: list[float], pct: float) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    pos = (len(vals) - 1) * pct / 100
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def watts(kwh_per_day: float) -> float:
    return round(kwh_per_day * 1000 / 24, 0)


def baseload(points: list[tuple[date, float]], end: date, days: int = 90) -> float | None:
    """Фон, Вт, за `days` дней по `end` включительно (нужно ≥ 30 дней данных)."""
    vals = [y for d, y in points if end - timedelta(days=days - 1) <= d <= end and y > 0]
    if len(vals) < 30:
        return None
    p = percentile(vals, PCT_BASE)
    return None if p is None else watts(p)


def growth(points: list[tuple[date, float]], end: date) -> dict[str, Any] | None:
    """Тихие дни последних 14 суток против фона 90 дней до них И тех же 14 дней год назад.

    Сравнение с прошлым годом отсекает сезон (осенью фон растёт у всех: свет, обогрев) —
    на истории дома без него было 1–7 ложных «ростов» в год, с ним — 3 за 5 лет.
    Нет данных годичной давности — не тревожим (rising = False, year_ago_w = None).
    """
    have = {d: y for d, y in points if y is not None and y > 0}
    recent = [have[end - timedelta(days=i)] for i in range(14) if end - timedelta(days=i) in have]
    if len(recent) < 10:
        return None
    before = baseload(points, end - timedelta(days=14))
    p = percentile(recent, PCT_RECENT)
    if before is None or p is None:
        return None
    now = watts(p)
    ago = [have[end - timedelta(days=365 + i)] for i in range(14) if end - timedelta(days=365 + i) in have]
    year_ago = watts(percentile(ago, PCT_RECENT)) if len(ago) >= 10 else None

    def above(ref: float) -> bool:
        return now > ref * GROWTH and now - ref >= GROWTH_MIN_W

    return {
        "now_w": now,
        "before_w": before,
        "year_ago_w": year_ago,
        "rising": above(before) and year_ago is not None and above(year_ago),
    }
