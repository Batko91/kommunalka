"""Pure helpers for HET.uz history: daily consumption, tiered cost, month and payment summaries.

No Home Assistant imports here, so the logic can be checked offline.
API units: energy in Wh (kWh * 1000), money in tiyin (sum * 100).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import groupby
from typing import Any

WH_PER_KWH = 1000
TIYIN_PER_SUM = 100


@dataclass(frozen=True)
class Tier:
    """One tariff step: price per kWh for the part of the month's total between start and end."""

    price: float
    start: float
    end: float | None


@dataclass(frozen=True)
class Day:
    """Consumption (kWh) and cost (sum) of one calendar day."""

    day: date
    kwh: float
    cost: float = 0.0


def parse_date(value: str) -> date:
    """Date from an API value such as '2026-12-04' or '2026-12-04T07:12:15'."""
    return date.fromisoformat(value[:10])


def month_start(day: date) -> date:
    return day.replace(day=1)


def month_tiers(month: dict[str, Any]) -> list[Tier]:
    """Tariff steps of one month from get-monthly-consumption-by-tariff-new."""
    raw = (
        month.get("newMonthlyTariffAndSpendedKwhs")
        or month.get("oldMonthlyTariffAndSpendedKwhs")
        or month.get("monthlyTariffAndSpendedKwhs")
        or []
    )
    tiers = []
    for item in raw:
        if item.get("tarifPrice") is None:
            continue
        end = item.get("endKwh")
        tiers.append(
            Tier(
                price=item["tarifPrice"] / TIYIN_PER_SUM,
                start=(item.get("startKwh") or 0) / WH_PER_KWH,
                end=None if end is None else end / WH_PER_KWH,
            )
        )
    return sorted(tiers, key=lambda tier: tier.start)


def tier_price(tiers: list[Tier], month_kwh: float) -> float | None:
    """Price of the step that the month's running total has reached."""
    if not tiers:
        return None
    for tier in tiers:
        if tier.end is None or month_kwh < tier.end:
            return tier.price
    return tiers[-1].price


def tiered_cost(before: float, kwh: float, tiers: list[Tier]) -> float:
    """Cost of kwh consumed after `before` kWh this month, each kWh at the step it falls into."""
    if not tiers or kwh <= 0:
        return 0.0
    cost = 0.0
    position = before
    left = kwh
    for index, tier in enumerate(tiers):
        last = index == len(tiers) - 1
        end = float("inf") if last or tier.end is None else tier.end
        if position >= end:
            continue
        take = min(left, end - position)
        cost += take * tier.price
        position += take
        left -= take
        if left <= 1e-9:
            break
    return cost


def _daily(readings: Iterable[dict[str, Any]], field: str) -> list[Day]:
    """Daily kWh from one cumulative register of reading-histories (Wh, value at the start of the date).

    A gap of several days is spread evenly over them. A meter change or a falling
    reading gives 0 for that span, because the real amount is unknown.
    """
    by_date: dict[date, dict[str, Any]] = {}
    for reading in readings:
        if reading.get(field) is None or not reading.get("readingDate"):
            continue
        day = parse_date(reading["readingDate"])
        kept = by_date.get(day)
        if kept is None or (reading.get("updatedAt") or "") > (kept.get("updatedAt") or ""):
            by_date[day] = reading
    dates = sorted(by_date)
    days: list[Day] = []
    for first, second in zip(dates, dates[1:]):
        older, newer = by_date[first], by_date[second]
        span = (second - first).days
        delta = (newer[field] - older[field]) / WH_PER_KWH
        if older.get("meterSerialNumber") != newer.get("meterSerialNumber") or delta < 0:
            delta = 0.0
        days.extend(Day(first + timedelta(days=offset), delta / span) for offset in range(span))
    return days


def daily_consumption(readings: Iterable[dict[str, Any]]) -> list[Day]:
    """Daily kWh taken from the grid (register A+, readingAPlus)."""
    return _daily(readings, "readingAPlus")


def daily_export(readings: Iterable[dict[str, Any]]) -> list[Day]:
    """Daily kWh given to the grid by solar panels (register A−, readingAMinus).

    Only two-way meters have it; rows without A− (a one-way meter) are skipped.
    """
    return _daily(readings, "readingAMinus")


def has_export(readings: Iterable[dict[str, Any]]) -> bool:
    """The account gives energy to the grid: a reading has the A− register or the hasMinus flag."""
    return any(r.get("hasMinus") is True or r.get("readingAMinus") is not None for r in readings)


def export_months(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Months from eco-monthly-consumption as {'month', 'taken_kwh', 'exported_kwh'}, oldest first.

    Unlike the other endpoints, these values are already kWh (the site shows them without dividing).
    """
    by_month: dict[str, dict[str, Any]] = {}
    for item in rows:
        if not item.get("period"):
            continue
        month = item["period"][:7]
        by_month[month] = {"month": month, "taken_kwh": item.get("kwh"), "exported_kwh": item.get("ecoKwh")}
    return [by_month[month] for month in sorted(by_month)]


def export_totals(
    months: list[dict[str, Any]], current: date, open_kwh: float | None
) -> dict[str, Any]:
    """Given to the grid: last closed month and this year (closed months + the open month).

    `current` is the start of the open billing month, `open_kwh` the cabinet's running figure
    for it (ecoCurrentMonthCalcKwh); it is not added when that month is already in the list.
    """
    this = current.strftime("%Y-%m")
    prev = (current.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    by_month = {m["month"]: m for m in months}
    last = by_month.get(prev)
    year_months = [m for m in months if m["month"].startswith(f"{current.year}-")]
    total = sum(m["exported_kwh"] or 0 for m in year_months)
    if this not in by_month and open_kwh is not None:
        total += open_kwh
    return {
        "last_month": None if last is None else {"month": prev, "kwh": last["exported_kwh"]},
        "year": round(total, 3),
        "year_months": year_months,
    }


def price_days(
    days: list[Day],
    months: Iterable[dict[str, Any]],
) -> list[Day]:
    """Give each day its cost from the tariff steps of its own month.

    Months without their own steps (the current one) use the latest earlier steps.
    A closed month fully covered by readings gets its official charge instead, spread over
    its days in proportion to their kWh, so monthly cost in HA equals the bill. The bill
    differs from the meter on purpose: HET.uz bills reading(last day) - reading(1st) plus
    a fixed norm (20 kWh until March 2026, then 6 kWh), and months without readings in
    2023-2025 were billed by norm.
    """
    tiers_by_month: dict[date, list[Tier]] = {}
    bills: dict[date, tuple[float, float]] = {}
    for month in months:
        start = month_start(parse_date(month["period"]))
        tiers = month_tiers(month)
        if tiers:
            tiers_by_month[start] = tiers
        if month.get("totalSum") is not None and month.get("totalCalcKwh") is not None:
            bills[start] = (month["totalCalcKwh"] / WH_PER_KWH, month["totalSum"] / TIYIN_PER_SUM)
    known = sorted(tiers_by_month)

    def tiers_for(start: date) -> list[Tier]:
        if start in tiers_by_month:
            return tiers_by_month[start]
        earlier = [month for month in known if month < start]
        if earlier:
            return tiers_by_month[earlier[-1]]
        return tiers_by_month[known[0]] if known else []

    priced: list[Day] = []
    for start, group in groupby(days, key=lambda item: month_start(item.day)):
        month_days = list(group)
        tiers = tiers_for(start)
        running = 0.0
        costs = []
        for item in month_days:
            costs.append(tiered_cost(running, item.kwh, tiers))
            running += item.kwh
        full_month = month_days[0].day == start and (month_days[-1].day + timedelta(days=1)).day == 1
        bill = bills.get(start)
        if full_month and bill is not None:
            if running > 0:
                costs = [bill[1] * item.kwh / running for item in month_days]
            else:
                costs = [bill[1] / len(month_days)] * len(month_days)
        priced.extend(Day(item.day, item.kwh, cost) for item, cost in zip(month_days, costs))
    return priced


def month_summaries(months: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Closed months as {'month', 'kwh', 'sum'} for sensor attributes."""
    out = []
    for month in sorted(months, key=lambda item: item["period"]):
        out.append(
            {
                "month": month["period"][:7],
                "kwh": round((month.get("totalCalcKwh") or 0) / WH_PER_KWH, 3),
                "sum": round((month.get("totalSum") or 0) / TIYIN_PER_SUM, 2),
            }
        )
    return out


def payment_rows(payments: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Payments as {'date', 'amount', 'source', 'purpose'}, newest first."""
    rows = []
    for payment in payments:
        if not payment.get("paymentDate") or payment.get("paymentAmount") is None:
            continue
        rows.append(
            {
                "date": payment["paymentDate"][:10],
                "amount": payment["paymentAmount"] / TIYIN_PER_SUM,
                "source": (payment.get("paymentType") or {}).get("name"),
                "purpose": (payment.get("householdPaymentPurpose") or {}).get("name"),
            }
        )
    return sorted(rows, key=lambda row: row["date"], reverse=True)


def year_back(day: date) -> date:
    """The same calendar date a year earlier (29 February becomes 28 February)."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def daily_payments(payments: Iterable[dict[str, Any]]) -> dict[date, float]:
    """Paid sum per payment date, oldest first."""
    out: dict[date, float] = {}
    for row in payment_rows(payments):
        day = parse_date(row["date"])
        out[day] = out.get(day, 0.0) + row["amount"]
    return dict(sorted(out.items()))


def month_bills(
    months: Iterable[dict[str, Any]],
    open_month: dict[str, Any] | None = None,
) -> dict[date, tuple[float, float]]:
    """Billed (kWh, sum) by month start, oldest first.

    `open_month` = {"period", "kwh", "sum"}: the cabinet's running figures for the month
    that has no bill yet; ignored once that month is billed.
    """
    bills: dict[date, tuple[float, float]] = {}
    for month in months:
        if month.get("totalCalcKwh") is None or month.get("totalSum") is None:
            continue
        start = month_start(parse_date(month["period"]))
        bills[start] = (month["totalCalcKwh"] / WH_PER_KWH, month["totalSum"] / TIYIN_PER_SUM)
    if open_month and open_month.get("kwh") is not None:
        start = month_start(parse_date(open_month["period"]))
        bills.setdefault(start, (open_month["kwh"], open_month.get("sum") or 0.0))
    return dict(sorted(bills.items()))


SERIES_DIGITS = {"kwh": 1, "sum": 0, "meter_kwh": 1, "paid": 0}


def year_table(
    bills: dict[date, tuple[float, float]],
    days: Iterable[Day],
    payments_by_day: dict[date, float],
) -> dict[str, dict[str, Any]]:
    """Twelve values per year and series, so years can be put side by side.

    {"2025": {"kwh": [12], "sum": [12], "meter_kwh": [12], "paid": [12], "total": {...}}}
    kwh and sum are the bills, meter_kwh comes from daily readings, paid from payments.
    None marks a month without data.
    """
    table: dict[int, dict[str, list[float | None]]] = {}

    def put(day: date, name: str, value: float) -> None:
        row = table.setdefault(day.year, {key: [None] * 12 for key in SERIES_DIGITS})
        old = row[name][day.month - 1]
        row[name][day.month - 1] = value if old is None else old + value

    for start, (kwh, money) in bills.items():
        put(start, "kwh", kwh)
        put(start, "sum", money)
    for item in days:
        put(item.day, "meter_kwh", item.kwh)
    for day, amount in payments_by_day.items():
        put(day, "paid", amount)

    out: dict[str, dict[str, Any]] = {}
    for year in sorted(table):
        row = table[year]
        entry: dict[str, Any] = {
            key: [None if v is None else round(v, SERIES_DIGITS[key]) for v in values]
            for key, values in row.items()
        }
        entry["total"] = {
            key: round(sum(v for v in values if v is not None), SERIES_DIGITS[key])
            for key, values in row.items()
        }
        out[str(year)] = entry
    return out


def _period_totals(by_day: dict[date, Day], start: date, end: date) -> tuple[float, float] | None:
    """kWh and cost from start to end inclusive; None when any day is missing."""
    kwh = cost = 0.0
    day = start
    while day <= end:
        item = by_day.get(day)
        if item is None:
            return None
        kwh += item.kwh
        cost += item.cost
        day += timedelta(days=1)
    return kwh, cost


def compare_with_last_year(days: list[Day]) -> dict[str, dict[str, Any]]:
    """This month and this year up to the last day with data, against the same dates a year earlier."""
    if not days:
        return {}
    by_day = {item.day: item for item in days}
    last = days[-1].day
    out: dict[str, dict[str, Any]] = {}
    for name, start in (("month", last.replace(day=1)), ("year", last.replace(month=1, day=1))):
        now = _period_totals(by_day, start, last)
        prev = _period_totals(by_day, year_back(start), year_back(last))
        change = None
        if now and prev and prev[0] > 0:
            change = round((now[0] - prev[0]) / prev[0] * 100, 1)
        out[name] = {
            "from": start.isoformat(),
            "to": last.isoformat(),
            "kwh": None if now is None else round(now[0], 1),
            "cost": None if now is None else round(now[1]),
            "prev_from": year_back(start).isoformat(),
            "prev_to": year_back(last).isoformat(),
            "prev_kwh": None if prev is None else round(prev[0], 1),
            "prev_cost": None if prev is None else round(prev[1]),
            "change_pct": change,
        }
    return out


def month_rows(months: list[dict[str, Any]], paid_daily: list[tuple[date, float]]) -> list[dict[str, Any]]:
    """Bills by month for the AI digest: kWh, accrued and paid sums, oldest first."""
    paid: dict[str, float] = {}
    for day, amount in paid_daily:
        key = day.strftime("%Y-%m")
        paid[key] = paid.get(key, 0.0) + amount
    out = []
    for m in months:
        period = str(m.get("period") or "")[:7]
        if len(period) != 7:
            continue
        kwh, total = m.get("totalCalcKwh"), m.get("totalSum")
        out.append({
            "month": period,
            "units": None if kwh is None else round(kwh / WH_PER_KWH, 1),
            "accrued": None if total is None else round(total / TIYIN_PER_SUM, 2),
            "paid": round(paid[period], 2) if period in paid else None,
        })
    return sorted(out, key=lambda r: r["month"])
