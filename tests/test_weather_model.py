"""Модель «расход от наружной температуры» (core/weather_model.py) на синтетических данных."""
import math
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import _load  # noqa: E402
from _load import check, finish  # noqa: E402

from kommunalka.core import weather_model as wm  # noqa: E402

START = date(2024, 12, 1)
END = date(2026, 11, 30)


def temp(d: date) -> float:
    """Ташкент «на бумаге»: −2 °C в середине января, +30 °C в середине июля."""
    doy = d.timetuple().tm_yday
    return 14.0 - 16.0 * math.cos(2 * math.pi * (doy - 15) / 365.25)


def noise(i: int, size: float) -> float:
    return size * math.sin(i * 12.9898) * math.cos(i * 4.1414)


days = [START + timedelta(days=i) for i in range((END - START).days + 1)]
temps = {d: round(temp(d), 1) for d in days}

# ---- газ: база 2 м³ + 0,8 м³ на градус ниже 15 °C ----
gas = [(d, max(0.0, 2.0 + 0.8 * max(0.0, 15.0 - temps[d]) + noise(i, 0.3))) for i, d in enumerate(days)]
m = wm.fit_days(gas, temps, end=END)
check("газ: найдено отопление", m["kind"], "heat")
check("газ: порог отопления около 15 °C", abs(m["t_heat"] - 15.0) <= 0.5, True)
check("газ: база около 2 м³/сут", abs(m["b"] - 2.0) < 0.2, True)
check("газ: прибавка около 0,8 м³ на градус", abs(m["h"] - 0.8) < 0.05, True)
check("газ: R² высокий", m["r2"] > 0.95, True)
check("газ: суточная модель", m["granularity"], "day")

# ---- свет: фон 5 кВт·ч + обогрев ниже 12 °C + кондиционер выше 24 °C ----
power = [(d, 5.0 + 0.3 * max(0.0, 12.0 - temps[d]) + 0.6 * max(0.0, temps[d] - 24.0) + noise(i, 0.4))
         for i, d in enumerate(days)]
m = wm.fit_days(power, temps, end=END)
check("свет: найдены и холод, и жара", m["kind"], "both")
check("свет: порог кондиционера около 24 °C", abs(m["t_cool"] - 24.0) <= 1.0, True)
check("свет: порог обогрева около 12 °C", abs(m["t_heat"] - 12.0) <= 1.5, True)
check("свет: прибавка в жару около 0,6", abs(m["c"] - 0.6) < 0.1, True)

# ---- нет связи с погодой: модель «без погоды» ----
flat = [(d, 10.0 + noise(i, 2.0)) for i, d in enumerate(days)]
m = wm.fit_days(flat, temps, end=END)
check("без связи с погодой: flat", m["kind"], "flat")
check("flat: прогноз = среднее", abs(wm.predict(m, 30.0) - 10.0) < 0.3, True)

# ---- окно 2 года: старые дни не берутся ----
old = [(d - timedelta(days=900), 99.0) for d in days[:100]]
m = wm.fit_days(old + gas, temps | {d: 0.0 for d, _ in old}, end=END)
check("окно: модель начинается не раньше чем за 730 дней", m["from"] >= (END - timedelta(days=729)).isoformat(), True)
check("окно: старые выбросы не испортили базу", abs(m["b"] - 2.0) < 0.2, True)

check("мало данных: None", wm.fit_days(gas[:30], temps, end=END), None)

# ---- вода: показания раз в месяц, м³ растут в жару (полив) ----
water_rows = []
d = START
while d <= END:
    y, mo = d.year, d.month
    month_days = [x for x in days if (x.year, x.month) == (y, mo)]
    total = sum(0.5 + 0.05 * max(0.0, temps[x] - 18.0) for x in month_days)
    water_rows.append((y, mo, round(total * (1 + noise(mo + y, 0.02)), 3)))
    d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
m = wm.fit_months(water_rows, temps, end=(2026, 11))
check("вода: месячная модель", m["granularity"], "month")
check("вода: найдена прибавка в жару", m["kind"] in ("cool", "both"), True)
check("вода: R² высокий", m["r2"] > 0.8, True)
check("вода: точек 24", m["n"], 24)

# ---- прогноз месяца: сумма по дням, температура — факт/прогноз/норма ----
model = {"kind": "heat", "b": 2.0, "h": 1.0, "c": 0.0, "t_heat": 15.0, "t_cool": None, "granularity": "day"}
fc = {date(2027, 1, d): 5.0 for d in range(1, 17)}     # прогноз на 16 дней: +5 °C
norm = {(1, d): 0.0 for d in range(1, 32)}              # норма января: 0 °C
r = wm.month_forecast(model, 2027, 1, {}, fc, norm)
check("месяц: 16 дней по прогнозу + 15 по норме", r["units"], 16 * (2 + 10) + 15 * (2 + 15))
check("месяц: средняя ожидаемая температура", r["temp"], round((16 * 5.0) / 31, 1))
r = wm.month_forecast(model, 2027, 1, {}, fc, norm, after_day=20)
check("месяц: только дни после 20-го", r["units"], 11 * (2 + 15))
check("месяц: дней посчитано", r["days"], 11)
check("прогноз не бывает отрицательным", wm.predict({**model, "b": -5.0, "h": 0.0}, 20.0), 0.0)

# ---- вода по показаниям счётчика: промежутки разной длины, вес — дни ----
ivs, a = [], START
for i, length in enumerate((40, 90, 25, 120, 60, 75, 33, 100)):
    b = a + timedelta(days=length)
    ivs.append({"from": a, "to": b, "m3": round(length * (1.0 + (0.3 if i % 2 else -0.3)), 3)})
    a = b
m = wm.fit_intervals(ivs, temps, end=END)
check("интервалы: связи с погодой нет — средний расход", m["kind"], "flat")
total_days = sum((iv["to"] - iv["from"]).days for iv in ivs)
check("интервалы: среднее взвешено по дням (Σ м³ / Σ дней)",
      abs(m["b"] - sum(iv["m3"] for iv in ivs) / total_days) < 1e-3, True)
check("интервалы: вид модели", m["granularity"], "interval")
check("интервалы: мало — None", wm.fit_intervals(ivs[:2], temps, end=END), None)

# ---- уровень: последний год на 20 % ниже двухлетней модели ----
m2 = wm.fit_days(gas, temps, end=END)
lower = [(d, y * (0.8 if d > END - timedelta(days=365) else 1.0)) for d, y in gas]
k = wm.level_factor(m2, lower, temps, end=END)
check("уровень: около 0,8 (последний год на 20 % ниже модели)", abs(k - 0.8) < 0.03, True)
s = wm.scaled(m2, 0.8)
check("уровень: модель умножена целиком", (round(s["b"] / m2["b"], 2), round(s["h"] / m2["h"], 2), s["level"]), (0.8, 0.8, 0.8))
# дом изменился (последний год на 20 % ниже): форма — по последнему году
ins = [(d, 2.0 * (0.85 if d > END - timedelta(days=365) else 1.0)
        + 0.8 * (0.75 if d > END - timedelta(days=365) else 1.0) * max(0.0, 15.0 - temps[d]) + noise(i, 0.3))
       for i, d in enumerate(days)]
fm = wm.fit_forecast(ins, temps, end=END)
check("дом изменился: форма по последнему году", (fm["recent"], fm["from"] > (END - timedelta(days=366)).isoformat()), (True, True))
check("дом изменился: наклон как после перемен (≈0,6), база ≈1,7",
      (abs(fm["h"] - 0.6) < 0.05, abs(fm["b"] - 1.7) < 0.2), (True, True))
check("дом изменился: level показывает, насколько ниже двух лет", fm["level"] < 0.93, True)
same = wm.fit_forecast(gas, temps, end=END)
check("дом тот же: форма за 2 года с уровнем", (same["recent"], abs(same["level"] - 1) < 0.07), (False, True))
check("уровень: ограничен 0,5–1,5", wm.level_factor(m2, [(d, y * 10) for d, y in gas], temps, end=END), 1.5)

# ---- по месяцам: пересчёт на счёт умножает и месяц, и остаток текущего ----
norm2 = norm | {(2, d): 20.0 for d in range(1, 30)} | {(3, d): 20.0 for d in range(1, 32)}  # в феврале и марте тепло
u = wm.units_by_month(model, date(2027, 1, 10), {}, fc, norm2, last_day=9, months=3, ratio=0.5)
check("по месяцам: 3 месяца", sorted(u), [(2027, 1), (2027, 2), (2027, 3)])
check("по месяцам: текущий × 0,5", u[(2027, 1)]["units"], 447.0 / 2)
check("по месяцам: остаток текущего — дни после 9-го, × 0,5", u[(2027, 1)]["rest"], (7 * 12 + 15 * 17) / 2)
check("по месяцам: будущий × 0,5 (в тёплом феврале — только база)", u[(2027, 2)]["units"], 28 * 2.0 / 2)

# ---- проверка на прошлом годе: 3 года газа, модель по 2 годам до последнего года ----
D3 = [date(2023, 12, 1) + timedelta(days=i) for i in range((END - date(2023, 12, 1)).days + 1)]
T3 = {d: round(temp(d), 1) for d in D3}
G3 = [(d, max(0.0, 2.0 + 0.8 * max(0.0, 15.0 - T3[d]) + noise(i, 0.3))) for i, d in enumerate(D3)]
ck = wm.check_last_year(G3, T3, end=END)
check("проверка: 12 месяцев", ck["months"], 12)
check("проверка: на ровной погоде ошибка маленькая", ck["wape"] < 5 and abs(ck["year"]) < 3, True)
check("проверка: есть сравнение с прежним способом", ck["old_wape"] is not None, True)
check("проверка: с известной погодой не хуже, чем по норме", ck["weather_wape"] <= ck["wape"] + 0.5, True)

# ---- хаб: подбор модели раз в месяц ----
from kommunalka.core import analysis  # noqa: E402

got = analysis.forecast_model("gas", {"daily": G3}, T3, None, date(2026, 12, 5))
check("хаб: модель газа подобрана, с уровнем и проверкой",
      (got["month"], got["model"]["kind"], "level" in got["model"], got["model"]["check"]["months"]),
      ("2026-12", "heat", True, 12))
check("хаб: в том же месяце берётся кэш", analysis.forecast_model("gas", {}, T3, got, date(2026, 12, 20)) is got, True)
check("хаб: кэш прошлой версии подбора не берётся",
      analysis.forecast_model("gas", {"daily": G3}, T3, {**got, "v": 1}, date(2026, 12, 20))["v"],
      analysis.FORECAST_MODEL_VERSION)
none = analysis.forecast_model("power", {"daily": []}, T3, None, date(2026, 12, 5))
check("хаб: нет данных — модели нет и это не запоминается", (none["model"], none["month"]), (None, None))
gap = analysis.forecast_model("power", {"daily": G3}, T3, None, date(2026, 12, 5),
                              exclude=((2023, 1), (2026, 11)))
check("хаб: исключённые месяцы не берутся", gap["model"] is None or gap["model"]["n"] < 10, True)
wat = analysis.forecast_model("water", {"intervals": ivs}, temps, None, date(2026, 12, 5))
check("хаб: вода — по промежуткам показаний", wat["model"]["granularity"], "interval")

# ---- для прогноза ресурса ----
mu, pub = wm.for_forecast({"model": {**model, "bill_ratio": 0.98}, "temps": {}, "forecast": fc, "norm": norm2},
                          date(2027, 1, 10), last_day=9, months=2)
check("для прогноза: месяцы и описание", (sorted(mu), pub["kind"], pub["bill_ratio"]), ([(2027, 1), (2027, 2)], "heat", 0.98))
check("для прогноза: без модели — прежний способ", wm.for_forecast(None, date(2027, 1, 10)), (None, None))

finish()
