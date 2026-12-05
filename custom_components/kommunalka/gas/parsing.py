"""Разбор ответов веб-кабинета (whale) в значения сенсоров.

Имена полей подтверждены на живом ответе 05.12.2026 (см. re/dyn/cabinet_contract.md):
- whale/customers rows[0]: saldo_out, last_pay_amount, last_pay_date,
  last_readings_value, last_readings_date, accrual_total, repayment_total, code
- whale/m-accounts rows[0] (текущий месяц): accrual_total, repayment_total,
  gas_consume_meter, saldo_in, saldo_out
- whale/meters rows[0]: last_readings_value, last_readings_date
Чистый stdlib — тестируется без Home Assistant.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

# даты приходят локальные (Ташкент, UTC+5) без TZ; помечаем явно, иначе HA сместит
_TASHKENT = timezone(timedelta(hours=5))


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(str(v).replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return None


def dig_num(obj: Any, *keys: str) -> float | None:
    if not isinstance(obj, dict):
        return None
    for key in keys:
        if key in obj:
            n = _num(obj[key])
            if n is not None:
                return n
    return None


def dig_str(obj: Any, *keys: str) -> str | None:
    if not isinstance(obj, dict):
        return None
    for key in keys:
        val = obj.get(key)
        if val not in (None, ""):
            return str(val)
    return None


_DT_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y",
)


def parse_dt(v: Any) -> datetime | None:
    """Дата из кабинета: epoch (с/мс), ISO, 'ГГГГ-ММ-ДД ЧЧ:ММ:СС', 'ДД.ММ.ГГГГ ...'."""
    if v is None or v == "" or isinstance(v, bool):
        return None
    # epoch: число или строка из цифр (мс, если > 1e11)
    n = _num(v) if not isinstance(v, str) or v.strip().lstrip("-").isdigit() else None
    if n is not None and abs(n) >= 1e9:
        secs = n / 1000 if abs(n) > 1e11 else n
        try:
            return datetime.fromtimestamp(secs, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    s = str(v).strip()
    dt: datetime | None = None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        # отрезать доли секунды и хвост таймзоны вида +0500
        core = s.split(".")[0] if s[:4].isdigit() else s
        for fmt in _DT_FORMATS:
            try:
                dt = datetime.strptime(core, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_TASHKENT)
    return dt


def _customer(data: dict[str, Any]) -> dict[str, Any] | None:
    c = data.get("customer")
    return c if isinstance(c, dict) else None


def _m_account(data: dict[str, Any]) -> dict[str, Any] | None:
    m = data.get("m_account")
    return m if isinstance(m, dict) else None


def _meter(data: dict[str, Any]) -> dict[str, Any] | None:
    meters = data.get("meters") or []
    if isinstance(meters, list) and meters and isinstance(meters[0], dict):
        return meters[0]
    return None


# --- извлекатели ---

def balance(data: dict[str, Any]) -> float | None:
    """Баланс как на сайте: −saldo_out («+» = на счету есть деньги, «−» = долг)."""
    v = dig_num(_customer(data), "saldo_out")
    return None if v is None else (-v or 0.0)


def balance_attrs(data: dict[str, Any]) -> dict[str, Any]:
    """Статус как на сайте: Кредитор / Дебитор / Мало средств."""
    from .osv import balance_status  # osv импортирует parsing — без цикла на уровне модуля

    return {"status": balance_status(dig_num(_customer(data), "saldo_out"))}


def last_payment(data: dict[str, Any]) -> float | None:
    return dig_num(_customer(data), "last_pay_amount")


def last_payment_date(data: dict[str, Any]) -> datetime | None:
    return parse_dt(dig_str(_customer(data), "last_pay_date"))


def accrued_this_month(data: dict[str, Any]) -> float | None:
    return dig_num(_m_account(data), "accrual_total")


def paid_this_month(data: dict[str, Any]) -> float | None:
    return dig_num(_m_account(data), "repayment_total")


def used_gas_this_month(data: dict[str, Any]) -> float | None:
    v = dig_num(_m_account(data), "gas_consume_meter")
    if v is None:
        v = dig_num(_m_account(data), "gas_consume_standart")
    return v


def meter_reading(data: dict[str, Any]) -> float | None:
    v = dig_num(_meter(data), "last_readings_value")
    if v is None:
        v = dig_num(_customer(data), "last_readings_value")
    return v


def meter_last_check(data: dict[str, Any]) -> datetime | None:
    s = dig_str(_meter(data), "last_readings_date") or dig_str(
        _customer(data), "last_readings_date"
    )
    return parse_dt(s)


def account_number(data: dict[str, Any]) -> str | None:
    return dig_str(_customer(data), "code")


# поля текущего месяца ОСВ, которые показываем атрибутами «Начислено за месяц»
MONTH_DETAIL_FIELDS = (
    "saldo_in",            # сальдо на начало месяца
    "accrual_pok",         # начислено по показаниям
    "accrual_standard",    # начислено по норме
    "accrual_fine",        # пеня
    "accrual_act",         # по актам
    "repayment_online",    # оплачено онлайн
    "repayment_munis",     # оплачено через MUNIS
    "repayment_transfer",  # переводом
    "repayment_ticket",    # по квитанции
    "repayment_act",       # по актам
    "gas_consume_standart",  # расход по норме, м³
    "meter_rate",
)


def month_details(data: dict[str, Any]) -> dict[str, float]:
    m = _m_account(data) or {}
    out: dict[str, float] = {}
    for key in MONTH_DETAIL_FIELDS:
        n = dig_num(m, key)
        if n is not None:
            out[key] = n
    return out
