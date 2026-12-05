"""Разбор ответов кабинета воды (cabinet.uzsuv.uz). Чистый stdlib — проверяется офлайн.

Сверено 05.12.2026 по кабинету владельца (без значений):
- суммы в тийинах (÷100), кроме тарифа `rtpl_sum` и последнего платежа `lpsum` — они в сумах;
- сальдо месяца: out_sld = in_sld + chrg − pay + corr, out_sld < 0 — переплата;
- баланс профиля `sld_sum` ≥ 0, знак — в `sld_sst` (CREDET — переплата, DEBET — долг);
- начисление месяца (CHRG_DTL): строка «По водомеру», im3 — начисленные м³, isum = im3 × тариф;
- период prd_id = ГГММ (2612 → декабрь 2026);
- показания (RATE_HST) идут цепочками: «Снятие счетчика» закрывает старый счётчик,
  «Установка счетчика» открывает новый, «Отменено» не в счёт.

Знак баланса у «Коммуналки» везде один: + = переплата. Паспорт, ИНН, ФИО, телефон, адрес и
кадастр из профиля сюда не попадают.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from .const import (
    CHARGE_PROGRAM,
    MAX_JUMP_M3,
    REMIND_FROM_DAY,
    STATUS_CANCELLED,
    STATUS_INSTALL,
    STATUS_REGULAR,
    STATUS_REMOVE,
    TIYIN,
)

KIND = {
    STATUS_REGULAR: "regular",
    STATUS_INSTALL: "install",
    STATUS_REMOVE: "remove",
    STATUS_CANCELLED: "cancelled",
}


def _num(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def money(tiyin: Any) -> float | None:
    """Тийины → сумы."""
    v = _num(tiyin)
    return None if v is None else round(v / TIYIN, 2)


def period_start(prd_id: Any) -> date | None:
    """2612 → 2026-12-01."""
    try:
        n = int(prd_id)
    except (TypeError, ValueError):
        return None
    year, month = 2000 + n // 100, n % 100
    return date(year, month, 1) if 1 <= month <= 12 and year >= 2000 else None


def parse_day(value: Any) -> date | None:
    """«2026-11-04», «2026-11-04T10:44:45», «04.11.2026» → дата."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    for fmt, size in (("%Y-%m-%d", 10), ("%d.%m.%Y", 10)):
        try:
            return datetime.strptime(text[:size], fmt).date()
        except ValueError:
            continue
    return None


def balance(profile: dict[str, Any]) -> float | None:
    """Баланс: + = переплата, − = долг."""
    amount = money(profile.get("sld_sum"))
    if amount is None:
        return None
    status = str(profile.get("sld_sst") or "").upper()
    if status.startswith("CRED"):
        return abs(amount)
    if status.startswith("DEB"):
        return -abs(amount)
    return None  # незнакомая пометка — лучше «неизвестно», чем неверный знак


def profile_public(profile: dict[str, Any]) -> dict[str, Any]:
    """Только то, что нужно сенсорам."""
    tariff = _num(profile.get("rtpl_sum"))
    last_payment = _num(profile.get("lpsum"))
    return {
        "balance": balance(profile),
        "balance_status": profile.get("sld_sst"),
        "tariff": tariff,
        "tariff_type": profile.get("rtpl_typ"),
        "current_period": period_start(profile.get("cprd")),
        "last_payment": None if last_payment is None else round(last_payment, 2),
        "last_payment_date": parse_day(profile.get("lpdt")),
        "last_payment_via": profile.get("lppt"),
        "has_meter": profile.get("cmd") == 2,
    }


def _m3(lines: list[dict[str, Any]] | None, program: str | None = None) -> float:
    return round(sum(_num(x.get("im3")) or 0.0 for x in lines or [] if program is None or x.get("prg") == program), 3)


def months(saldo: list[dict[str, Any]], details: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Помесячная таблица по возрастанию: сальдо, начислено, оплачено, м³ (с поправками), тариф."""
    out: list[dict[str, Any]] = []
    for row in saldo or []:
        start = period_start(row.get("prd_id"))
        if start is None:
            continue
        det = details.get(int(row["prd_id"]))
        m3 = m3_corr = tariff = None
        if det is not None:
            lines = det.get("chrg") or []
            m3 = _m3(lines)
            m3_corr = _m3(det.get("corr"))
            meter = next((x for x in lines if x.get("prg") == CHARGE_PROGRAM), None)
            if meter and _num(meter.get("im3")):
                tariff = round((_num(meter.get("isum")) or 0) / TIYIN / _num(meter.get("im3")), 2)
        closing, opening = money(row.get("out_sld")), money(row.get("in_sld"))
        out.append({
            "period": start.strftime("%Y-%m"),
            "start": start,
            "opening": None if opening is None else -opening,
            "charged": money(row.get("chrg")) or 0.0,
            "paid": money(row.get("pay")) or 0.0,
            "correction": money(row.get("corr")) or 0.0,
            "closing": None if closing is None else -closing,
            "m3": m3,
            "m3_correction": m3_corr,
            "m3_total": None if m3 is None else round(m3 + (m3_corr or 0.0), 3),
            "tariff": tariff,
        })
    out.sort(key=lambda m: m["start"])
    return out


def meters(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Счётчики из MTR_PRF."""
    out = []
    for m in profile.get("mtr") or []:
        out.append({
            "loc_id": m.get("loc_id"),
            "location": m.get("loc"),
            "serial": m.get("sn"),
            "model": m.get("mdl"),
            "diameter": m.get("dmtr"),
            "inspected": parse_day(m.get("sdt")),
            "inspect_until": parse_day(m.get("sto")),
            "status": m.get("mst"),
            "reading": _num(m.get("rt")),
            "irregular": bool(m.get("irrg")),
        })
    return out


def readings(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """История показаний по возрастанию даты. Сайт отдаёт новые первыми; в один день «Снятие»
    идёт раньше «Установки» — поэтому сначала разворачиваем, потом устойчиво сортируем."""
    out = []
    for r in reversed(rows or []):
        day = parse_day(r.get("dtt"))
        if day is None:
            continue
        status = r.get("stt") or ""
        out.append({"date": day, "value": _num(r.get("rt")), "status": status, "kind": KIND.get(status, "other")})
    out.sort(key=lambda r: r["date"])
    return out


def intervals(reads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Расход между соседними показаниями одного счётчика (смена счётчика рвёт цепочку)."""
    out: list[dict[str, Any]] = []
    prev: dict[str, Any] | None = None
    for r in reads:
        if r["kind"] == "cancelled" or r["value"] is None:
            continue
        if r["kind"] == "install":
            prev = r
            continue
        if prev is not None and r["value"] >= prev["value"]:
            days = (r["date"] - prev["date"]).days
            out.append({"from": prev["date"], "to": r["date"], "m3": round(r["value"] - prev["value"], 3),
                        "days": days})
        prev = None if r["kind"] == "remove" else r
    return out


def last_reading(reads: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Последнее действующее показание (снятый счётчик не в счёт)."""
    for r in reversed(reads):
        if r["kind"] in ("regular", "install", "other") and r["value"] is not None:
            return r
    return None


def check_reading(value: Any, last: float | None, *, force: bool = False,
                  max_jump: float = MAX_JUMP_M3) -> tuple[int | None, str | None]:
    """Показание перед отправкой: целые м³, не меньше прежнего, без подозрительного скачка.

    Возвращает (показание, None) или (None, код ошибки)."""
    v = _num(value)
    if v is None:
        return None, "not_number"
    if v < 0 or v != int(v):
        return None, "not_integer"
    n = int(v)
    if last is not None and n < last:
        return None, "less_than_last"
    if last is not None and n - last > max_jump and not force:
        return None, "too_big"
    return n, None


def reading_due(last_day: date | None, today: date, from_day: int = REMIND_FROM_DAY) -> bool:
    """Пора напомнить: с from_day числа, если в этом месяце показаний ещё не было."""
    if today.day < from_day:
        return False
    return last_day is None or (last_day.year, last_day.month) != (today.year, today.month)


def monthly_m3(rows: list[dict[str, Any]]) -> dict[tuple[int, int], float]:
    """{(год, месяц): м³} для прогноза."""
    return {(m["start"].year, m["start"].month): m["m3_total"] for m in rows if m.get("m3_total") is not None}


def month_rows(months: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Месяцы воды для ИИ-сводки: м³, начислено, оплачено; старые первыми."""
    rows = [m for m in months if m.get("start")]
    return [{"month": m["start"].strftime("%Y-%m"), "units": m.get("m3_total"),
             "accrued": m.get("charged"), "paid": m.get("paid")}
            for m in sorted(rows, key=lambda m: m["start"])]
