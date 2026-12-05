"""Когда делать ИИ-разбор: частота из настроек + ключ периода последнего разбора. Чистый stdlib.

Хаб спрашивает раз в час (в :30). Пропущенный срок (HA был выключен) догоняется в тот же период,
но не раньше 08:30 — после утренних показаний и погоды."""
from __future__ import annotations

from datetime import date, datetime, time

FREQUENCIES = ("day", "week", "month", "manual")
DEFAULT_FREQUENCY = "week"
RUN_AT = time(8, 30)
MONTH_DAY = 3  # строка прошлого месяца к этому числу устоялась


def period_key(frequency: str, day: date) -> str | None:
    if frequency == "day":
        return day.isoformat()
    if frequency == "week":
        year, week, _ = day.isocalendar()
        return f"{year}-W{week:02d}"
    if frequency == "month":
        return day.strftime("%Y-%m")
    return None


def due(frequency: str, now: datetime, last_period: str | None) -> str | None:
    """Ключ периода, если пора разбирать; None — не пора или «только по кнопке»."""
    key = period_key(frequency, now.date())
    if key is None or key == last_period:
        return None
    if now.time() < RUN_AT:
        return None
    if frequency == "month" and now.day < MONTH_DAY:
        return None
    return key
