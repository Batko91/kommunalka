"""ОСВ (оборотно-сальдовая ведомость) по месяцам — как на странице «ОСВ» кабинета.

Логика повторяет страницу кабинета (компонент OCB в JS, разобран 05.12.2026):
- сальдо сайт показывает с обратным знаком: «+» = на счету есть деньги (кредитор);
- статус: saldo_out > 0 → дебитор (долг), saldo_out < −20 000 → кредитор, иначе «мало средств»;
- шкалы: группы из gas-consume-rate-group-tariff-amount (сезон is_winter, цена tariff_amount,
  границы consume_start–consume_end), строки расчёта из gas-consume-rate с той же ценой и сезоном
  (gas_consume м³ × tariff_amount = accural_amount — опечатка в API);
  первая группа сезона — «Социальная норма», остальные — «Сверх нормы»; цена 380 — «Старый тариф»;
- «Расход газа» в заголовке = сумма gas_consume строк расчёта.
Чистый stdlib — тестируется без Home Assistant.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from .parsing import _num

from ..core.periods import MONTHS_RU, prev_month  # noqa: F401

OLD_TARIFF = 380
FEW_FUND_LIMIT = 20_000

# поля строки m-accounts, которые нужны ОСВ и статистике (остальное в кэш не кладём)
ROW_FIELDS = (
    "id", "ac_month", "ac_year", "saldo_in", "saldo_out",
    "accrual_total", "accrual_pok", "accrual_standard", "accrual_act", "accrual_fine",
    "repayment_total", "repayment_munis", "repayment_online", "repayment_ticket",
    "repayment_transfer", "repayment_act",
    "gas_consume_meter", "gas_consume_standart",
)
_RATE_FIELDS = ("ac_month", "ac_year", "gas_consume", "tariff_amount", "accural_amount", "is_winter")
_GROUP_FIELDS = ("tariff_amount", "is_winter", "consume_start", "consume_end")
_MONEY = (
    "accrual_total", "accrual_pok", "accrual_standard", "accrual_act", "accrual_fine",
    "repayment_total", "repayment_munis", "repayment_online", "repayment_ticket",
    "repayment_transfer", "repayment_act",
)


def period_key(year: int, month: int) -> str:
    return f"{int(year):04d}-{int(month):02d}"


def row_period(row: Any) -> tuple[int, int] | None:
    if not isinstance(row, dict):
        return None
    y, m = _num(row.get("ac_year")), _num(row.get("ac_month"))
    if y is None or m is None or not 1 <= int(m) <= 12:
        return None
    return int(y), int(m)


def recent_keys(today: date, count: int = 2) -> set[str]:
    """Ключи текущего и предыдущих месяцев — их ОСВ ещё может меняться."""
    y, m = today.year, today.month
    keys = set()
    for _ in range(count):
        keys.add(period_key(y, m))
        y, m = prev_month(y, m)
    return keys


def as_list(data: Any) -> list[dict[str, Any]]:
    """Ответ API → список словарей (бывает список или {"rows": [...]})."""
    if isinstance(data, dict):
        data = data.get("rows")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _pick(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {k: row.get(k) for k in fields if row.get(k) is not None}


def slim_row(row: dict[str, Any]) -> dict[str, Any]:
    return _pick(row, ROW_FIELDS)


def slim_list(rows: Any, fields: tuple[str, ...]) -> list[dict[str, Any]]:
    return [_pick(r, fields) for r in as_list(rows)]


def slim_rates(rows: Any) -> list[dict[str, Any]]:
    return slim_list(rows, _RATE_FIELDS)


def slim_groups(rows: Any) -> list[dict[str, Any]]:
    return slim_list(rows, _GROUP_FIELDS)


def site_sign(v: Any) -> float:
    """Сальдо как на сайте: с обратным знаком, пусто = 0."""
    n = _num(v)
    return 0.0 if n is None else (-n or 0.0)


def balance_status(saldo_out: Any) -> str | None:
    n = _num(saldo_out)
    if n is None:
        return None
    if n > 0:
        return "Дебитор"
    if n < -FEW_FUND_LIMIT:
        return "Кредитор"
    return "Мало средств"


def _winter(row: dict[str, Any]) -> bool:
    return _num(row.get("is_winter")) == 1


def _int_or_none(v: Any) -> int | float | None:
    n = _num(v)
    if n is None:
        return None
    return int(n) if n == int(n) else n


def scales(rates: Any, groups: Any) -> list[dict[str, Any]]:
    """Разбивка начисления по шкалам тарифа, в порядке и с подписями сайта."""
    rate_rows = as_list(rates)
    by_season: dict[bool, list[dict[str, Any]]] = {}
    for g in as_list(groups):
        winter = _winter(g)
        price = _num(g.get("tariff_amount"))
        index = len(by_season.get(winter, []))
        if price == OLD_TARIFF:
            label = "Старый тариф"
        elif index == 0:
            label = "Социальная норма"
        else:
            label = "Сверх нормы"
        rows = [
            {
                "period": f"{int(_num(r.get('ac_month')) or 0):02d}.{int(_num(r.get('ac_year')) or 0)}",
                "m3": _num(r.get("gas_consume")) or 0.0,
                "price": _num(r.get("tariff_amount")) or 0.0,
                "sum": _num(r.get("accural_amount")) or 0.0,
            }
            for r in rate_rows
            if _num(r.get("tariff_amount")) == price and _winter(r) == winter
        ]
        by_season.setdefault(winter, []).append(
            {
                "season": "winter" if winter else "summer",
                "label": label,
                "level": index + 1,
                "from": _int_or_none(g.get("consume_start")),
                "to": _int_or_none(g.get("consume_end")),
                "price": price or 0.0,
                "old": price == OLD_TARIFF,
                "rows": rows,
            }
        )
    return [s for season in by_season.values() for s in season]


def build_month(row: dict[str, Any], rates: Any = None, groups: Any = None) -> dict[str, Any] | None:
    """Одна страница ОСВ за месяц (строка m-accounts + расчёт по шкалам)."""
    period = row_period(row)
    if period is None:
        return None
    year, month = period
    rate_rows = as_list(rates)
    if rate_rows:
        gas = sum(_num(r.get("gas_consume")) or 0.0 for r in rate_rows)
    else:
        gas = _num(row.get("gas_consume_meter"))
        if gas is None:
            gas = _num(row.get("gas_consume_standart")) or 0.0
    out: dict[str, Any] = {
        "period": period_key(year, month),
        "year": year,
        "month": month,
        "month_name": MONTHS_RU[month - 1],
        "saldo_in": site_sign(row.get("saldo_in")),
        "saldo_out": site_sign(row.get("saldo_out")),
        "status": balance_status(row.get("saldo_out")),
        "gas": gas,
        "scales": scales(rate_rows, groups),
    }
    for key in _MONEY:
        out[key] = _num(row.get(key)) or 0.0
    return out
