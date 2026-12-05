"""Модель расхода по погоде: E = b + h·HDD(T_base) (газ) или b + h·CDD(T_base) (свет летом). Чистый stdlib.

b — расход в сутки без отопления (вода, плита; у света — фон), h — сколько добавляет один
градусо-день, T_base — температура, ниже которой дом начинает греться (подбирается перебором
8–22 °C с шагом 0,5 по минимуму ошибки, МНК, b ≥ 0, h > 0).
Ошибка — CV(RMSE) = RMSE / средний расход (ASHRAE Guideline 14: ≤ 25 % по суткам — хорошо).
NAC — нормализованный годовой расход: 365·b + h·HDD «нормального» года (средние температуры дня года).
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from .periods import days_in_month
from .weather import expected_temp

HDD_BASES = [8.0 + 0.5 * i for i in range(29)]   # 8 … 22 °C
CDD_BASES = [16.0 + 0.5 * i for i in range(25)]  # 16 … 28 °C
MIN_POINTS = 60


def degree(t: float, base: float, kind: str) -> float:
    return max(0.0, base - t) if kind == "hdd" else max(0.0, t - base)


def _ols(xs: list[float], ys: list[float]) -> tuple[float, float, float] | None:
    """(b, h, SSE) с ограничениями b ≥ 0, h > 0; None — если связи нет."""
    n = len(xs)
    sx, sy = sum(xs), sum(ys)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, ys))
    den = n * sxx - sx * sx
    if n < 3 or den <= 1e-9:
        return None
    h = (n * sxy - sx * sy) / den
    b = (sy - h * sx) / n
    if b < 0:  # отрицательной базы не бывает — прямая через ноль
        b, h = 0.0, (sxy / sxx if sxx > 0 else 0.0)
    if h <= 0:
        return None
    sse = sum((y - b - h * x) ** 2 for x, y in zip(xs, ys))
    return b, h, sse


def fit(
    points: list[tuple[date, float]],
    temps: dict[date, float],
    kind: str = "hdd",
    bases: list[float] | None = None,
) -> dict[str, Any] | None:
    """Подбор T_base и МНК. points — суточный расход; дни без температуры пропускаются."""
    pairs = [(temps[d], y) for d, y in points if d in temps and y is not None]
    if len(pairs) < MIN_POINTS:
        return None
    ys = [y for _t, y in pairs]
    mean_y = sum(ys) / len(ys)
    if mean_y <= 0:
        return None
    best: tuple[float, float, float, float] | None = None
    for base in bases or (HDD_BASES if kind == "hdd" else CDD_BASES):
        xs = [degree(t, base, kind) for t, _y in pairs]
        res = _ols(xs, ys)
        if res is not None and (best is None or res[2] < best[3]):
            best = (base, res[0], res[1], res[2])
    if best is None:
        return None
    base, b, h, sse = best
    n = len(pairs)
    sst = sum((y - mean_y) ** 2 for y in ys)
    days = [d for d, _ in points if d in temps]
    return {
        "kind": kind,
        "t_base": base,
        "b": round(b, 4),
        "h": round(h, 4),
        "cv_rmse": round(100 * math.sqrt(sse / max(n - 2, 1)) / mean_y, 1),
        "r2": round(1 - sse / sst, 3) if sst > 0 else None,
        "n": n,
        "from": min(days).isoformat(),
        "to": max(days).isoformat(),
    }


def predict(model: dict[str, Any], t: float) -> float:
    return model["b"] + model["h"] * degree(t, model["t_base"], model["kind"])


def season_of(day: date) -> str:
    """Отопительный сезон июль–июнь: 2025/26."""
    y = day.year if day.month >= 7 else day.year - 1
    return f"{y}/{(y + 1) % 100:02d}"


def fit_seasons(points: list[tuple[date, float]], temps: dict[date, float]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[tuple[date, float]]] = {}
    for d, y in points:
        groups.setdefault(season_of(d), []).append((d, y))
    out = {}
    for label, pts in sorted(groups.items()):
        res = fit(pts, temps)
        if res is not None and res["n"] >= 120:
            out[label] = res
    return out


def window(points: list[tuple[date, float]], end: date, days: int = 365) -> list[tuple[date, float]]:
    start = end - timedelta(days=days - 1)
    return [(d, y) for d, y in points if start <= d <= end]


def normal_degree_days(model: dict[str, Any], norm: dict[tuple[int, int], float]) -> float:
    """Градусо-дни «нормального» года для T_base модели (год июль–июнь, 365 дней)."""
    total, day = 0.0, date(2023, 7, 1)
    for _ in range(365):
        t = norm.get((day.month, day.day))
        if t is not None:
            total += degree(t, model["t_base"], model["kind"])
        day += timedelta(days=1)
    return total


def nac(model: dict[str, Any], norm: dict[tuple[int, int], float]) -> float:
    """Нормализованный по погоде годовой расход."""
    return round(365 * model["b"] + model["h"] * normal_degree_days(model, norm), 1)


def change_without_weather(
    points: list[tuple[date, float]], temps: dict[date, float], norm: dict[tuple[int, int], float], end: date
) -> dict[str, Any] | None:
    """Последние 365 дней против предыдущих 365 при одинаковой («нормальной») погоде, %."""
    now_fit = fit(window(points, end), temps)
    prev_fit = fit(window(points, end - timedelta(days=365)), temps)
    if not now_fit or not prev_fit:
        return None
    a, b = nac(now_fit, norm), nac(prev_fit, norm)
    if b <= 0:
        return None
    return {"nac_now": a, "nac_prev": b, "percent": round(100 * (a - b) / b, 1)}


def split_heating(
    points: list[tuple[date, float]], model: dict[str, Any], start: date, end: date
) -> dict[str, float]:
    """Факт за [start, end]: на воду и плиту = b × дни (не больше факта), остальное — отопление."""
    pts = [y for d, y in points if start <= d <= end]
    total = sum(pts)
    base = min(total, model["b"] * len(pts))
    return {
        "total": round(total, 1),
        "base": round(base, 1),
        "heating": round(total - base, 1),
        "heating_share": round(100 * (total - base) / total, 1) if total > 0 else None,
        "days": len(pts),
    }


def month_by_weather(
    model: dict[str, Any],
    points: list[tuple[date, float]],
    temps: dict[date, float],
    forecast: dict[date, float],
    norm: dict[tuple[int, int], float],
    today: date,
) -> dict[str, Any]:
    """Расход текущего месяца по погоде: факт по последний день с данными + модель на остальные дни
    (прогноз Open-Meteo на 16 дней, дальше — норма дня года)."""
    first = today.replace(day=1)
    last = today.replace(day=days_in_month(today.year, today.month))
    fact_days = {d: y for d, y in points if first <= d <= last}
    fact = sum(fact_days.values())
    rest, rest_days, day = 0.0, 0, first
    while day <= last:
        if day not in fact_days:
            t = expected_temp(day, temps, forecast, norm)
            if t is not None:
                rest += predict(model, t)
                rest_days += 1
        day += timedelta(days=1)
    return {"units": round(fact + rest, 1), "fact": round(fact, 1), "model_days": rest_days}


def residuals(
    model: dict[str, Any], points: list[tuple[date, float]], temps: dict[date, float]
) -> list[tuple[date, float, float]]:
    """(дата, факт, факт − модель) для дней с температурой."""
    return [(d, y, y - predict(model, temps[d])) for d, y in points if d in temps]
