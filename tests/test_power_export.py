"""Офлайн-проверки отдачи в сеть (солнечные панели) в power/history.py.

Запуск: python -I -X utf8 tests/test_power_export.py

Живых данных с отдачей нет: у дома, на котором проверялась интеграция, панелей нет. Форма данных взята
из кода сайта HET.uz и из ответов кабинета, где эти поля есть, но пустые:
- reading-histories: readingAMinus — показание «отдача» в Вт·ч (как readingAPlus), hasMinus — признак;
- eco-monthly-consumption: ecoKwh (отдано) и kwh (взято из сети) — уже в кВт·ч, не в Вт·ч.
"""

import pathlib
import sys
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _load  # noqa: E402,F401

from kommunalka.power.history import (  # noqa: E402
    daily_consumption,
    daily_export,
    export_months,
    export_totals,
    has_export,
)

D0 = date(2026, 3, 1)


def row(day: date, plus: int, minus: int | None = None, flag: bool = False, meter: str = "M1") -> dict:
    return {
        "readingDate": day.isoformat(),
        "readingAPlus": plus,
        "readingAMinus": minus,
        "hasMinus": flag,
        "meterSerialNumber": meter,
        "updatedAt": day.isoformat() + "T07:00",
    }


def test_export_days_come_from_a_minus() -> None:
    rows = [
        row(D0, 1_000_000, 50_000, True),
        row(D0 + timedelta(days=1), 1_010_000, 62_000, True),
        row(D0 + timedelta(days=3), 1_030_000, 68_000, True),  # 2-day gap: 6 kWh spread as 3/3
    ]
    export = daily_export(reversed(rows))  # API order is newest first
    assert [d.day.day for d in export] == [1, 2, 3]
    assert [round(d.kwh, 3) for d in export] == [12, 3, 3]
    # consumption is still counted from A+ only
    assert [round(d.kwh, 3) for d in daily_consumption(rows)] == [10, 10, 10]


def test_export_starts_where_a_minus_appears() -> None:
    # old one-way meter (no A−), then a two-way meter: export is known only between A− readings
    rows = [
        row(D0, 1_000_000),
        row(D0 + timedelta(days=1), 2_000, 0, True, meter="M2"),
        row(D0 + timedelta(days=2), 9_000, 5_000, True, meter="M2"),
    ]
    export = daily_export(rows)
    assert [(d.day.day, round(d.kwh, 3)) for d in export] == [(2, 5)]


def test_falling_a_minus_counts_as_unknown() -> None:
    rows = [row(D0, 1_000, 9_000, True), row(D0 + timedelta(days=1), 2_000, 4_000, True)]
    assert [d.kwh for d in daily_export(rows)] == [0.0]


def test_has_export() -> None:
    # как у дома без панелей: признак False, показание «отдача» пустое
    assert not has_export([row(D0, 1_000), row(D0 + timedelta(days=1), 2_000)])
    assert not has_export([])
    assert has_export([row(D0, 1_000, None, True)])
    assert has_export([row(D0, 1_000, 0)])


def test_export_months_are_already_kwh() -> None:
    raw = [
        {"period": "2026-02-01", "ecoKwh": 0, "kwh": 700, "tariffAndSpendedKwhs": []},
        {"period": "2026-01-01", "ecoKwh": 120, "kwh": 800, "tariffAndSpendedKwhs": []},
        {"period": None, "ecoKwh": 5, "kwh": 5},
        {"period": "2026-03-01", "ecoKwh": None, "kwh": 650},
    ]
    assert export_months(raw) == [
        {"month": "2026-01", "taken_kwh": 800, "exported_kwh": 120},
        {"month": "2026-02", "taken_kwh": 700, "exported_kwh": 0},
        {"month": "2026-03", "taken_kwh": 650, "exported_kwh": None},
    ]


def test_export_totals() -> None:
    months = [
        {"month": "2025-12", "taken_kwh": 900, "exported_kwh": 40},
        {"month": "2026-01", "taken_kwh": 800, "exported_kwh": 120},
        {"month": "2026-02", "taken_kwh": 700, "exported_kwh": 150},
    ]
    totals = export_totals(months, date(2026, 3, 1), 33.5)
    assert totals["last_month"] == {"month": "2026-02", "kwh": 150}
    assert totals["year"] == 303.5  # 120 + 150 + open March
    assert [m["month"] for m in totals["year_months"]] == ["2026-01", "2026-02"]

    january = export_totals(months[:2], date(2026, 1, 1), 10)
    assert january["last_month"] == {"month": "2025-12", "kwh": 40}
    assert january["year"] == 120  # January is already in the list: the open figure is not added twice

    assert export_totals([], date(2026, 3, 1), None) == {"last_month": None, "year": 0, "year_months": []}


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok", name)
    print()
    print("Итого: ВСЁ OK")
