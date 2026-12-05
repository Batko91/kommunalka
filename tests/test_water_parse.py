"""Вода: разбор ответов кабинета, проверка показания, напоминание, прогноз. Данные выдуманные."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import _load  # noqa: E402
from _load import check, finish  # noqa: E402
from kommunalka.water import forecast, parse  # noqa: E402

# --- деньги, периоды, даты
check("тийины → сумы", parse.money(1234567), 12345.67)
check("пусто → None", parse.money(None), None)
check("2612 → декабрь 2026", parse.period_start(2612), date(2026, 12, 1))
check("2109 → сентябрь 2021", parse.period_start("2109"), date(2021, 9, 1))
check("1300 → нет такого месяца", parse.period_start(1300), None)
check("ISO с временем", parse.parse_day("2026-11-04T10:44:45"), date(2026, 11, 4))
check("дд.мм.гггг", parse.parse_day("04.11.2026"), date(2026, 11, 4))
check("мусор", parse.parse_day("вчера"), None)

# --- баланс: + = переплата
check("CREDET — переплата", parse.balance({"sld_sum": 500000, "sld_sst": "CREDET"}), 5000.0)
check("DEBET — долг", parse.balance({"sld_sum": 500000, "sld_sst": "DEBET"}), -5000.0)
check("незнакомая пометка — неизвестно", parse.balance({"sld_sum": 500000, "sld_sst": "??"}), None)

PROFILE = {"sld_sum": 1000000, "sld_sst": "CREDET", "rtpl_sum": 3472, "rtpl_typ": "METER", "cprd": 2612,
           "lpsum": 50000, "lpdt": "20.11.2026", "lppt": "Paynet", "cmd": 2,
           "fio": "ИВАНОВ И.И.", "pspt": "AA1234567", "inn": "123456789", "phn": "+998900000000",
           "addr": "ул. Примерная", "cad": "10:01:01:01:01:0001", "pid": "1234567890"}
pub = parse.profile_public(PROFILE)
check("профиль: баланс", pub["balance"], 10000.0)
check("профиль: тариф в сумах", pub["tariff"], 3472.0)
check("профиль: последний платёж в сумах", pub["last_payment"], 50000.0)
check("профиль: дата платежа", pub["last_payment_date"], date(2026, 11, 20))
check("профиль: есть счётчик", pub["has_meter"], True)
check("профиль: личных данных нет",
      sorted(set(pub) & {"fio", "pspt", "inn", "phn", "addr", "cad", "pid"}), [])

# --- месяцы: сальдо и м³
SALDO = [  # сайт отдаёт новые первыми; out = in + chrg − pay + corr, out < 0 — переплата
    {"prd_id": 2612, "in_sld": -1000000, "chrg": 2083200, "pay": 0, "corr": None, "out_sld": 1083200},
    {"prd_id": 2611, "in_sld": -500000, "chrg": 1276800, "pay": 2000000, "corr": 223200, "out_sld": -1000000},
]
DETAILS = {
    2612: {"chrg": [{"prg": "По водомеру", "im3": 6, "isum": 2083200, "om3": 0, "osum": 0},
                    {"prg": "Полив", "im3": 0, "isum": 0, "om3": 0, "osum": 0}], "corr": []},
    2611: {"chrg": [{"prg": "По водомеру", "im3": 6, "isum": 1276800, "om3": 0, "osum": 0}],
           "corr": [{"item": "перерасчёт", "im3": 1, "isum": 223200, "om3": 0, "osum": 0}]},
}
rows = parse.months(SALDO, DETAILS)
check("месяцы по возрастанию", [m["period"] for m in rows], ["2026-11", "2026-12"])
check("ноябрь: начальное сальдо — переплата", rows[0]["opening"], 5000.0)
check("ноябрь: конечное сальдо — переплата", rows[0]["closing"], 10000.0)
check("ноябрь: м³ с поправкой", (rows[0]["m3"], rows[0]["m3_correction"], rows[0]["m3_total"]), (6.0, 1.0, 7.0))
check("ноябрь: тариф месяца", rows[0]["tariff"], 2128.0)
check("декабрь: новый тариф", rows[1]["tariff"], 3472.0)
check("декабрь: долг после начисления", rows[1]["closing"], -10832.0)
check("без деталей — м³ неизвестны", parse.months(SALDO[:1], {})[0]["m3"], None)
check("м³ по месяцам для прогноза", parse.monthly_m3(rows), {(2026, 11): 7.0, (2026, 12): 6.0})

# --- счётчики
mt = parse.meters({"mtr": [{"loc_id": 7, "loc": "Ванна_Туалет", "sn": "123456789", "mdl": "ETK-15",
                            "dmtr": 15, "sdt": "2026-10-09", "sto": "2032-10-09", "mst": "ОПЛОМБИРОВАН ВПЕРВЫЕ",
                            "rt": 12, "irrg": 0}]})
check("счётчик: поверка до", mt[0]["inspect_until"], date(2032, 10, 9))
check("счётчик: показание", mt[0]["reading"], 12.0)

# --- история показаний со сменой счётчика (сайт отдаёт новые первыми)
RATES = [
    {"rt": 12, "stt": "Штатные показания", "dtt": "2026-11-04"},
    {"rt": 0, "stt": "Установка счетчика", "dtt": "2026-10-09"},
    {"rt": 950, "stt": "Снятие счетчика", "dtt": "2026-10-09"},
    {"rt": 999, "stt": "Отменено", "dtt": "2026-10-07"},
    {"rt": 940, "stt": "Штатные показания", "dtt": "2026-08-21"},
    {"rt": 900, "stt": "Штатные показания", "dtt": "2026-05-19"},
]
reads = parse.readings(RATES)
check("порядок в день замены: снятие, потом установка",
      [r["kind"] for r in reads if r["date"] == date(2026, 10, 9)], ["remove", "install"])
iv = parse.intervals(reads)
check("расход: старый счётчик до снятия и новый после установки",
      [(i["from"].isoformat(), i["to"].isoformat(), i["m3"]) for i in iv],
      [("2026-05-19", "2026-08-21", 40.0), ("2026-08-21", "2026-10-09", 10.0), ("2026-10-09", "2026-11-04", 12.0)])
check("отменённое показание не в счёт", any(i["m3"] == 59.0 for i in iv), False)
last = parse.last_reading(reads)
check("последнее показание — нового счётчика", (last["value"], last["date"]), (12.0, date(2026, 11, 4)))

# --- проверка перед отправкой
check("нормальное показание", parse.check_reading(18, 12), (18, None))
check("то же, что прошлое — можно (никого не было дома)", parse.check_reading(12, 12), (12, None))
check("строка с цифрами", parse.check_reading("18", 12), (18, None))
check("меньше прошлого — нельзя", parse.check_reading(11, 12), (None, "less_than_last"))
check("дробное — нельзя (только чёрные цифры)", parse.check_reading(18.5, 12), (None, "not_integer"))
check("не число", parse.check_reading("abc", 12), (None, "not_number"))
check("скачок больше 100 м³ — подозрительно", parse.check_reading(1200, 12), (None, "too_big"))
check("скачок с force — можно", parse.check_reading(1200, 12, force=True), (1200, None))
check("первое показание без истории", parse.check_reading(5, None), (5, None))

# --- напоминание
check("до 20-го не напоминаем", parse.reading_due(date(2026, 11, 4), date(2026, 12, 19)), False)
check("с 20-го, показаний в этом месяце нет — пора", parse.reading_due(date(2026, 11, 4), date(2026, 12, 20)), True)
check("в этом месяце уже передали — не надо", parse.reading_due(date(2026, 12, 3), date(2026, 12, 25)), False)
check("показаний нет вообще — пора", parse.reading_due(None, date(2026, 12, 21)), True)

# --- прогноз
hist = []
for y in (2025, 2026):
    for mo in range(1, 13):
        if (y, mo) <= (2026, 12):
            hist.append({"start": date(y, mo, 1), "m3_total": 6.0})
fc = forecast.build(hist, date(2026, 12, 5), balance=10000.0, tariff=3472.0)
check("прогноз: текущий месяц = начисленное", fc["current"]["units"], 6.0)
check("прогноз: цена месяца по тарифу", fc["current"]["cost"], round(6 * 3472.0, 2))
check("прогноз: деньги кончатся в этом месяце", fc["enough_until"][:7], "2026-12")
check("прогноз: тариф текстом", "3" in fc["tariff"]["tiers"], True)
fc0 = forecast.build(hist, date(2026, 12, 5), balance=None, tariff=None)
check("прогноз без тарифа — без цены", fc0["current"]["cost"], 0)

finish()
