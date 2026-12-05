"""Сверка начислений: расход по ступеням × цены против суммы в ОСВ / счёте HET. Чистый stdlib.

Газ: строки шкал ОСВ (м³ и цена ступени) против начисленного по ним (`sum`).
Свет: кВт·ч счёта по границам ступеней × цены против итога счёта `totalSum`.
Единицы HET: энергия в Вт·ч, деньги в тийинах. Расхождение больше 1 % — повод проверить счёт.
"""
from __future__ import annotations

from typing import Any

THRESHOLD_PCT = 1.0
WH_PER_KWH = 1000
TIYIN_PER_SUM = 100


def compare(period: str, expected: float, billed: float, threshold: float = THRESHOLD_PCT) -> dict[str, Any] | None:
    if expected <= 0 and billed <= 0:
        return None
    base = expected if expected > 0 else billed
    diff = billed - expected
    pct = round(100 * diff / base, 2)
    return {
        "period": period,
        "expected": round(expected, 2),
        "billed": round(billed, 2),
        "diff": round(diff, 2),
        "percent": pct,
        "ok": abs(pct) <= threshold,
    }


def gas_month(osv_month: dict[str, Any], threshold: float = THRESHOLD_PCT) -> dict[str, Any] | None:
    """osv_month — результат gas.osv.build_month (ключи period, scales[].rows[m3, price, sum])."""
    rows = [r for s in osv_month.get("scales") or [] for r in s.get("rows") or []]
    if not rows:
        return None
    expected = sum((r.get("m3") or 0.0) * (r.get("price") or 0.0) for r in rows)
    billed = sum(r.get("sum") or 0.0 for r in rows)
    return compare(osv_month.get("period", ""), expected, billed, threshold)


def _steps(month: dict[str, Any]) -> list[dict[str, Any]]:
    return (
        month.get("newMonthlyTariffAndSpendedKwhs")
        or month.get("oldMonthlyTariffAndSpendedKwhs")
        or month.get("monthlyTariffAndSpendedKwhs")
        or []
    )


def power_month(month: dict[str, Any], threshold: float = THRESHOLD_PCT) -> dict[str, Any] | None:
    """month — строка get-monthly-consumption-by-tariff-new: кВт·ч месяца (totalCalcKwh), разложенные
    по границам ступеней (startKwh/endKwh) × цены, против итога totalSum."""
    steps = [s for s in _steps(month) if s.get("tarifPrice") is not None]
    if not steps or month.get("totalSum") is None or month.get("totalCalcKwh") is None:
        return None
    kwh = month["totalCalcKwh"] / WH_PER_KWH
    expected = 0.0
    for s in sorted(steps, key=lambda s: s.get("startKwh") or 0):
        start = (s.get("startKwh") or 0) / WH_PER_KWH
        end = None if s.get("endKwh") is None else s["endKwh"] / WH_PER_KWH
        part = max(0.0, (kwh if end is None else min(kwh, end)) - start)
        expected += part * s["tarifPrice"] / TIYIN_PER_SUM
    billed = month["totalSum"] / TIYIN_PER_SUM
    return compare(str(month.get("period", ""))[:7], expected, billed, threshold)


def summary(results: list[dict[str, Any] | None]) -> dict[str, Any]:
    """Итог по всем месяцам: сколько сверено, сколько расходится, последний месяц."""
    done = [r for r in results if r]
    bad = [r for r in done if not r["ok"]]
    return {
        "checked": len(done),
        "mismatched": len(bad),
        "last": done[-1] if done else None,
        "mismatches": bad[-12:],
    }
