"""Офлайн-проверки power/history.py (перенос het_uz). Запуск: python -I tests/test_power_history.py"""

import pathlib
import sys
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _load  # noqa: E402,F401

from kommunalka.power.history import (  # noqa: E402
    Day,
    Tier,
    compare_with_last_year,
    daily_consumption,
    daily_payments,
    month_bills,
    year_back,
    year_table,
    month_tiers,
    payment_rows,
    price_days,
    tier_price,
    tiered_cost,
)

TIERS_2026 = [Tier(600, 0, 200), Tier(800, 200, 500), Tier(1000, 500, 1000)]
JAN_2026 = {
    "period": "2026-01-01",
    "totalCalcKwh": 884616,
    "totalSum": 74461600,
    "newMonthlyTariffAndSpendedKwhs": [
        {"tarifPrice": 60000, "startKwh": 0, "endKwh": 200000},
        {"tarifPrice": 80000, "startKwh": 200000, "endKwh": 500000},
        {"tarifPrice": 100000, "startKwh": 500000, "endKwh": 1000000},
    ],
}


def reading(day: date, wh: int, meter: str = "M1") -> dict:
    return {"readingDate": day.isoformat(), "readingAPlus": wh, "meterSerialNumber": meter, "updatedAt": day.isoformat() + "T07:00"}


def test_tiers_and_price() -> None:
    assert month_tiers(JAN_2026) == TIERS_2026
    assert tier_price(TIERS_2026, 98.991) == 600
    assert tier_price(TIERS_2026, 200) == 800
    assert tier_price(TIERS_2026, 1200) == 1000  # beyond the last step stays at the last price
    # December 2026 check from the cabinet: 98.991 kWh at the first step.
    assert round(tiered_cost(0, 98.991, [Tier(650, 0, 200)]), 2) == 64344.15
    # A day that crosses the 200 kWh step: 7.984 at 600 and 21.122 at 800.
    assert round(tiered_cost(192.016, 29.106, TIERS_2026), 3) == round(7.984 * 600 + 21.122 * 800, 3)
    # January bill: 200 * 600 + 300 * 800 + 384.616 * 1000 = 744 616 sum.
    assert round(tiered_cost(0, 884.616, TIERS_2026), 2) == 744616.0


def test_daily_consumption_gap_and_meter_change() -> None:
    d0 = date(2026, 1, 1)
    rows = [
        reading(d0, 1_000_000),
        reading(d0 + timedelta(days=1), 1_030_000),
        reading(d0 + timedelta(days=4), 1_120_000),  # 3-day gap: 90 kWh spread as 30/30/30
        reading(d0 + timedelta(days=5), 5_000, meter="M2"),  # new meter: unknown, 0
        reading(d0 + timedelta(days=6), 35_000, meter="M2"),
    ]
    days = daily_consumption(reversed(rows))  # API order is newest first
    assert [d.day.day for d in days] == [1, 2, 3, 4, 5, 6]
    assert [round(d.kwh, 3) for d in days] == [30, 30, 30, 30, 0, 30]


def test_closed_month_gets_the_bill_by_kwh_share() -> None:
    start = date(2026, 1, 1)
    # Meter says more than the bill (the bill uses its own rule); money must still equal the bill.
    days = [Day(start + timedelta(days=i), 30.0 if i % 2 else 20.0) for i in range(31)]
    priced = price_days(days, [JAN_2026])
    assert round(sum(d.cost for d in priced), 2) == 744616.0
    # Shares follow kWh: a 30 kWh day costs 1.5 times a 20 kWh day.
    assert round(priced[1].cost / priced[0].cost, 6) == 1.5


def test_closed_month_without_consumption_spreads_bill_evenly() -> None:
    start = date(2026, 1, 1)
    priced = price_days([Day(start + timedelta(days=i), 0.0) for i in range(31)], [JAN_2026])
    assert round(sum(d.cost for d in priced), 2) == 744616.0
    assert priced[0].cost == priced[-1].cost


def test_partial_month_keeps_tariff_cost() -> None:
    # History starts mid-month: the bill covers days we do not have, so no bill scaling.
    days = [Day(date(2026, 1, 20) + timedelta(days=i), 10.0) for i in range(12)]
    priced = price_days(days, [JAN_2026])
    assert round(sum(d.cost for d in priced), 2) == 120 * 600


def test_open_month_uses_latest_steps() -> None:
    december = [Day(date(2026, 12, 1), 33.0), Day(date(2026, 12, 2), 33.0)]
    priced = price_days(december, [JAN_2026])
    assert [round(d.cost, 2) for d in priced] == [19800.0, 19800.0]


def test_payment_rows() -> None:
    rows = payment_rows(
        [
            {"paymentDate": "2026-11-28", "paymentAmount": 10000000, "paymentType": {"name": "A"}},
            {"paymentDate": "2026-12-03", "paymentAmount": 5000050, "householdPaymentPurpose": {"name": "E"}},
        ]
    )
    assert rows[0] == {"date": "2026-12-03", "amount": 50000.5, "source": None, "purpose": "E"}
    assert rows[1]["amount"] == 100000.0


def test_year_back_leap_day() -> None:
    assert year_back(date(2024, 2, 29)) == date(2023, 2, 28)
    assert year_back(date(2026, 12, 3)) == date(2025, 12, 3)


def test_month_bills_open_month_only_until_billed() -> None:
    open_dec = {"period": "2026-12-01", "kwh": 98.991, "sum": 64344.15}
    bills = month_bills([JAN_2026], open_dec)
    assert list(bills) == [date(2026, 1, 1), date(2026, 12, 1)]
    assert bills[date(2026, 1, 1)] == (884.616, 744616.0)
    billed_dec = {"period": "2026-12-01", "totalCalcKwh": 990000, "totalSum": 70000000}
    assert month_bills([billed_dec], open_dec)[date(2026, 12, 1)] == (990.0, 700000.0)


def test_year_table_puts_years_side_by_side() -> None:
    bills = month_bills([JAN_2026, {"period": "2025-01-01", "totalCalcKwh": 600000, "totalSum": 36000000}])
    days = [Day(date(2025, 1, 30), 10.0), Day(date(2025, 1, 31), 12.5), Day(date(2026, 1, 1), 30.0)]
    paid = daily_payments(
        [
            {"paymentDate": "2026-01-05", "paymentAmount": 10000000},
            {"paymentDate": "2026-01-05", "paymentAmount": 5000000},
            {"paymentDate": "2025-03-02", "paymentAmount": 2000000},
        ]
    )
    table = year_table(bills, days, paid)
    assert list(table) == ["2025", "2026"]
    assert table["2025"]["kwh"][0] == 600.0 and table["2025"]["kwh"][1] is None
    assert table["2025"]["meter_kwh"][0] == 22.5
    assert table["2025"]["paid"][2] == 20000.0
    assert table["2026"]["sum"][0] == 744616.0
    assert table["2026"]["paid"][0] == 150000.0
    assert table["2026"]["total"] == {"kwh": 884.6, "sum": 744616.0, "meter_kwh": 30.0, "paid": 150000.0}


def test_compare_with_last_year() -> None:
    days = []
    day = date(2025, 1, 1)
    while day <= date(2026, 12, 3):
        kwh = 10.0 if day.year == 2025 else 12.0
        days.append(Day(day, kwh, kwh * 600))
        day += timedelta(days=1)
    result = compare_with_last_year(days)
    month = result["month"]
    assert (month["from"], month["to"], month["prev_from"], month["prev_to"]) == (
        "2026-12-01", "2026-12-03", "2025-12-01", "2025-12-03"
    )
    assert (month["kwh"], month["prev_kwh"], month["change_pct"]) == (36.0, 30.0, 20.0)
    assert result["year"]["prev_kwh"] == 337 * 10.0  # 1 Jan .. 3 Dec 2025
    # No data a year earlier: the comparison stays empty instead of showing zero.
    short = compare_with_last_year(days[-10:])
    assert short["month"]["prev_kwh"] is None and short["month"]["change_pct"] is None


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_"):
            func()
            print("ok", name)
    print()
    print("Итого: ВСЁ OK")
