"""Общая модель прогноза на синтетике. python -I tests/test_core_forecast.py"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core import forecast as fc  # noqa: E402

W = [(0, 500, 1100), (500, 2500, 2000)]
S = [(0, 100, 1100), (100, 2500, 2000)]
check("стоимость по ступеням", fc.tier_cost(563, W), 676000.0)
check("сверх последней границы", fc.tier_cost(3000, W), 550000.0 + 2500 * 2000)
check("ступень при 600", fc.tier_status(600, W), {"price": 2000, "tier": 2, "tier_end": None, "remaining": None})
check("текст, кВт·ч", fc.tiers_text([(0, 200, 600), (200, None, 800)], "кВт·ч"), "0–200 кВт·ч: 600; от 200 кВт·ч: 800")

BASE = {1: 600, 2: 550, 3: 400, 4: 150, 5: 80, 6: 60, 7: 50, 8: 50, 9: 70, 10: 200, 11: 450, 12: 580}
K = {2023: 1.0, 2024: 1.0, 2025: 1.0, 2026: 0.75, 2027: 0.75}
cons = {}
for y in range(2023, 2027):
    for m in range(1, 13):
        if (y, m) <= (2026, 11):
            cons[(y, m)] = round(BASE[m] * K[y + 1 if m == 12 else y], 3)
wins = fc.windows(cons, (2026, 12))
check("окна: концы", [w["end"] for w in wins], [(2026, 11), (2025, 11), (2024, 11)])
check("тренд", fc.trend_factor(cons, (2026, 12)), 0.75)
check("декабрь = BASE × 0.75", fc.month_estimate(cons, 12, wins)["units"], 435.0)
seasons = {m: "winter" if m in (11, 12, 1, 2, 3) else "summer" for m in range(1, 13)}
tiers = {"winter": W, "summer": S}
res = fc.build(cons, date(2026, 12, 5), seasons=seasons, tiers=tiers, balance=242499.68,
               paid_daily=[(date(2026, 1, 15), 600000.0), (date(2025, 6, 1), 999.0)])
check("текущий месяц", (res["current"]["period"], res["current"]["units"], res["current"]["season"]), ("2026-12", 435.0, "winter"))
check("итог 12 мес = уровень", res["total_12m_units"], round(sum(BASE.values()) * 0.75, 1))
check("оплачено за 12 мес", res["paid_12m"], 600000.0)
day = int(31 * 242499.68 / res["current"]["cost"])
check("хватит до", (res["enough_until"], res["enough_months"]), (f"2026-12-{day:02d}", 0))
check("ступень сейчас", (res["tier"]["season_now"], res["tier"]["remaining"]), ("winter", 500))
cur = fc.build(cons, date(2026, 12, 11), seasons=seasons, tiers=tiers, balance=0.0, so_far=150.0, last_day=10)
check("факт + остаток", cur["current"]["units"], round(150 + 435.0 * 21 / 31, 1))
check("ступень по факту", cur["tier"]["remaining"], 350.0)
one = fc.build(cons, date(2026, 12, 5), seasons={m: "all" for m in range(1, 13)}, tiers={"all": W}, balance=1e9)
check("один сезон, большой баланс", (one["current"]["season"], one["enough_until"], one["recommended_payment"]), ("all", None, 0.0))

# ---- с моделью по погоде: объём месяца — из модели, деньги — по ступеням этого объёма ----
mu = {(2026, 12): {"units": 700.0, "temp": 3.1, "rest": 420.0}, (2027, 1): {"units": 563.0, "temp": 1.0}}
wx = fc.build(cons, date(2026, 12, 11), seasons=seasons, tiers=tiers, balance=0.0, so_far=150.0, last_day=10,
              model_units=mu, model={"kind": "heat"})
check("модель: способ", (wx["method"], wx["model"]), ("weather", {"kind": "heat"}))
check("модель: текущий месяц = факт + модель на остаток", wx["current"]["units"], 570.0)
check("модель: температура месяца", wx["current"]["temp"], 3.1)
jan = wx["months"][1]
check("модель: январь из модели", (jan["units"], jan["basis"]), (563.0, {"model": "weather"}))
check("модель: январь по зимним ступеням (563 м³ → 2-я ступень)", jan["cost"], 676000.0)
check("модель: февраль без модели — прежний способ", wx["months"][2]["basis"] != {"model": "weather"}, True)
check("без модели: способ", res["method"], "history")
finish()
