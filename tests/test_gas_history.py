"""Офлайн-тесты разбора кабинета (без Home Assistant). Данные синтетические.

Запуск: python -I tests/test_gas_history.py
"""
import sys
from datetime import date, datetime, timedelta, timezone  # noqa: F401
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check  # noqa: E402
from kommunalka.gas import parsing  # noqa: E402
from kommunalka.gas import history  # noqa: E402
from kommunalka.gas import osv  # noqa: E402

TZ5 = timezone(timedelta(hours=5))

# --- parse_dt: все вероятные форматы ---
check("ISO", parsing.parse_dt("2026-11-29T10:15:00"), datetime(2026, 11, 29, 10, 15, tzinfo=TZ5))
check("ISO с долями", parsing.parse_dt("2026-11-29T10:15:00.123").date(), date(2026, 11, 29))
check("пробел", parsing.parse_dt("2026-11-29 10:15:00"), datetime(2026, 11, 29, 10, 15, tzinfo=TZ5))
check("дата", parsing.parse_dt("2026-11-29").date(), date(2026, 11, 29))
check("ДД.ММ.ГГГГ ЧЧ:ММ:СС", parsing.parse_dt("29.11.2026 10:15:00"), datetime(2026, 11, 29, 10, 15, tzinfo=TZ5))
check("ДД.ММ.ГГГГ ЧЧ:ММ", parsing.parse_dt("29.11.2026 10:15").date(), date(2026, 11, 29))
check("ДД.ММ.ГГГГ", parsing.parse_dt("29.11.2026").date(), date(2026, 11, 29))
check("epoch мс (число)", parsing.parse_dt(1795929300000), datetime(2026, 11, 29, 5, 15, tzinfo=timezone.utc))
check("epoch мс (строка)", parsing.parse_dt("1795929300000").date(), date(2026, 11, 29))
check("epoch с", parsing.parse_dt(1795929300), datetime(2026, 11, 29, 5, 15, tzinfo=timezone.utc))
check("пусто", parsing.parse_dt(""), None)
check("None", parsing.parse_dt(None), None)
check("мусор", parsing.parse_dt("abc"), None)

# --- платежи: каналы с разными полями, дубли дня, удалённые, нули ---
payments = [
    {"amount": 100.0, "transaction_time": "2026-11-29T10:00:00"},           # payment-rp
    {"amount": "50,5", "transaction_time": "2026-11-29 18:00:00"},          # тот же день
    {"summa": 200, "created_date": "15.10.2026 09:00:00"},                  # payment-munis
    {"summa": 999, "created_date": "2026-10-01", "deleted": True},          # удалён — пропуск
    {"amount": 0, "transaction_time": "2026-09-01"},                        # ноль — пропуск
    {"amount": 70, "created_date": 1756684800000},                          # epoch мс
    {"amount": 10},                                                         # без даты — пропуск
]
paid = history.daily_payments(payments)
check("платежи: дни", [d for d, _ in paid], [date(2025, 9, 1), date(2026, 10, 15), date(2026, 11, 29)])
check("платежи: сумма 29.11", dict(paid)[date(2026, 11, 29)], 150.5)
check("платежи: munis", dict(paid)[date(2026, 10, 15)], 200.0)

# --- помесячная ОСВ: порядок, дубли месяца, пустые значения ---
m_rows = [
    {"ac_month": 12, "ac_year": 2026, "gas_consume_meter": 30.0, "accrual_total": 300},
    {"ac_month": "11", "ac_year": "2026", "gas_consume_meter": "25", "accrual_total": 250},
    {"ac_month": 10, "ac_year": 2026, "gas_consume_meter": None, "gas_consume_standart": 12, "accrual_total": 120},
    {"ac_month": 11, "ac_year": 2026, "gas_consume_meter": 26, "accrual_total": 260},  # дубль — последнее
    {"ac_month": None, "ac_year": 2026, "gas_consume_meter": 99},                       # без месяца
]
cons = history.monthly_consumption(m_rows)
check("расход: месяцы", [d for d, _ in cons], [date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)])
check("расход: дубль→последнее", dict(cons)[date(2026, 11, 1)], 26.0)
check("расход: норматив, если нет счётчика", dict(cons)[date(2026, 10, 1)], 12.0)
acc = history.monthly_accruals(m_rows)
check("начислено: 12.2026", dict(acc)[date(2026, 12, 1)], 300.0)

# --- извлекатели сенсоров на синтетическом ответе ---
data = {
    "customer": {"saldo_out": "1000.5", "last_pay_amount": 100, "last_pay_date": "29.11.2026 10:00:00",
                 "last_readings_value": 5, "last_readings_date": "2026-12-01", "code": "X"},
    "m_account": {"accrual_total": 300, "repayment_total": 100, "gas_consume_meter": 30},
    "meters": [{"last_readings_value": 6, "last_readings_date": 1796083200000}],
}
check("balance (как на сайте: долг = минус)", parsing.balance(data), -1000.5)
check("balance status", parsing.balance_attrs(data), {"status": "Дебитор"})
check("last_payment", parsing.last_payment(data), 100.0)
check("last_payment_date", parsing.last_payment_date(data).date(), date(2026, 11, 29))
check("meter_reading (счётчик важнее счёта)", parsing.meter_reading(data), 6.0)
check("meter_last_check (epoch)", parsing.meter_last_check(data).date(), date(2026, 12, 1))
check("used_gas_this_month", parsing.used_gas_this_month(data), 30.0)

# --- список платежей с каналом ---
tagged = [
    {"amount": 100, "transaction_time": "2026-11-29T10:00:00", "epay_partners_name": "PAYNET", "_channel": 3},
    {"summa": 200, "created_date": "15.10.2026 09:00:00", "_channel": 4},
    {"amount": 50, "transaction_time": "2026-11-30", "epay_partners_name": " ", "_channel": 3},
    {"summa": 999, "created_date": "2026-10-01", "deleted": True, "_channel": 4},
    {"amount": 30, "created_date": "2026-09-05", "_channel": 2},
]
pl = history.payment_list(tagged, limit=3)
check("платежи: новые сверху, лимит", [p["date"] for p in pl], ["2026-11-30", "2026-11-29", "2026-10-15"])
check("платежи: партнёр", pl[1]["source"], "PAYNET")
check("платежи: пустой партнёр → канал", pl[0]["source"], "Онлайн")
check("платежи: MUNIS", pl[2]["source"], "MUNIS")

# --- таблица по годам ---
yt = history.year_table(
    [(date(2025, 12, 1), 40.0), (date(2026, 1, 1), 50.0)],
    [(date(2026, 1, 1), 500.0)],
    [(date(2026, 1, 3), 100.0), (date(2026, 1, 20), 50.0), (date(2025, 12, 31), 10.0)],
)
check("годы: ключи по порядку", list(yt), ["2025", "2026"])
check("годы: газ янв 2026", yt["2026"]["gas"][0], 50.0)
check("годы: оплаты янв суммируются", yt["2026"]["paid"][0], 150.0)
check("годы: пустой месяц None", yt["2026"]["gas"][1], None)
check("годы: итог оплат 2026", yt["2026"]["total"]["paid"], 150.0)
check("годы: итог начислено 2025 пусто", yt["2025"]["total"]["accrued"], None)


# --- ОСВ: цифры со скриншотов кабинета владельца (ноябрь и октябрь 2026, не секретные) ---
nov_row = {"id": 77, "ac_month": 11, "ac_year": 2026, "saldo_in": "-218499.68", "saldo_out": -242499.68,
           "accrual_total": 676000, "accrual_pok": 676000, "accrual_standard": None, "accrual_act": 0,
           "repayment_total": 700000, "repayment_munis": 0, "repayment_online": 700000,
           "repayment_ticket": None, "gas_consume_meter": 563, "fio": "НЕ ДОЛЖНО ПОПАСТЬ В КЭШ"}
nov_groups = [
    {"tariff_amount": 1100, "is_winter": 1, "consume_start": 0, "consume_end": 500},
    {"tariff_amount": 2000, "is_winter": 1, "consume_start": 500, "consume_end": 2500},
]
nov_rates = [
    {"ac_month": 11, "ac_year": 2026, "gas_consume": 500, "tariff_amount": 1100, "accural_amount": 550000, "is_winter": 1},
    {"ac_month": 11, "ac_year": 2026, "gas_consume": 63, "tariff_amount": 2000, "accural_amount": 126000, "is_winter": 1},
]
m = osv.build_month(nov_row, nov_rates, {"rows": nov_groups})
check("ОСВ период", (m["period"], m["month_name"]), ("2026-11", "Ноябрь"))
check("ОСВ сальдо как на сайте", (m["saldo_in"], m["saldo_out"]), (218499.68, 242499.68))
check("ОСВ статус", m["status"], "Кредитор")
check("ОСВ расход = сумма шкал", m["gas"], 563.0)
check("ОСВ шкалы: подписи", [(s["label"], s["level"], s["from"], s["to"]) for s in m["scales"]],
      [("Социальная норма", 1, 0, 500), ("Сверх нормы", 2, 500, 2500)])
check("ОСВ шкала 2: строка", m["scales"][1]["rows"],
      [{"period": "11.2026", "m3": 63.0, "price": 2000.0, "sum": 126000.0}])
check("ОСВ сумма шкал = начислено", sum(r["sum"] for s in m["scales"] for r in s["rows"]), m["accrual_total"])
check("ОСВ оплаты", (m["repayment_total"], m["repayment_online"], m["repayment_munis"], m["repayment_ticket"]),
      (700000.0, 700000.0, 0.0, 0.0))
check("ОСВ пусто = 0 (как сайт)", m["accrual_standard"], 0.0)
check("кэш: лишние поля отброшены", "fio" in osv.slim_row(nov_row), False)
check("кэш: id сохранён", osv.slim_row(nov_row)["id"], 77)

oct_row = {"ac_month": 10, "ac_year": 2026, "saldo_in": -312499.68, "saldo_out": -218499.68,
           "accrual_total": 794000, "repayment_total": 700000, "repayment_munis": 300000, "repayment_online": 400000}
oct_groups = [{"tariff_amount": 1100, "is_winter": 0, "consume_start": 0, "consume_end": 100},
              {"tariff_amount": 2000, "is_winter": 0, "consume_start": 100, "consume_end": 2500}]
oct_rates = [
    {"ac_month": 10, "ac_year": 2026, "gas_consume": 100, "tariff_amount": 1100, "accural_amount": 110000, "is_winter": 0},
    {"ac_month": 10, "ac_year": 2026, "gas_consume": 342, "tariff_amount": 2000, "accural_amount": 684000, "is_winter": 0},
]
o = osv.build_month(oct_row, oct_rates, oct_groups)
check("октябрь: лето, расход", ([s["season"] for s in o["scales"]], o["gas"]), (["summer", "summer"], 442.0))
check("октябрь: шкала 1", o["scales"][0]["rows"][0]["sum"], 110000.0)

mix = osv.scales(
    [{"gas_consume": 10, "tariff_amount": 380, "accural_amount": 3800, "is_winter": 0, "ac_month": 1, "ac_year": 2022}],
    [{"tariff_amount": 380, "is_winter": 0}, {"tariff_amount": 1000, "is_winter": 1, "consume_start": 0, "consume_end": 200}],
)
check("старый тариф 380 и новая зима", [(s["label"], s["season"]) for s in mix],
      [("Старый тариф", "summer"), ("Социальная норма", "winter")])
check("статусы", [osv.balance_status(x) for x in (5, -100, -25000, None)],
      ["Дебитор", "Мало средств", "Кредитор", None])
check("недавние месяцы (январь)", osv.recent_keys(date(2027, 1, 10)), {"2027-01", "2026-12"})
check("месяц без строк расчёта: расход из строки", osv.build_month(nov_row)["gas"], 563.0)
check("строка без периода", osv.build_month({"saldo_out": 1}), None)


# --- даты платежей по Ташкенту: 17.11 21:30 UTC = 18.11 02:30 Ташкент (как на сайте) ---
night = [{"amount": 100000, "transaction_time": int(datetime(2026, 11, 17, 21, 30, tzinfo=timezone.utc).timestamp() * 1000),
          "epay_partners_name": "PAYNET"},
         {"summa": 300000, "created_date": "2026-10-05", "_channel": 4}]
check("ночной платёж: дата по Ташкенту", history.daily_payments(night)[-1][0], date(2026, 11, 18))
pl = history.payment_list(night)
check("список: дата/время/оператор", (pl[0]["date"], pl[0]["time"], pl[0]["source"]), ("2026-11-18", "02:30", "PAYNET"))
check("список: дата без времени", (pl[1]["date"], pl[1]["time"], pl[1]["source"]), ("2026-10-05", None, "MUNIS"))

# --- суточная статистика: расход по показаниям, итог месяца = ОСВ; начисления по дням ---
rd = [{"date": "2026-11-01", "consume": 10}, {"date": "2026-11-02", "consume": 30}, {"date": "2026-10-31", "consume": 5}]
mon = [(date(2026, 10, 1), 5.0), (date(2026, 11, 1), 40.0), (date(2021, 7, 1), 100.0)]
dc = history.daily_consumption(rd, mon)
check("суточный расход: дни из показаний, остаток месяца без показаний — на 1-е",
      dc, [(date(2021, 7, 1), 100.0), (date(2026, 10, 31), 5.0), (date(2026, 11, 1), 10.0), (date(2026, 11, 2), 30.0)])
check("суточный расход: итог ноября = ОСВ", sum(v for d, v in dc if d.month == 11 and d.year == 2026), 40.0)
part = history.daily_consumption([{"date": "2021-07-15", "consume": 30}], [(date(2021, 7, 1), 100.0)])
check("месяц с частью показаний: остаток 70 на 1-е", part, [(date(2021, 7, 1), 70.0), (date(2021, 7, 15), 30.0)])
sp = history.daily_spread([(date(2026, 11, 1), 400.0), (date(2021, 7, 1), 50.0), (date(2026, 9, 1), 0.0)], dc)
check("начисления по дням пропорционально расходу", sp,
      [(date(2021, 7, 1), 50.0), (date(2026, 11, 1), 100.0), (date(2026, 11, 2), 300.0)])

_load.finish()
