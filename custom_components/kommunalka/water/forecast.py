"""Прогноз воды: core.forecast, расход будущих месяцев — по показаниям счётчика. Чистый stdlib.

С моделью от хаба (core.weather_model.fit_intervals: м³ в сутки между показаниями за 2 года,
погода — только если по данным видна связь) будущий месяц = модель × дни. Без неё — прежний
способ по начисленным м³ (с поправками). Цена одна — текущий тариф кабинета (за м³).
Начисление текущего месяца кабинет ставит в начале месяца целиком, поэтому оно считается фактом
месяца без «досчёта» на оставшиеся дни.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Any

from ..core import forecast as core
from ..core import weather_model as wm
from .parse import monthly_m3

UNIT = "м³"


def build(rows: list[dict[str, Any]], today: date, *, balance: float | None, tariff: float | None,
          paid_daily: list[tuple[date, float]] | None = None,
          weather: dict[str, Any] | None = None) -> dict[str, Any]:
    tiers: list[core.Tier] = [(0.0, None, float(tariff))] if tariff else []
    cons = monthly_m3(rows)
    so_far = cons.get((today.year, today.month))
    last_day = monthrange(today.year, today.month)[1] if so_far is not None else 0
    model_units, model = wm.for_forecast(weather, today, last_day=last_day)
    res = core.build(
        cons,
        today,
        seasons={m: "all" for m in range(1, 13)},
        tiers={"all": tiers},
        balance=balance,
        paid_daily=paid_daily,
        so_far=so_far or 0.0,
        last_day=last_day,
        model_units=model_units,
        model=model,
    )
    res["tariff"] = {**res.pop("tier"), "tiers": core.tiers_text(tiers, UNIT)}
    return res
