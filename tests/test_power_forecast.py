"""Прогноз света. python -I tests/test_power_forecast.py"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core import forecast as core  # noqa: E402
from kommunalka.power import forecast as pf  # noqa: E402

STEPS = [{"tarifPrice": 60000, "startKwh": 0, "endKwh": 200000},
         {"tarifPrice": 80000, "startKwh": 200000, "endKwh": 500000},
         {"tarifPrice": 100000, "startKwh": 500000, "endKwh": None}]
SHAPE = {1: 500, 2: 450, 3: 380, 4: 300, 5: 280, 6: 400, 7: 520, 8: 540, 9: 380, 10: 300, 11: 380, 12: 480}
months = []
for y in range(2021, 2027):
    for m in range(1, 13):
        if (y, m) < (2026, 12):
            months.append({"period": f"{y}-{m:02d}-01", "totalCalcKwh": SHAPE[m] * 1000,
                           "newMonthlyTariffAndSpendedKwhs": STEPS if y >= 2025 else []})
cons = pf.monthly_kwh(months)
check("исключены 05.2023–03.2025", [(2023, 4) in cons, (2023, 5) in cons, (2025, 3) in cons, (2025, 4) in cons],
      [True, False, False, True])
check("Вт·ч → кВт·ч", cons[(2026, 11)], 380.0)
check("ступени — последнего месяца", pf.latest_tiers(months),
      [(0.0, 200.0, 600.0), (200.0, 500.0, 800.0), (500.0, None, 1000.0)])
res = pf.build(months, date(2026, 12, 6), balance=100000.0, so_far=100.0, last_day=5)
check("декабрь = 100 + 480 × 26/31", res["current"]["units"], round(100 + 480 * 26 / 31, 1))
check("цена по ступеням", res["current"]["cost"], core.tier_cost(res["current"]["units"], pf.latest_tiers(months)))
check("ступень сейчас", (res["tariff"]["tier_now"], res["tariff"]["remaining"]), (1, 100.0))
check("текст ступеней", res["tariff"]["tiers"], "0–200 кВт·ч: 600; 200–500 кВт·ч: 800; от 500 кВт·ч: 1000")
check("12 месяцев", len(res["months"]), 12)
check("без счетов — прогноза месяцев нет", pf.build([], date(2026, 12, 6), balance=None)["current"]["units"], None)

# ---- пересчёт со счётчика на счёт: начислено / по счётчику (медиана за полные месяцы) ----
from datetime import timedelta  # noqa: E402

# как в кабинете: месяц по счёту = (дней − 1) × 10 + норма 6 → на 1,3 % меньше счётчика
bills = [{"period": f"2026-{m:02d}-01", "totalCalcKwh": ((31 if m in (5, 7, 8, 10) else 30) - 1) * 10 * 1000 + 6000}
         for m in range(4, 12)]
bills[0]["totalCalcKwh"] = 50 * 10 * 1000                 # апрель — выброс, медиана его гасит
daily = []
d = date(2026, 4, 1)
while d < date(2026, 12, 6):
    daily.append((d, 10.0))
    d += timedelta(days=1)
daily = [(x, v) for x, v in daily if not (x.month == 7 and x.day > 10)]  # июль неполный — не в счёт
r = pf.billing_ratio(bills, daily, date(2026, 12, 6))
check("счёт / счётчик: около 0,987 (меньше на 1,3 %)", abs(r - 0.987) < 0.003, True)
check("счёт / счётчик: без суточных данных — 1", pf.billing_ratio(bills, [], date(2026, 12, 6)), 1.0)

# ---- с моделью по погоде: объём из модели + норма, ступени от начисленного ----
model = {"kind": "flat", "b": 10.0, "h": 0.0, "c": 0.0, "t_heat": None, "t_cool": None, "bill_ratio": 0.98}
wx = pf.build(months, date(2026, 12, 6), balance=0.0, so_far=50.0, last_day=5,
              weather={"model": model, "temps": {}, "forecast": {}, "norm": {(1, x): 0.0 for x in range(1, 32)}})
check("свет+модель: способ", wx["method"], "weather")
check("свет+модель: январь = 31 × 10 × 0,98", wx["months"][1]["units"], 303.8)
check("свет+модель: декабрь = факт 50 + 26 дней × 10 × 0,98", wx["current"]["units"], 50.0 + 254.8)
finish()
