"""Сбор истории веб-кабинета в точки для длинной статистики HA.

Чистый stdlib — тестируется без Home Assistant.
Источники (подтверждены живьём 05.12.2026):
- платежи: payment-rp (amount, transaction_time/created_date),
  payment-munis (summa, created_date/doc_d), payment-ticket, payment-transfer;
- помесячная ОСВ (whale/m-accounts, по месяцам): gas_consume_meter (m3),
  accrual_total (начислено), repayment_total (оплачено), ac_month/ac_year.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from .parsing import _TASHKENT, _num, dig_num, parse_dt

_AMOUNT_KEYS = ("amount", "summa", "sum", "pay_amount", "payment_amount")
_DATE_KEYS = ("transaction_time", "created_date", "doc_d", "pay_date", "payment_date", "date")


def _payment_amount(row: dict[str, Any]) -> float | None:
    return dig_num(row, *_AMOUNT_KEYS)


def _payment_moment(row: dict[str, Any]) -> datetime | None:
    """Момент платежа по ташкентскому времени (epoch приходит в UTC — переводим)."""
    for key in _DATE_KEYS:
        dt = parse_dt(row.get(key))
        if dt is not None:
            return dt.astimezone(_TASHKENT)
    return None


def _payment_date(row: dict[str, Any]) -> date | None:
    moment = _payment_moment(row)
    return moment.date() if moment is not None else None


def daily_payments(rows: list[dict[str, Any]]) -> list[tuple[date, float]]:
    """Суммы платежей по дням (из всех каналов), по возрастанию даты.

    Пропускаем отменённые/удалённые (deleted) и неуспешные, если поле есть.
    """
    by_day: dict[date, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("deleted") in (True, 1, "1", "true"):
            continue
        amount = _payment_amount(row)
        day = _payment_date(row)
        if amount is None or day is None or amount == 0:
            continue
        by_day[day] = by_day.get(day, 0.0) + amount
    return sorted(by_day.items())


def _month_start(row: dict[str, Any]) -> date | None:
    month = _num(row.get("ac_month"))
    year = _num(row.get("ac_year"))
    if month is None or year is None:
        return None
    try:
        return date(int(year), int(month), 1)
    except ValueError:
        return None


def monthly_series(
    m_rows: list[dict[str, Any]], field: str, *alt: str
) -> list[tuple[date, float]]:
    """Помесячный ряд (1-е число месяца → значение) по возрастанию даты.

    Схлопывает дубликаты месяцев (берёт последнее значение) и пропускает пустые.
    """
    by_month: dict[date, float] = {}
    for row in m_rows:
        if not isinstance(row, dict):
            continue
        start = _month_start(row)
        if start is None:
            continue
        value = dig_num(row, field, *alt)
        if value is None:
            continue
        by_month[start] = value
    return sorted(by_month.items())


def monthly_consumption(m_rows: list[dict[str, Any]]) -> list[tuple[date, float]]:
    return monthly_series(m_rows, "gas_consume_meter", "gas_consume_standart")


def monthly_accruals(m_rows: list[dict[str, Any]]) -> list[tuple[date, float]]:
    return monthly_series(m_rows, "accrual_total")


def daily_consumption(
    readings: list[dict[str, Any]], monthly: list[tuple[date, float]]
) -> list[tuple[date, float]]:
    """Суточный расход (м³) по показаниям счётчика; итог каждого месяца = расходу ОСВ.

    readings — [{date ISO, consume м³}] (суточный gas_consume кабинета). Если в месяце
    показаний меньше, чем расход ОСВ (дни без показаний, месяцы до счётчика), остаток
    кладём на 1-е число месяца — так месячные итоги в «Энергии» совпадают с ОСВ.
    """
    by_day: dict[date, float] = {}
    for p in readings:
        consume = p.get("consume")
        if consume is None or not p.get("date"):
            continue
        by_day[date.fromisoformat(p["date"])] = float(consume)
    month_sum: dict[date, float] = {}
    for day, value in by_day.items():
        key = day.replace(day=1)
        month_sum[key] = month_sum.get(key, 0.0) + value
    for month, value in monthly:
        rest = round(value - month_sum.get(month, 0.0), 3)
        if rest > 0.5:
            by_day[month] = by_day.get(month, 0.0) + rest
    return sorted(by_day.items())


def daily_spread(
    monthly: list[tuple[date, float]], daily: list[tuple[date, float]]
) -> list[tuple[date, float]]:
    """Месячные суммы (начисления) → по дням пропорционально суточному расходу.

    Сумма за месяц сохраняется. Месяц без расхода — целиком на 1-е число."""
    days_of: dict[date, list[tuple[date, float]]] = {}
    for day, value in daily:
        if value > 0:
            days_of.setdefault(day.replace(day=1), []).append((day, value))
    out: dict[date, float] = {}
    for month, total in monthly:
        if not total:
            continue
        days = days_of.get(month) or []
        used = sum(v for _, v in days)
        if used > 0:
            for day, value in days:
                out[day] = out.get(day, 0.0) + total * value / used
        else:
            out[month] = out.get(month, 0.0) + total
    return sorted(out.items())


# канал платежа: ключ EP_PAYMENTS → подпись; для онлайна берём имя партнёра (PAYNET и т. п.)
CHANNEL_NAMES = {1: "Перевод", 2: "Квитанция", 3: "Онлайн", 4: "MUNIS"}
CHANNEL_KEY = "_channel"


def payment_source(row: dict[str, Any]) -> str:
    partner = row.get("epay_partners_name")
    if isinstance(partner, str) and partner.strip():
        return partner.strip()
    return CHANNEL_NAMES.get(row.get(CHANNEL_KEY), "")


def payment_list(rows: list[dict[str, Any]], limit: int = 20) -> list[dict[str, Any]]:
    """Последние платежи (новые сверху), как таблица «Платежи» кабинета:
    дата (ташкентская), время ЧЧ:ММ (если известно), сумма, оператор. Без удалённых и нулевых."""
    items: list[tuple[datetime, float, str]] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("deleted") in (True, 1, "1", "true"):
            continue
        amount = _payment_amount(row)
        moment = _payment_moment(row)
        if amount is None or moment is None or amount == 0:
            continue
        items.append((moment, amount, payment_source(row)))
    items.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "date": m.date().isoformat(),
            "time": None if (m.hour, m.minute, m.second) == (0, 0, 0) else m.strftime("%H:%M"),
            "amount": round(a, 2),
            "source": s,
        }
        for m, a, s in items[:limit]
    ]


def year_table(
    consumption: list[tuple[date, float]],
    accruals: list[tuple[date, float]],
    paid: list[tuple[date, float]],
) -> dict[str, dict[str, Any]]:
    """Таблица месяц × год: {"2025": {"gas": [12], "accrued": [12], "paid": [12], "total": {...}}}.

    Пустой месяц — None; оплаты суммируются по месяцу.
    """
    years: dict[str, dict[str, Any]] = {}

    def cell(year: int) -> dict[str, Any]:
        return years.setdefault(
            str(year), {"gas": [None] * 12, "accrued": [None] * 12, "paid": [None] * 12}
        )

    for start, value in consumption:
        cell(start.year)["gas"][start.month - 1] = round(value, 3)
    for start, value in accruals:
        cell(start.year)["accrued"][start.month - 1] = round(value, 2)
    for day, value in paid:
        row = cell(day.year)["paid"]
        row[day.month - 1] = round((row[day.month - 1] or 0) + value, 2)
    for data in years.values():
        data["total"] = {
            key: (round(sum(v for v in data[key] if v is not None), 2)
                  if any(v is not None for v in data[key]) else None)
            for key in ("gas", "accrued", "paid")
        }
    return dict(sorted(years.items()))
