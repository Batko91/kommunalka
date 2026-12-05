"""Строки месяцев для ИИ-сводки: свет и вода. python -I -X utf8 tests/test_month_rows.py"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.power.history import month_rows as power_rows  # noqa: E402
from kommunalka.water.parse import month_rows as water_rows  # noqa: E402

bills = [
    {"period": "2026-11-01", "totalCalcKwh": 412300, "totalSum": 28561000, "meterSerialNumber": "SN"},
    {"period": "2026-10-01T00:00:00", "totalCalcKwh": None, "totalSum": None},
    {"period": None},
]
paid = [(date(2026, 11, 5), 100000.0), (date(2026, 11, 20), 50000.5), (date(2026, 9, 1), 7.0)]
check("свет: по порядку, кВт·ч и сумы, оплаты месяца", power_rows(bills, paid), [
    {"month": "2026-10", "units": None, "accrued": None, "paid": None},
    {"month": "2026-11", "units": 412.3, "accrued": 285610.0, "paid": 150000.5},
])
water = [
    {"start": date(2026, 11, 1), "m3_total": 9.0, "charged": 31248.0, "paid": 30000.0, "location": "x"},
    {"start": date(2026, 10, 1), "m3_total": None, "charged": 0.0, "paid": 0.0},
    {"start": None, "m3_total": 1.0},
]
check("вода: по порядку", water_rows(water), [
    {"month": "2026-10", "units": None, "accrued": 0.0, "paid": 0.0},
    {"month": "2026-11", "units": 9.0, "accrued": 31248.0, "paid": 30000.0},
])

if __name__ == "__main__":
    finish()
