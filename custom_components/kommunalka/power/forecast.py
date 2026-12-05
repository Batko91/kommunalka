"""Прогноз света: та же модель, что у газа (core.forecast), по счетам HET.uz. Чистый stdlib.

Расход месяца — начисленные кВт·ч счёта (по ним считается цена), ступени — последнего счёта,
где они есть (у света один сезон на весь год). Баланс: + = переплата (на сайте отрицательный
баланс бытового абонента показан как «Ваш долг»).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from ..core import forecast as core
from ..core import weather_model as wm
from .history import WH_PER_KWH, month_tiers, parse_date

# 05.2023–03.2025: показаний почти нет, счета выставлялись по норме — в доли сезона не берём
EXCLUDED = ((2023, 5), (2025, 3))
UNIT = "кВт·ч"


def monthly_kwh(months: list[dict[str, Any]]) -> dict[tuple[int, int], float]:
    """{(год, месяц): начислено кВт·ч} без месяцев «по норме»."""
    out: dict[tuple[int, int], float] = {}
    for m in months:
        if m.get("totalCalcKwh") is None or not m.get("period"):
            continue
        d = parse_date(m["period"])
        ym = (d.year, d.month)
        if EXCLUDED[0] <= ym <= EXCLUDED[1]:
            continue
        out[ym] = m["totalCalcKwh"] / WH_PER_KWH
    return out


def latest_tiers(months: list[dict[str, Any]]) -> list[core.Tier]:
    """Ступени последнего счёта, где они есть: [(начало, конец|None, цена)]."""
    for m in sorted(months, key=lambda x: x.get("period") or "", reverse=True):
        tiers = month_tiers(m)
        if tiers:
            return [(t.start, t.end, t.price) for t in tiers]
    return []


def billing_ratio(months: list[dict[str, Any]], daily: list[tuple[date, float]], today: date,
                  *, count: int = 6) -> float:
    """Пересчёт со счётчика на счёт: медиана «начислено / по счётчику» за последние `count`
    закрытых месяцев с полными суточными данными (0,8–1,2; нет данных — 1).

    Счёт = показание последнего числа − показание 1-го + норма (20 кВт·ч до 03.2026, потом 6),
    а сумма суток по счётчику берёт месяц целиком: по счёту выходит на 1,5–4 % меньше, и разница
    растёт с расходом — поэтому множитель, а не добавка."""
    billed = monthly_kwh(months)
    meter: dict[tuple[int, int], float] = {}
    days: dict[tuple[int, int], int] = {}
    for d, kwh in daily:
        meter[(d.year, d.month)] = meter.get((d.year, d.month), 0.0) + kwh
        days[(d.year, d.month)] = days.get((d.year, d.month), 0) + 1
    ratios = [billed[k] / meter[k] for k in sorted(billed, reverse=True)
              if k < (today.year, today.month) and k in meter and days[k] >= 27 and meter[k] > 0][:count]
    if not ratios:
        return 1.0
    ratios.sort()
    mid = len(ratios) // 2
    value = ratios[mid] if len(ratios) % 2 else (ratios[mid - 1] + ratios[mid]) / 2
    return round(min(1.2, max(0.8, value)), 4)


def build(
    months: list[dict[str, Any]],
    today: date,
    *,
    balance: float | None,
    paid_daily: list[tuple[date, float]] | None = None,
    so_far: float = 0.0,
    last_day: int = 0,
    weather: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """weather — модель по счётчику от хаба (пересчёт на счёт — model["bill_ratio"]): объём
    месяцев по ней, деньги — по ступеням от начисленных кВт·ч месяца."""
    tiers = latest_tiers(months)
    model_units, model = wm.for_forecast(weather, today, last_day=last_day)
    res = core.build(
        monthly_kwh(months),
        today,
        seasons={m: "all" for m in range(1, 13)},
        tiers={"all": tiers},
        balance=balance,
        paid_daily=paid_daily,
        so_far=so_far,
        last_day=last_day,
        model_units=model_units,
        model=model,
    )
    res["tariff"] = {**res.pop("tier"), "tiers": core.tiers_text(tiers, UNIT)}
    return res
