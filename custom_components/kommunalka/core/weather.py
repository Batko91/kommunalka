"""Погода для моделей: разбор ответа Open-Meteo, градусо-дни, «нормальная» температура. Чистый stdlib.

Open-Meteo отдаёт `daily.time` (ГГГГ-ММ-ДД) и `daily.temperature_2m_mean` (°C, бывает null).
Координаты — зона «Дом», округлённые до 0,1° (≈ 11 км): точнее для суточной средней не нужно.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HISTORY_START = date(2021, 3, 1)
HDD_BASE = 18.0  # для статистики «Энергии» (модель подбирает свою T_base)
CDD_BASE = 22.0
ARCHIVE_LAG_DAYS = 6  # архив ERA5 отстаёт на ~5 дней; свежее — из прогноза past_days


def round_coord(value: float) -> float:
    return round(float(value), 1)


def archive_params(lat: float, lon: float, start: date, end: date, tz: str) -> dict[str, str]:
    return {
        "latitude": f"{round_coord(lat):.1f}",
        "longitude": f"{round_coord(lon):.1f}",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": "temperature_2m_mean",
        "timezone": tz,
    }


def forecast_params(lat: float, lon: float, tz: str) -> dict[str, str]:
    return {
        "latitude": f"{round_coord(lat):.1f}",
        "longitude": f"{round_coord(lon):.1f}",
        "daily": "temperature_2m_mean",
        "past_days": "7",
        "forecast_days": "16",
        "timezone": tz,
    }


def parse_daily(payload: Any) -> dict[date, float]:
    """{дата: средняя °C}; дни без значения пропускаются."""
    daily = (payload or {}).get("daily") if isinstance(payload, dict) else None
    if not isinstance(daily, dict):
        return {}
    out: dict[date, float] = {}
    for day, t in zip(daily.get("time") or [], daily.get("temperature_2m_mean") or []):
        if t is None:
            continue
        try:
            out[date.fromisoformat(str(day))] = float(t)
        except (TypeError, ValueError):
            continue
    return out


def hdd(t: float, base: float = HDD_BASE) -> float:
    return max(0.0, base - t)


def cdd(t: float, base: float = CDD_BASE) -> float:
    return max(0.0, t - base)


def missing_ranges(have: set[date], start: date, end: date) -> list[tuple[date, date]]:
    """Непрерывные промежутки дат из [start, end], которых нет в have."""
    out: list[tuple[date, date]] = []
    day, gap = start, None
    while day <= end:
        if day not in have:
            gap = gap or day
        elif gap is not None:
            out.append((gap, day - timedelta(days=1)))
            gap = None
        day += timedelta(days=1)
    if gap is not None:
        out.append((gap, end))
    return out


def normals(temps: dict[date, float]) -> dict[tuple[int, int], float]:
    """Средняя многолетняя температура по дню года (месяц, день), сглаженная ±3 дня."""
    by_day: dict[tuple[int, int], list[float]] = {}
    for day, t in temps.items():
        by_day.setdefault((day.month, day.day), []).append(t)
    raw = {k: sum(v) / len(v) for k, v in by_day.items()}
    out: dict[tuple[int, int], float] = {}
    for k in raw:
        center = date(2024, *k)  # високосный год — есть 29 февраля
        window = [
            raw.get(((center + timedelta(days=i)).month, (center + timedelta(days=i)).day))
            for i in range(-3, 4)
        ]
        vals = [v for v in window if v is not None]
        out[k] = sum(vals) / len(vals)
    return out


def expected_temp(day: date, temps: dict[date, float], forecast: dict[date, float],
                  norm: dict[tuple[int, int], float]) -> float | None:
    """Факт, иначе прогноз, иначе норма дня года."""
    if day in temps:
        return temps[day]
    if day in forecast:
        return forecast[day]
    return norm.get((day.month, day.day)) or norm.get((day.month, min(day.day, 28)))
