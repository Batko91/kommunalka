"""Этап 3: погода, модель по градусо-дням, аномалии, фон дома, сверка. python -I tests/test_models.py"""
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core import anomaly, baseload, degree_days as dd, reconcile, weather  # noqa: E402

# ---- погода ----
payload = {"daily": {"time": ["2026-12-01", "2026-12-02", "2026-12-03"], "temperature_2m_mean": [1.5, None, -2.0]}}
check("разбор Open-Meteo без null", weather.parse_daily(payload), {date(2026, 12, 1): 1.5, date(2026, 12, 3): -2.0})
check("координаты до 0,1°", weather.round_coord(41.31167), 41.3)
check("HDD", (weather.hdd(-2.0), weather.hdd(20.0)), (20.0, 0.0))
have = {date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 5)}
check("пропуски дат", weather.missing_ranges(have, date(2026, 1, 1), date(2026, 1, 6)),
      [(date(2026, 1, 3), date(2026, 1, 4)), (date(2026, 1, 6), date(2026, 1, 6))])

# синтетическая погода 3 года: синусоида около 14 °C ± 13 + шум
rnd = random.Random(7)
start = date(2023, 7, 1)
temps, gas = {}, []
for i in range(3 * 365):
    d = start + timedelta(days=i)
    t = 14 + 13 * math.sin(2 * 3.14159 * (d.timetuple().tm_yday - 105) / 365) + rnd.gauss(0, 2)
    temps[d] = round(t, 1)
    gas.append((d, round(1.2 + 0.35 * max(0.0, 16.0 - t) + rnd.gauss(0, 0.3), 3)))

m = dd.fit(gas, temps)
check("модель найдена", m is not None, True)
check("T_base ≈ 16", abs(m["t_base"] - 16.0) <= 1.0, True)
check("b ≈ 1,2", abs(m["b"] - 1.2) < 0.25, True)
check("h ≈ 0,35", abs(m["h"] - 0.35) < 0.03, True)
check("CV(RMSE) < 25 %", m["cv_rmse"] < 25, True)
check("мало данных → None", dd.fit(gas[:10], temps), None)
check("сезон июль–июнь", (dd.season_of(date(2025, 12, 1)), dd.season_of(date(2026, 3, 1)), dd.season_of(date(2026, 7, 1))),
      ("2025/26", "2025/26", "2026/27"))
seasons = dd.fit_seasons(gas, temps)
check("три сезона", sorted(seasons), ["2023/24", "2024/25", "2025/26"])

norm = weather.normals(temps)
check("нормы на все дни года", len(norm) >= 365, True)
nac = dd.nac(m, norm)
real = sum(y for d, y in gas if d >= date(2025, 7, 1))
check("NAC близко к факту года", abs(nac - real) / real < 0.1, True)
chg = dd.change_without_weather(gas, temps, norm, date(2026, 6, 29))
check("без изменений поведения ≈ 0 %", chg is not None and abs(chg["percent"]) < 6, True)
# поведение +20 % в последний год
gas2 = [(d, y * (1.2 if d >= date(2025, 6, 30) else 1.0)) for d, y in gas]
chg2 = dd.change_without_weather(gas2, temps, norm, date(2026, 6, 29))
check("рост поведения ≈ +20 %", chg2 is not None and 14 < chg2["percent"] < 26, True)

split = dd.split_heating(gas, m, date(2026, 1, 1), date(2026, 1, 31))
check("январь: отопление > 70 %", split["heating_share"] > 70, True)
split7 = dd.split_heating(gas, m, date(2025, 7, 1), date(2025, 7, 31))
check("июль: отопления почти нет", split7["heating_share"] < 15, True)

today = date(2026, 1, 15)
part = [(d, y) for d, y in gas if d <= date(2026, 1, 14)]
mw = dd.month_by_weather(m, part, {d: t for d, t in temps.items() if d <= date(2026, 1, 14)}, {}, norm, today)
fact_jan = sum(y for d, y in gas if date(2026, 1, 1) <= d <= date(2026, 1, 31))
check("прогноз января по погоде ±15 %", abs(mw["units"] - fact_jan) / fact_jan < 0.15, True)
check("дни по модели = 17", mw["model_days"], 17)

# CDD для света летом
power = [(d, round(6 + 1.1 * max(0.0, temps[d] - 24) + rnd.gauss(0, 0.5), 2)) for d in temps if d.month in (5, 6, 7, 8, 9)]
mc = dd.fit(power, temps, kind="cdd")
check("летняя модель: T_base ≈ 24", mc is not None and abs(mc["t_base"] - 24) <= 1.5, True)

# ---- аномалии ----
expected = {d: y - r for d, y, r in dd.residuals(m, gas, temps)}
spiked = [(d, y + (6.0 if d in (date(2026, 2, 10), date(2026, 2, 11)) else 0.0)) for d, y in gas]
events = anomaly.gas_events(spiked, expected)
check("газ: два дня выше модели найдены", [e["date"] for e in events], ["2026-02-11"])
one = [(d, y + (6.0 if d == date(2026, 2, 10) else 0.0)) for d, y in gas]
check("газ: один день — не тревога", anomaly.gas_events(one, expected), [])
check("газ: на чистых данных тихо", anomaly.gas_events(gas, expected), [])
check("газ: since отсекает старое", anomaly.gas_events(spiked, expected, since=date(2026, 3, 1)), [])
flat = [(date(2026, 1, 1) + timedelta(days=i), 4.2 if 5 <= i <= 8 else float(i)) for i in range(12)]
check("размазанные дни найдены", sorted(anomaly.flat_days(flat)), [date(2026, 1, 1) + timedelta(days=i) for i in range(5, 9)])
pw = [(date(2026, 1, 1) + timedelta(days=i), 12.0 + (i % 5)) for i in range(60)]
rec = pw[:50] + [(pw[50][0], 40.0)] + pw[51:]
check("свет: рекорд найден", [e["date"] for e in anomaly.power_records(rec)], [pw[50][0].isoformat()])
check("свет: обычные дни — тихо", anomaly.power_records(pw), [])

zeros = [(date(2026, 1, 1) + timedelta(days=i), 0.0 if 3 <= i <= 4 else 5.0) for i in range(8)]
cold = {d: -3.0 for d, _ in zeros}
check("газ 0 два дня в мороз", anomaly.zero_runs(zeros, 2, cold, 5.0), ["2026-01-05"])
check("в тепло не срабатывает", anomaly.zero_runs(zeros, 2, {d: 12.0 for d, _ in zeros}, 5.0), [])
dates = {date(2026, 12, 1) + timedelta(days=i) for i in range(10) if i != 6}
check("пропуск дня света", anomaly.missing_days(dates, date(2026, 12, 10)), ["2026-12-07"])

# ---- фон дома ----
pts = [(date(2026, 1, 1) + timedelta(days=i), 8.0 + (i % 7) * 0.5) for i in range(120)]
check("фон 90 дней, Вт", baseload.baseload(pts, date(2026, 4, 30)), 333.0)
up = pts[:-14] + [(d, y + 3.0) for d, y in pts[-14:]]
g = baseload.growth(up, pts[-1][0])
check("без прошлого года рост не объявляем", (g["rising"], g["year_ago_w"]), (False, None))
year = [(date(2025, 1, 1) + timedelta(days=i), 8.0 + (i % 7) * 0.5) for i in range(365)]
g = baseload.growth(year + up, pts[-1][0])
check("рост фона и к прошлому году замечен", g is not None and g["rising"], True)
check("без роста — спокойно", baseload.growth(year + pts, pts[-1][0])["rising"], False)

# ---- сверка ----
osv_month = {"period": "2026-11", "scales": [
    {"rows": [{"m3": 100.0, "price": 1500.0, "sum": 150000.0}]},
    {"rows": [{"m3": 20.0, "price": 3000.0, "sum": 60000.0}]}]}
check("газ сходится", reconcile.gas_month(osv_month)["ok"], True)
osv_bad = {"period": "2026-10", "scales": [{"rows": [{"m3": 100.0, "price": 1500.0, "sum": 155000.0}]}]}
r = reconcile.gas_month(osv_bad)
check("газ +3,33 %", (r["ok"], r["percent"]), (False, 3.33))
het = {"period": "2026-01-01", "totalCalcKwh": 884616, "totalSum": 74461600, "newMonthlyTariffAndSpendedKwhs": [
    {"tarifPrice": 60000, "startKwh": 0, "endKwh": 200000},
    {"tarifPrice": 80000, "startKwh": 200000, "endKwh": 500000},
    {"tarifPrice": 100000, "startKwh": 500000, "endKwh": 1000000}]}
check("свет: счёт января сходится до тийина", reconcile.power_month(het)["diff"], 0.0)
check("свет: +2 % — не сходится", reconcile.power_month({**het, "totalSum": 74461600 * 1.02})["ok"], False)
check("итог сверки", reconcile.summary([r, reconcile.gas_month(osv_month)])["mismatched"], 1)

finish()
