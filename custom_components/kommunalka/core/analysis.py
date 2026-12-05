"""Сборка моделей и находок этапа 3 по снимку ресурса и погоде. Чистый stdlib (вызывается в executor).

Тяжёлое (подбор моделей по сезонам, прогон аномалий по всей истории) — раз в месяц, результат
хранится в кэше; лёгкое (прогноз месяца по погоде, доля отопления, свежие аномалии, сверка,
фон дома) — при каждой проверке.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import anomaly, baseload, degree_days as dd, reconcile, weather, weather_model as wm

RECENT_DAYS = 3  # аномалии и правила — только за последние дни (старое — в отчёте прогона)


def _last_day(daily: list[tuple[date, float]]) -> date | None:
    return max((d for d, _ in daily), default=None)


def _recent(events: list[dict[str, Any]], today: date, days: int = RECENT_DAYS) -> list[dict[str, Any]]:
    since = (today - timedelta(days=days)).isoformat()
    return [e for e in events if e["date"] >= since]


def gas(snap: dict[str, Any], temps: dict[date, float], fc_temps: dict[date, float],
        cache: dict[str, Any], today: date) -> dict[str, Any]:
    daily = sorted(snap.get("daily") or [])
    out: dict[str, Any] = {"cache": dict(cache or {})}
    if not daily or not temps:
        return out
    month = today.strftime("%Y-%m")
    norm = weather.normals(temps)
    last = _last_day(daily)
    c = out["cache"]
    if c.get("month") != month or not c.get("fit"):
        fit = dd.fit(dd.window(daily, last), temps)
        seasons = dd.fit_seasons(daily, temps)
        c.update(month=month, fit=fit, seasons=seasons)
        c["nac"] = dd.nac(fit, norm) if fit else None
        c["change"] = dd.change_without_weather(daily, temps, norm, last)
        # прогон аномалий по всей истории: ожидание по модели своего сезона
        expected = {}
        for d, _y in daily:
            m = seasons.get(dd.season_of(d)) or fit
            if m and d in temps:
                expected[d] = dd.predict(m, temps[d])
        c["backtest"] = anomaly.per_year(anomaly.gas_events(daily, expected))
        c["backtest_rules"] = anomaly.per_year(
            [{"date": d} for d in anomaly.zero_runs(daily, 2, temps, 5.0)]
        )
    fit = c.get("fit")
    if not fit:
        return out
    first = today.replace(day=1)
    out["weather_month"] = dd.month_by_weather(fit, daily, temps, fc_temps, norm, today)
    out["split_month"] = dd.split_heating(daily, fit, first, today)
    out["split_year"] = dd.split_heating(daily, fit, last - timedelta(days=364), last)
    # свежие аномалии: модель последних 365 дней, z по предыдущему году
    window = [(d, y) for d, y in daily if d >= last - timedelta(days=430)]
    expected = {d: y - r for d, y, r in dd.residuals(fit, window, temps)}
    found = anomaly.gas_events(window, expected, since=today - timedelta(days=RECENT_DAYS))
    out["anomalies"] = _recent(found, today)
    rules = []
    for d in anomaly.zero_runs(daily, 2, temps, 5.0):
        rules.append({"rule": "zero_cold", "date": d, "title": "нет расхода в мороз",
                      "message": f"{d}: второй день 0 м³ при температуре ниже 5 °C — котёл не работает "
                                 "или счётчик не передаёт данные."})
    for d in anomaly.zero_runs(daily, 3):
        rules.append({"rule": "frozen", "date": d, "title": "счётчик застыл",
                      "message": f"{d}: третий день показание не меняется (0 м³ в сутки)."})
    out["rule_events"] = _recent(rules, today, 7)
    closed = [reconcile.gas_month(m) for k, m in sorted((snap.get("osv_months") or {}).items()) if k < month]
    out["reconcile"] = reconcile.summary(closed)
    return out


def power(snap: dict[str, Any], temps: dict[date, float], cache: dict[str, Any], today: date) -> dict[str, Any]:
    daily = sorted(snap.get("daily") or [])
    out: dict[str, Any] = {"cache": dict(cache or {})}
    if not daily:
        return out
    month = today.strftime("%Y-%m")
    last = _last_day(daily)
    c = out["cache"]
    if c.get("month") != month:
        summer = [(d, y) for d, y in daily if d.month in (5, 6, 7, 8, 9) and d >= last - timedelta(days=730)]
        c.update(month=month, summer_fit=dd.fit(summer, temps, kind="cdd") if temps else None)
        c["backtest"] = anomaly.per_year(anomaly.power_records(daily))
    flat = anomaly.flat_days(daily)
    clean = [(d, y) for d, y in daily if d not in flat]
    out["baseload_w"] = baseload.baseload(clean, last)
    out["growth"] = baseload.growth(clean, last)
    out["anomalies"] = _recent(anomaly.power_records(daily, since=today - timedelta(days=RECENT_DAYS)), today)
    rules = []
    for d in anomaly.zero_runs(daily, 2):
        rules.append({"rule": "frozen", "date": d, "title": "счётчик застыл",
                      "message": f"{d}: второй день 0 кВт·ч — счётчик не передаёт показания."})
    for d in anomaly.missing_days(set(snap.get("reading_dates") or []), today, 7):
        rules.append({"rule": "missing", "date": d, "title": "пропущен день",
                      "message": f"За {d} нет показаний счётчика в кабинете."})
    out["rule_events"] = _recent(rules, today, 7)
    out["reconcile"] = reconcile.summary(
        [reconcile.power_month(m) for m in sorted(snap.get("months") or [], key=lambda m: str(m.get("period")))]
    )
    return out


FORECAST_MODEL_VERSION = 2  # поменялся подбор — кэш прошлой версии не берём


def forecast_model(utility: str, snap: dict[str, Any], temps: dict[date, float], cache: dict[str, Any] | None,
                   today: date, *, exclude: tuple[tuple[int, int], tuple[int, int]] | None = None) -> dict[str, Any]:
    """Модель «расход от температуры» для прогноза; подбирается раз в месяц (кэш {"month", "model"}).

    Газ и свет — по суткам за 2 года, уровень — по последнему году (дом изменился — форма по последнему
    году, wm.fit_forecast), плюс проверка на прошлом годе;
    вода — по промежуткам между показаниями счётчика за 2 года. exclude — месяцы, которые в модель
    не брать (у света 05.2023–03.2025: показаний почти нет, расход размазан ровно)."""
    month = today.strftime("%Y-%m")
    if cache and cache.get("month") == month and cache.get("v") == FORECAST_MODEL_VERSION and "model" in cache:
        return cache
    model = None
    if temps and utility == "water":
        model = wm.fit_intervals(snap.get("intervals") or [], temps, end=today)
    elif temps:
        pts = [(d, y) for d, y in sorted(snap.get("daily") or [])
               if y is not None and not (exclude and exclude[0] <= (d.year, d.month) <= exclude[1])]
        if pts:
            last = max(d for d, _ in pts)
            model = wm.fit_forecast(pts, temps, end=last)
            if model is not None:
                model["check"] = wm.check_last_year(pts, temps, end=last)
    # «модели нет» не запоминаем: сразу после запуска история ещё грузится — попробуем при следующей проверке
    return {"month": month if model else None, "model": model, "v": FORECAST_MODEL_VERSION}


def for_alerts(found: dict[str, Any]) -> dict[str, Any]:
    """Поля снимка для core.alerts.rules из результата gas()/power()."""
    rec = (found.get("reconcile") or {}).get("last")
    return {
        "anomalies": found.get("anomalies") or [],
        "rule_events": found.get("rule_events") or [],
        "reconcile_last": rec,
        "baseload_growth": found.get("growth"),
    }
