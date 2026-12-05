"""Месяцы и периоды «ГГГГ-ММ». Чистый stdlib."""
from __future__ import annotations

from datetime import date

MONTHS_RU = (
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
)


def period_key(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def prev_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def next_month(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)


def days_in_month(year: int, month: int) -> int:
    ny, nm = next_month(year, month)
    return (date(ny, nm, 1) - date(year, month, 1)).days
