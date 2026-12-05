"""Сводка для ИИ: только разрешённые поля, личного нет. python -I -X utf8 tests/test_ai_digest.py"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core import ai_digest as D  # noqa: E402

TODAY = date(2026, 12, 5)
FIO, ADDR, ACC, SERIAL = "Иванов Иван Иванович", "Ташкент, ул. Тестовая 5", "998877665544", "SN-0042-SECRET"
LAT, READING = 41.3111, 98765.4


def months(n, start):
    y, m = start
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


fc = {
    "method": "weather", "model": {"recent": True, "lat": LAT, "account": ACC},
    "current": {"period": "2026-12", "units": 619.4, "cost": 788800.0, "so_far": 150.0, "temp": 4.3,
                "last_year_units": 638.0, "basis": {"model": "weather"}},
    "months": [{"period": p, "units": 500.0, "cost": 600000.0, "temp": 3.0, "name": "x"} for p in months(12, (2026, 12))],
    "total_12m_units": 3700.5, "total_12m_cost": 4419800.0, "recommended_payment": 349000.0,
    "enough_until": "2027-01-10", "balance_in_12m": -3177300.3, "level_12m": 3650.0,
    "tariff": {"season_now": "winter", "used_this_month": 150.0, "price_now": 1000.0, "tier_now": 1,
               "tier_end": 500.0, "remaining": 350.0, "winter": "0–500 м³: 1000", "summer": "0–100 м³: 1000",
               "winter_months": ["Январь", "Декабрь"], "account": ACC},
}
gas = {
    "utility": "gas", "balance": -50000.0, "month_used": 150.0, "norm": 500.0, "last_data": "2026-12-04",
    "customer": {"fio": FIO, "address": ADDR}, "account_number": ACC, "forecast": fc,
    "closed_month": {"period": "2026-11", "units": 563.0, "cost": 700000.0, "paid": 500000.0,
                     "units_year_ago": 600.0, "fio": FIO},
    "osv_months": {p: {"gas": 400.0, "accrual_total": 500000.0, "repayment_total": 450000.0, "fio": FIO,
                       "address": ADDR} for p in months(30, (2024, 6))},
    "daily": [(TODAY - timedelta(days=i), 20.0) for i in range(800)],
}
power = {
    "utility": "power", "balance": 12000.0, "month_used": 80.0, "last_data": "2026-12-04",
    "forecast": {**fc, "tariff": {"tiers": "0–200 кВт·ч: 600", "price_now": 600.0}},
    "month_rows": [{"month": p, "units": 300.0, "accrued": 200000.0, "paid": 200000.0, "meter": SERIAL}
                   for p in months(30, (2024, 6))],
    "months": [{"period": "2026-11-01", "meterSerialNumber": SERIAL, "accountNumber": ACC}],
    "export_months": [{"month": "2026-11", "taken_kwh": 500, "exported_kwh": 210, "meter": SERIAL}],
}
water = {
    "utility": "water", "balance": 0.0, "month_used": None, "reading_due": True,
    "last_reading": {"date": "2026-11-25", "value": READING}, "intervals": [{"meter": SERIAL}],
    "meters": [{"location": ADDR}], "forecast": {},
    "month_rows": [{"month": "2026-11", "units": 9.0, "accrued": 31248.0, "paid": 30000.0}],
}
found = {"gas": {"anomalies": [{"date": "2026-11-20", "rule": "two_days", "z": 3.1, "account": ACC}],
                 "cache": {"x": ACC}}}
active = {"gas": [{"kind": "debt", "level": "critical", "title": "Газ: долг", "message": "Долг 50 000 сум.",
                   "key": "gas:debt:2026-12", "entry_title": f"Газ ({ACC})"},
                  {"kind": "ai", "level": "important", "title": "ИИ: важное", "message": "прошлый ответ ИИ"}]}
days = {(date(2024, 1, 1) + timedelta(days=i)).isoformat(): 10.0 + (i % 30) / 10 for i in range(1070)}
fcw = {(TODAY + timedelta(days=i)).isoformat(): 2.0 for i in range(-2, 20)}

dg = D.build({"gas": gas, "power": power, "water": water}, found, active, days, fcw, TODAY, "ru")
text = json.dumps(dg, ensure_ascii=False)
G = dg["utilities"]["gas"]
check("личного нет", [s for s in (FIO, ADDR, ACC, SERIAL, str(LAT), str(READING)) if s in text], [])
check("все пути — из списка разрешённых", sorted(set(D.key_paths(dg)) - D.ALLOWED_PATHS), [])
check("услуги", sorted(dg["utilities"]), ["gas", "power", "water"])
check("месяцев газа — 24, последние", (len(G["months"]), G["months"][-1]["month"]), (24, "2026-11"))
check("месяц газа", G["months"][-1], {"month": "2026-11", "units": 400.0, "accrued": 500000.0, "paid": 450000.0})
check("наш прогноз месяца", G["forecast"]["month"]["units"], 619.4)
check("признак recent", G["forecast"]["recent"], True)
check("ступень", G["forecast"]["tariff"]["remaining"], 350.0)
check("зимние месяцы", G["forecast"]["tariff"]["winter_months"], ["Январь", "Декабрь"])
check("следующие месяцы", len(G["forecast"]["next_months"]), 11)
check("соцнорма", G["norm"], 500.0)
check("вода: пора передать, только дата", (dg["utilities"]["water"]["reading_due"],
                                          dg["utilities"]["water"]["last_reading_date"]), (True, "2026-11-25"))
check("вода: пустой прогноз не попадает", "forecast" in dg["utilities"]["water"], False)
check("свет: отдача", dg["utilities"]["power"]["export_months"],
      [{"month": "2026-11", "taken_kwh": 500, "exported_kwh": 210}])
check("оповещение без лишних полей, прошлое «ИИ: важное» не уходит обратно в ИИ", G["alerts"],
      [{"kind": "debt", "level": "critical", "title": "Газ: долг", "message": "Долг 50 000 сум."}])
check("необычный день без лишних полей", G["anomalies"], [{"date": "2026-11-20", "rule": "two_days", "z": 3.1}])
check("погода: 24 месяца с нормой", (len(dg["weather"]["months"]), sorted(dg["weather"]["months"][0])),
      (24, ["month", "norm", "t"]))
check("прогноз погоды: с сегодня, до 16 дней", (dg["weather"]["forecast"][0]["day"], len(dg["weather"]["forecast"])),
      ("2026-12-05", 16))
check("сводка компактная (< 40 000 знаков)", len(text) < 40000, True)
check("дней в месяце и осталось (с сегодня): 5 декабря", (dg["days_in_month"], dg["days_left"]), (31, 27))
only = D.build({"power": power}, {}, {}, {}, {}, TODAY, "ru")
check("только свет — тоже собирается", (sorted(only["utilities"]), only["weather"]),
      (["power"], {"months": [], "forecast": []}))
feb = D.build({"power": power}, {}, {}, {}, {}, date(2027, 2, 28), "ru")
check("последний день февраля — остался 1 день", (feb["days_in_month"], feb["days_left"]), (28, 1))
leap = D.build({"power": power}, {}, {}, {}, {}, date(2028, 2, 1), "ru")
check("високосный февраль, 1-е число", (leap["days_in_month"], leap["days_left"]), (29, 29))
check("дни — из списка разрешённых", sorted({"days_in_month", "days_left"} - D.ALLOWED_PATHS), [])
check("наш прогноз для проверки ответа", D.ours({"gas": gas})["gas"], {"month_units": 619.4, "year_units": 3700.5})
check("ключи — только листья", D.key_paths({"a": {"b": [1, {"c": 2}]}, "d": []}), ["a.b[]", "a.b[].c"])

if __name__ == "__main__":
    finish()
