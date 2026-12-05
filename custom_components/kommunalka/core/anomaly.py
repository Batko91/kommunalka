"""Аномалии суточного расхода. Чистый stdlib.

Пороги подобраны прогоном по всей истории дома (05.12.2026, газ 1925 дней, свет 2082 дня).
Спецификация предлагала z > 3 / три дня z > 2 / CUSUM: на этих данных это 12–57 срабатываний в год
у газа и до 103 у света. Цель — не больше 1–2 ложных в год, поэтому:

Газ — остаток «факт − модель по погоде» (модель своего отопительного сезона). Тревога, если ДВА дня
подряд расход выше модели: относительный z > 5 и абсолютный z > 4 (второй день; первый — относительный
z > 3), и каждый день не меньше 2 м³ сверх ожидания. На истории: 1 раз за 5 лет (2025).
z = (x − медиана) / (1,4826·MAD) по предыдущим 365 дням — устойчиво к выбросам.

Свет — «рекорд»: сутки в 1,5 раза больше любого из 28 предыдущих дней и на 10 кВт·ч выше их медианы.
На истории: 3 раза в 2021, 1 в 2026.

Дни «размазанного» расхода (3+ одинаковых значения подряд: кабинет делил пропуск поровну) из анализа
исключаются. Правила: газ 0 два дня при T < 5 °C, застывший счётчик (ноль подряд: газ 3 дня, свет
2 дня), пропуск дня в показаниях света.
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import median
from typing import Any

WINDOW = 365
MIN_HISTORY = 60
MAD_SCALE = 1.4826
GAS_Z_REL = 5.0
GAS_Z_ABS = 4.0
GAS_Z_REL_FIRST = 3.0
GAS_MIN_EXCESS = 2.0  # м³ сверх модели в каждый из двух дней
POWER_RECORD = 1.5
POWER_MIN_EXCESS = 10.0  # кВт·ч сверх медианы 28 дней
FLAT_RUN = 3


def robust_z(history: list[float], value: float) -> float | None:
    if len(history) < MIN_HISTORY:
        return None
    med = median(history)
    mad = median(abs(v - med) for v in history)
    if mad <= 1e-9:
        return None
    return (value - med) / (MAD_SCALE * mad)


def z_scores(resid: list[tuple[date, float]], window: int = WINDOW, since: date | None = None) -> dict[date, float]:
    """z каждого дня (начиная с since) по предыдущим `window` дням; сам день не входит."""
    resid = sorted(resid)
    out: dict[date, float] = {}
    for i, (day, value) in enumerate(resid):
        if since is not None and day < since:
            continue
        start = day - timedelta(days=window)
        hist = [v for d, v in resid[max(0, i - window):i] if d >= start]
        z = robust_z(hist, value)
        if z is not None:
            out[day] = round(z, 2)
    return out


def flat_days(points: list[tuple[date, float]], run: int = FLAT_RUN, eps: float = 1e-6) -> set[date]:
    """Дни, где кабинет «размазал» пропуск: run+ одинаковых значений подряд (не нули)."""
    pts = sorted(points)
    bad: set[date] = set()
    i = 0
    while i < len(pts):
        j = i
        while (j + 1 < len(pts) and abs(pts[j + 1][1] - pts[i][1]) <= eps
               and (pts[j + 1][0] - pts[j][0]).days == 1):
            j += 1
        if j - i + 1 >= run and abs(pts[i][1]) > eps:
            bad |= {p[0] for p in pts[i:j + 1]}
        i = j + 1
    return bad


def gas_events(points: list[tuple[date, float]], expected: dict[date, float],
               since: date | None = None) -> list[dict[str, Any]]:
    """Газ: два дня подряд заметно выше модели. expected — ожидание модели по дням."""
    flat = flat_days(points)
    pts = [(d, y) for d, y in sorted(points) if d in expected and d not in flat]
    excess = {d: y - expected[d] for d, y in pts}
    rel = [(d, excess[d] / max(expected[d], 1.0)) for d, _ in pts]
    first = since - timedelta(days=1) if since else None
    zr = z_scores(rel, since=first)
    za = z_scores([(d, excess[d]) for d, _ in pts], since=first)
    values = dict(pts)
    events = []
    for day in sorted(set(zr) & set(za)):
        prev = day - timedelta(days=1)
        if (zr[day] > GAS_Z_REL and za[day] > GAS_Z_ABS and excess[day] >= GAS_MIN_EXCESS
                and prev in zr and zr[prev] > GAS_Z_REL_FIRST and excess.get(prev, 0) >= GAS_MIN_EXCESS):
            events.append({"date": day.isoformat(), "rule": "two_days", "z": zr[day],
                           "value": round(values[day], 2), "expected": round(expected[day], 2)})
    return events


def power_records(points: list[tuple[date, float]], since: date | None = None) -> list[dict[str, Any]]:
    """Свет: сутки в 1,5 раза выше любого из 28 предыдущих дней и на 10 кВт·ч выше их медианы."""
    flat = flat_days(points)
    pts = [(d, y) for d, y in sorted(points) if d not in flat]
    events = []
    for i, (day, y) in enumerate(pts):
        if since is not None and day < since:
            continue
        prev = [v for d, v in pts[max(0, i - 28):i] if (day - d).days <= 28]
        if len(prev) < 14:
            continue
        med = median(prev)
        if y > POWER_RECORD * max(prev) and y - med >= POWER_MIN_EXCESS:
            events.append({"date": day.isoformat(), "rule": "record", "z": None,
                           "value": round(y, 2), "expected": round(med, 2)})
    return events


def zero_runs(points: list[tuple[date, float]], need: int, temps: dict[date, float] | None = None,
              below: float | None = None, eps: float = 1e-3) -> list[str]:
    """Даты, когда набралось `need` нулевых дней подряд (при T < below, если задано)."""
    out, run, prev = [], 0, None
    for day, y in sorted(points):
        cold = below is None or (temps is not None and day in temps and temps[day] < below)
        if prev is not None and (day - prev).days != 1:
            run = 0
        prev = day
        run = run + 1 if (y is not None and abs(y) <= eps and cold) else 0
        if run == need:
            out.append(day.isoformat())
    return out


def missing_days(dates: set[date], end: date, days: int = 14) -> list[str]:
    """Пропуски в показаниях за последние `days` дней (между первым и последним днём с данными)."""
    recent = sorted(d for d in dates if end - timedelta(days=days) <= d <= end)
    if len(recent) < 2:
        return []
    have = set(recent)
    out, day = [], recent[0]
    while day <= recent[-1]:
        if day not in have:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def per_year(events: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in events:
        out[e["date"][:4]] = out.get(e["date"][:4], 0) + 1
    return dict(sorted(out.items()))
