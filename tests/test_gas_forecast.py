"""Офлайн-тесты тарифов, показаний и прогноза (без Home Assistant). Данные синтетические.

Запуск: python -I tests/test_gas_forecast.py
"""
import sys
from datetime import date, datetime, timedelta, timezone  # noqa: F401
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check  # noqa: E402
from kommunalka.gas import forecast as fc  # noqa: E402
W = [(0, 500, 1100), (500, 2500, 2000)]     # зима (ноябрь 2026, скриншот)
S = [(0, 100, 1100), (100, 2500, 2000)]     # лето (октябрь 2026, скриншот)

# --- ступени ---
check("ноябрь: 563 м³ по зимним ступеням", fc.tier_cost(563, W), 676000.0)
check("октябрь: 442 м³ по летним ступеням", fc.tier_cost(442, S), 794000.0)
check("0 м³", fc.tier_cost(0, W), 0.0)
check("сверх последней границы — по последней цене", fc.tier_cost(3000, W), 550000.0 + 2500 * 2000)
check("ступень при 0 м³", fc.tier_status(0, W), {"price": 1100, "tier": 1, "tier_end": 500, "remaining": 500})
check("ступень при 600 м³", fc.tier_status(600, W), {"price": 2000, "tier": 2, "tier_end": None, "remaining": None})
check("текст ступеней", fc.tiers_text(W), "0–500 м³: 1100; 500–2500 м³: 2000")

# --- синтетическая история: 2023-01 … 2026-11; форма сезона одна, уровень задан по «сезонному году»
#     (декабрь относится к следующему году, как окна прогноза дек…ноя). Последний сезонный год −25 %.
BASE = {1: 600, 2: 550, 3: 400, 4: 150, 5: 80, 6: 60, 7: 50, 8: 50, 9: 70, 10: 200, 11: 450, 12: 580}
K = {2023: 1.0, 2024: 1.0, 2025: 1.0, 2026: 0.75, 2027: 0.75}
months = {}
for y in range(2023, 2027):
    for m in range(1, 13):
        if (y, m) > (2026, 11):
            break
        sy = y + 1 if m == 12 else y
        winter = m in (11, 12, 1, 2, 3)
        groups = [{"tariff_amount": 1100, "is_winter": int(winter), "consume_start": 0, "consume_end": 500 if winter else 100},
                  {"tariff_amount": 2000, "is_winter": int(winter), "consume_start": 500 if winter else 100, "consume_end": 2500}]
        if y == 2023:  # старые цены — для истории тарифов
            groups = [{"tariff_amount": 1000, "is_winter": int(winter), "consume_start": 0, "consume_end": 2500}]
        months[f"{y}-{m:02d}"] = {
            "row": {"ac_month": m, "ac_year": y, "gas_consume_meter": round(BASE[m] * K[sy], 3)},
            "groups": groups,
        }

seasons = fc.season_map(months)
check("сезоны по истории", [m for m in range(1, 13) if seasons[m]], [1, 2, 3, 11, 12])
tn = fc.tariff_now(months)
check("тариф сейчас: зима/лето", (tn["winter"], tn["summer"]), ([(0, 500, 1100), (500, 2500, 2000)], [(0, 100, 1100), (100, 2500, 2000)]))
hist = fc.tariff_history(months)
check("история тарифов: периоды", [(h["season"], h["from"], h["to"]) for h in hist],
      [("winter", "2023-01", "2023-12"), ("summer", "2023-04", "2023-10"),
       ("winter", "2024-01", "2026-11"), ("summer", "2024-04", "2026-10")])

cons = fc.monthly_consumption(months)
wins = fc.windows(cons, (2026, 12))
check("окна: концы", [w["end"] for w in wins], [(2026, 11), (2025, 11), (2024, 11)])
check("окна: полные", [w["full"] for w in wins], [True, True, True])
check("тренд = уровень/прошлый год", fc.trend_factor(cons, (2026, 12)), 0.75)
check("декабрь: уровень × доля = BASE × 0.75", fc.month_estimate(cons, 12, wins)["units"], round(580 * 0.75, 1))
check("апрель: то же", fc.month_estimate(cons, 4, wins)["units"], round(150 * 0.75, 1))
check("основа декабря: годы окон", fc.month_estimate(cons, 12, wins)["basis"], {"2025": 435.0, "2024": 580.0, "2023": 580.0})
short = {(2026, 10): 200.0, (2025, 10): 300.0}
check("мало истории — среднее того же месяца (3/2)", fc.month_estimate(short, 10, fc.windows(short, (2026, 12)))["units"],
      round((200 * 3 + 300 * 2) / 5, 1))
check("мало истории — тренд 1.0", fc.trend_factor(short, (2026, 12)), 1.0)

# --- полный прогноз ---
paid = [(date(2026, 1, 15), 600000.0), (date(2026, 6, 1), 400000.0), (date(2025, 6, 1), 999.0)]
res = fc.build(months, date(2026, 12, 5), balance=242499.68, paid_daily=paid)
check("прогноз: текущий месяц", (res["current"]["period"], res["current"]["season"]), ("2026-12", "winter"))
dec = res["current"]["units"]
check("декабрь без показаний = оценка целиком", dec, 435.0)
check("начисление декабря по зимним ступеням", res["current"]["cost"], fc.tier_cost(dec, W))
check("12 месяцев", len(res["months"]), 12)
check("уровень 12 мес", res["level_12m"], round(sum(BASE.values()) * 0.75, 1))
check("итог 12 мес = сумма месяцев", res["total_12m_cost"], round(sum(m["cost"] for m in res["months"]), 2))
check("итог 12 мес, м³ = уровень", res["total_12m_units"], round(sum(BASE.values()) * 0.75, 1))
check("оплачено за 12 мес (с 01.12.2025)", res["paid_12m"], 1000000.0)
day = int(31 * 242499.68 / res["current"]["cost"])
check("баланса хватит до (день по доле начисления)", (res["enough_until"], res["enough_months"]), (f"2026-12-{day:02d}", 0))
mid = fc.build(months, date(2026, 12, 5), balance=res["current"]["cost"] + 10.0)
check("хватит на декабрь — кончится в январе", (mid["enough_until"][:7], mid["enough_months"]), ("2027-01", 1))
need = (res["total_12m_cost"] - 242499.68) / 12
check("рекомендуемый платёж — вверх до 1000", res["recommended_payment"], float(-(-int(need) // 1000) * 1000))
check("тариф сейчас: зима, ступень 1", (res["tariff"]["season_now"], res["tariff"]["price_now"], res["tariff"]["remaining"]),
      ("winter", 1100, 500))
big = fc.build(months, date(2026, 12, 5), balance=1e9)
check("большой баланс — хватит дольше 24 мес", big["enough_until"], None)
check("рекомендуемый при большом балансе", big["recommended_payment"], 0.0)

# --- показания ---
months["2026-11"]["readings"] = fc.slim_readings({"rows": [
    {"reading_date": "2026-11-28 10:00:00", "reading_value": 15563, "gas_consume": 563, "meter_serial": "SECRET"},
    {"reading_date": "2026-11-01", "reading_value": 15000},
]})
months["2026-10"]["readings"] = fc.slim_readings([{"reading_date": "2026-11-01", "reading_value": 15000},
                                                  {"created_date": "2026-10-01", "corrected_reading": 14558}])
check("показания: лишние поля не храним", "meter_serial" in months["2026-11"]["readings"][0], False)
pts = fc.reading_points(months)
check("показания: без дублей, по дате", [(p["date"], p["value"]) for p in pts],
      [("2026-10-01", 14558.0), ("2026-11-01", 15000.0), ("2026-11-28", 15563.0)])
check("расход в сутки: по суточным за последние дни", fc.daily_rate(pts), {"m3_per_day": round(563 / 1, 2), "from": "2026-11-28", "to": "2026-11-28", "days": 1})
nocons = [{"date": "2026-11-01", "value": 15000.0, "consume": None}, {"date": "2026-11-28", "value": 15563.0, "consume": None}]
check("без суточного — по разнице показаний", fc.daily_rate(nocons), {"m3_per_day": round(563 / 27, 2), "from": "2026-11-01", "to": "2026-11-28", "days": 27})
check("одно показание без расхода — нет суточного", fc.daily_rate(nocons[:1]), None)
dup = {"a": {"readings": [{"reading_date": "2026-11-28", "corrected_reading": 15560, "gas_consume": 20, "created_date": 1},
                          {"reading_date": "2026-11-28", "corrected_reading": 15563, "gas_consume": 23, "created_date": 2}]}}
check("одна дата — одна запись (самая поздняя)", [(p["value"], p["consume"]) for p in fc.reading_points(dup)], [(15563.0, 23.0)])

# --- текущий месяц: факт по суточным показаниям + оценка на остаток ---
for d in range(1, 11):
    months.setdefault("2026-12", {"row": {"ac_month": 12, "ac_year": 2026, "gas_consume_meter": 0}})
    months["2026-12"].setdefault("readings", []).append(
        {"reading_date": f"2026-12-{d:02d}", "corrected_reading": 20000 + d * 15, "gas_consume": 15})
check("израсходовано в декабре по показаниям", fc.month_so_far(fc.reading_points(months), 2026, 12), (150.0, 10))
cur = fc.build(months, date(2026, 12, 11), balance=0.0)["current"]
check("декабрь = 150 факт + 435 × 21/31", cur["units"], round(150 + 435.0 * 21 / 31, 1))
check("ступень по факту месяца", fc.build(months, date(2026, 12, 11), balance=0.0)["tariff"]["remaining"], 350.0)

_load.finish()
