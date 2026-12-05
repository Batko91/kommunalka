"""Прогноз расхода по наружной температуре — модель за последние 2 года. Чистый stdlib.

Суточная модель (газ, свет — показания по дням):
    расход за день = b + h·max(0, Tн − T) + c·max(0, T − Tк)
  b — постоянная часть (газ: вода и плита; свет: фон дома);
  h — прибавка на каждый градус холоднее порога отопления Tн;
  c — прибавка на каждый градус жарче порога охлаждения Tк (кондиционер, полив).
  Пороги подбираются перебором, коэффициенты — МНК (b ≥ 0, h > 0, c > 0, Tк ≥ Tн).
  Из вариантов «без погоды / только холод / только жара / холод и жара» берётся лучший по BIC:
  лишний параметр должен окупиться точностью, иначе модель проще.
Месячная модель: та же формула по месяцам — расход в сутки за месяц против среднесуточных
  градусо-дней месяца. Интервальная (вода — показания счётчика раз в 1–5 месяцев): точка —
  промежуток между показаниями, вес — его длина в днях.
Уровень: форма зависимости от погоды берётся за 2 года, а уровень — по последним 365 дням
  (если дом стал тратить меньше при той же погоде, прогноз это учитывает). Если последний год
  отличается от двух больше чем на 7 % — дом изменился, и форма берётся по последнему году.
Будущие дни: температура факт → прогноз Open-Meteo (16 дней) → норма дня года (weather.normals).
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from . import forecast as history_forecast
from .periods import days_in_month, next_month, prev_month
from .weather import expected_temp, normals

WINDOW_DAYS = 730
WINDOW_MONTHS = 24
MIN_DAYS = 120
MIN_MONTHS = 12
MONTH_COVERAGE = 0.9   # месяц берём, если температура известна хотя бы для 90 % дней
MIN_INTERVALS = 3
LEVEL_CHANGE = 0.07  # последний год отличается от 2 лет больше чем на 7 % — дом изменился
MIN_INTERVAL_DAYS = 180
HEAT_BASES = [8.0 + 0.5 * i for i in range(33)]    # 8 … 24 °C (газ греет и воду — порог бывает высоким)
COOL_BASES = [16.0 + 0.5 * i for i in range(25)]   # 16 … 28 °C
PARAMS = {"flat": 1, "heat": 3, "cool": 3, "both": 5}  # с порогами — для BIC


def heat(t: float, base: float) -> float:
    return max(0.0, base - t)


def cool(t: float, base: float) -> float:
    return max(0.0, t - base)


def predict(model: dict[str, Any], t: float) -> float:
    """Расход за сутки при средней температуре t (не меньше нуля)."""
    v = model["b"]
    if model.get("t_heat") is not None:
        v += model["h"] * heat(t, model["t_heat"])
    if model.get("t_cool") is not None:
        v += model["c"] * cool(t, model["t_cool"])
    return max(0.0, v)


# ---------- МНК ----------

def _gauss(a: list[list[float]], v: list[float]) -> list[float] | None:
    n = len(v)
    m = [row[:] + [v[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                for k in range(col, n + 1):
                    m[r][k] -= f * m[col][k]
    return [m[i][n] / m[i][i] for i in range(n)]


def _ols(feats: list[list[float]], ys: list[float], ws: list[float]) -> tuple[float, list[float], float] | None:
    """Взвешенный МНК y = b + Σ k_i·x_i с b ≥ 0 и всеми k_i > 0 → (b, [k_i], SSE) или None."""
    for intercept in (True, False):
        cols = ([[1.0] * len(ys)] if intercept else []) + feats
        if not cols:
            return None
        a = [[sum(w * x * y for w, x, y in zip(ws, ci, cj)) for cj in cols] for ci in cols]
        v = [sum(w * x * y for w, x, y in zip(ws, ci, ys)) for ci in cols]
        coef = _gauss(a, v)
        if coef is None:
            return None
        b, ks = (coef[0], coef[1:]) if intercept else (0.0, coef)
        if intercept and b < 0:
            continue  # отрицательной базы не бывает — прямая через ноль
        if any(k <= 0 for k in ks):
            return None
        sse = sum(w * (y - b - sum(k * x[i] for k, x in zip(ks, feats))) ** 2 for i, (w, y) in enumerate(zip(ws, ys)))
        return b, ks, sse
    return None


def _bic(n: int, sse: float, kind: str) -> float:
    return n * math.log(max(sse, 1e-9) / n) + PARAMS[kind] * math.log(n)


def _search(xs: list[list[float]], ys: list[float], weights: list[float] | None = None) -> dict[str, Any] | None:
    """Лучшая из четырёх форм. xs[i] — температуры, из которых считаются признаки точки i
    (сутки — одна температура; месяц или интервал — все его дни, признак = среднее).
    weights — вес точки (у интервалов — длина в днях); SSE для BIC нормируется на средний вес."""
    ws = weights or [1.0] * len(ys)

    def feature(fn: Any, base: float) -> list[float]:
        return [sum(fn(t, base) for t in ts) / len(ts) for ts in xs]

    heat_f = {base: feature(heat, base) for base in HEAT_BASES}
    cool_f = {base: feature(cool, base) for base in COOL_BASES}
    n = len(ys)
    w_mean = sum(ws) / n
    mean = sum(w * y for w, y in zip(ws, ys)) / sum(ws)
    sse0 = sum(w * (y - mean) ** 2 for w, y in zip(ws, ys))
    found: list[dict[str, Any]] = [{"kind": "flat", "b": mean, "h": 0.0, "c": 0.0,
                                    "t_heat": None, "t_cool": None, "sse": sse0}]
    for base in HEAT_BASES:
        r = _ols([heat_f[base]], ys, ws)
        if r:
            found.append({"kind": "heat", "b": r[0], "h": r[1][0], "c": 0.0, "t_heat": base, "t_cool": None, "sse": r[2]})
    for base in COOL_BASES:
        r = _ols([cool_f[base]], ys, ws)
        if r:
            found.append({"kind": "cool", "b": r[0], "h": 0.0, "c": r[1][0], "t_heat": None, "t_cool": base, "sse": r[2]})

    def both(th: float, tc: float) -> dict[str, Any] | None:
        if th not in heat_f or tc not in cool_f or tc < th:
            return None
        r = _ols([heat_f[th], cool_f[tc]], ys, ws)
        if not r:
            return None
        return {"kind": "both", "b": r[0], "h": r[1][0], "c": r[1][1], "t_heat": th, "t_cool": tc, "sse": r[2]}

    # сначала сетка через 1 °C, потом ±0,5 °C вокруг лучшей пары
    coarse = [m for th in HEAT_BASES[::2] for tc in COOL_BASES[::2] if (m := both(th, tc))]
    if coarse:
        best = min(coarse, key=lambda m: m["sse"])
        fine = [m for dh in (-0.5, 0, 0.5) for dc in (-0.5, 0, 0.5)
                if (m := both(best["t_heat"] + dh, best["t_cool"] + dc))]
        found.append(min(fine + [best], key=lambda m: m["sse"]))

    # в каждой форме — лучший порог, между формами — BIC
    per_kind: dict[str, dict[str, Any]] = {}
    for m in found:
        if m["kind"] not in per_kind or m["sse"] < per_kind[m["kind"]]["sse"]:
            per_kind[m["kind"]] = m
    best = min(per_kind.values(), key=lambda m: _bic(n, m["sse"] / w_mean, m["kind"]))
    k = PARAMS[best["kind"]]
    rmse = math.sqrt(best["sse"] / w_mean / max(n - k, 1))
    return {
        "kind": best["kind"],
        "b": round(best["b"], 4),
        "h": round(best["h"], 4),
        "c": round(best["c"], 4),
        "t_heat": best["t_heat"],
        "t_cool": best["t_cool"],
        "n": n,
        "r2": round(1 - best["sse"] / sse0, 3) if sse0 > 0 else None,
        "cv_rmse": round(100 * rmse / mean, 1) if mean > 0 else None,
        "bic": round(_bic(n, best["sse"] / w_mean, best["kind"]), 1),
    }


# ---------- подбор ----------

def fit_days(points: list[tuple[date, float]], temps: dict[date, float], *, end: date | None = None,
             days: int = WINDOW_DAYS) -> dict[str, Any] | None:
    """Суточная модель по последним `days` дням (до end включительно)."""
    pts = [(d, y) for d, y in points if y is not None]
    if not pts:
        return None
    end = end or max(d for d, _ in pts)
    start = end - timedelta(days=days - 1)
    use = [(d, y) for d, y in pts if start <= d <= end and d in temps]
    if len(use) < MIN_DAYS or sum(y for _, y in use) <= 0:
        return None
    model = _search([[temps[d]] for d, _ in use], [y for _, y in use])
    if model is None:
        return None
    model.update(granularity="day", **{"from": min(d for d, _ in use).isoformat(), "to": max(d for d, _ in use).isoformat()})
    return model


def month_days(year: int, month: int) -> list[date]:
    return [date(year, month, d) for d in range(1, days_in_month(year, month) + 1)]


def fit_months(rows: list[tuple[int, int, float]], temps: dict[date, float], *, end: tuple[int, int],
               months: int = WINDOW_MONTHS) -> dict[str, Any] | None:
    """Месячная модель: rows — (год, месяц, расход за месяц), берутся `months` месяцев до end включительно."""
    window = set()
    y, m = end
    for _ in range(months):
        window.add((y, m))
        y, m = prev_month(y, m)
    xs, ys, used = [], [], []
    for y, m, units in rows:
        if (y, m) not in window or units is None:
            continue
        ds = month_days(y, m)
        ts = [temps[d] for d in ds if d in temps]
        if len(ts) < MONTH_COVERAGE * len(ds):
            continue
        xs.append(ts)
        ys.append(units / len(ds))
        used.append((y, m))
    if len(ys) < MIN_MONTHS or sum(ys) <= 0:
        return None
    model = _search(xs, ys)
    if model is None:
        return None
    first, last = min(used), max(used)
    model.update(granularity="month", **{"from": f"{first[0]}-{first[1]:02d}", "to": f"{last[0]}-{last[1]:02d}"})
    return model


def fit_intervals(intervals: list[dict[str, Any]], temps: dict[date, float], *, end: date,
                  days: int = WINDOW_DAYS) -> dict[str, Any] | None:
    """Модель по промежуткам между показаниями счётчика за последние `days` дней.

    intervals — [{"from": date, "to": date, "m3": расход}]; расход относится к дням from+1 … to."""
    start = end - timedelta(days=days - 1)
    xs, ys, ws, used = [], [], [], []
    for iv in intervals:
        a, b, m3 = iv.get("from"), iv.get("to"), iv.get("m3")
        if not a or not b or m3 is None or b <= a or b < start:
            continue
        ds = [a + timedelta(days=i) for i in range(1, (b - a).days + 1)]
        ts = [temps[d] for d in ds if d in temps]
        if len(ts) < MONTH_COVERAGE * len(ds):
            continue
        xs.append(ts)
        ys.append(m3 / len(ds))
        ws.append(float(len(ds)))
        used.append((a, b))
    if len(ys) < MIN_INTERVALS or sum(ws) < MIN_INTERVAL_DAYS or sum(ys) <= 0:
        return None
    model = _search(xs, ys, ws)
    if model is None:
        return None
    model.update(granularity="interval", **{"from": min(a for a, _ in used).isoformat(),
                                            "to": max(b for _, b in used).isoformat()})
    return model


def level_factor(model: dict[str, Any], points: list[tuple[date, float]], temps: dict[date, float], *,
                 end: date, days: int = 365) -> float:
    """Во сколько раз последние `days` дней (факт) отличаются от модели при той же погоде (0,5–1,5)."""
    start = end - timedelta(days=days - 1)
    fact = pred = 0.0
    for d, y in points:
        if start <= d <= end and d in temps and y is not None:
            fact += y
            pred += predict(model, temps[d])
    if pred <= 0 or fact <= 0:
        return 1.0
    return round(min(1.5, max(0.5, fact / pred)), 3)


def scaled(model: dict[str, Any], k: float) -> dict[str, Any]:
    """Модель того же вида, умноженная на уровень k."""
    return {**model, "b": round(model["b"] * k, 4), "h": round(model["h"] * k, 4),
            "c": round(model["c"] * k, 4), "level": k}


# ---------- прогноз месяца ----------

def month_forecast(model: dict[str, Any], year: int, month: int, temps: dict[date, float],
                   forecast: dict[date, float], norm: dict[tuple[int, int], float], *,
                   after_day: int = 0) -> dict[str, Any]:
    """Расход за дни месяца после after_day по модели; temp — средняя ожидаемая за весь месяц."""
    units, counted, all_t = 0.0, 0, []
    for d in month_days(year, month):
        t = expected_temp(d, temps, forecast, norm)
        if t is None:
            if model.get("kind") != "flat":  # модели без погоды температура не нужна
                continue
        else:
            all_t.append(t)
        if d.day > after_day:
            units += predict(model, t if t is not None else 0.0)
            counted += 1
    return {
        "units": round(units, 3),
        "temp": round(sum(all_t) / len(all_t), 1) if all_t else None,
        "days": counted,
    }


def units_by_month(model: dict[str, Any], today: date, temps: dict[date, float], forecast: dict[date, float],
                   norm: dict[tuple[int, int], float], *, last_day: int = 0, months: int = 24,
                   ratio: float = 1.0) -> dict[tuple[int, int], dict[str, Any]]:
    """{(год, месяц): {"units": весь месяц, "temp": ожидаемая средняя, "rest": дни после last_day}}
    на `months` месяцев с текущего. ratio — пересчёт со счётчика на счёт (у света «начислено /
    по счётчику»): умножается и месяц, и остаток текущего месяца."""
    out: dict[tuple[int, int], dict[str, Any]] = {}
    y, m = today.year, today.month
    for i in range(months):
        full = month_forecast(model, y, m, temps, forecast, norm)
        entry = {"units": round(full["units"] * ratio, 3), "temp": full["temp"]}
        if i == 0:
            rest = month_forecast(model, y, m, temps, forecast, norm, after_day=last_day)["units"]
            entry["rest"] = round(rest * ratio, 3)
        out[(y, m)] = entry
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def for_forecast(weather: dict[str, Any] | None, today: date, *, last_day: int = 0,
                 months: int = 24) -> tuple[dict[tuple[int, int], dict[str, Any]] | None, dict[str, Any] | None]:
    """(model_units, описание модели) для core.forecast.build или (None, None), если модели нет.

    weather — то, что хаб отдаёт ресурсу: {"model", "temps", "forecast", "norm"}."""
    model = (weather or {}).get("model")
    if not model:
        return None, None
    mu = units_by_month(model, today, weather.get("temps") or {}, weather.get("forecast") or {},
                        weather.get("norm") or {}, last_day=last_day, months=months,
                        ratio=model.get("bill_ratio") or 1.0)
    return mu, public(model)


def _monthly(points: list[tuple[date, float]]) -> dict[tuple[int, int], float]:
    """Суммы по полным месяцам (не меньше 27 дней с данными)."""
    sums: dict[tuple[int, int], float] = {}
    count: dict[tuple[int, int], int] = {}
    for d, y in points:
        sums[(d.year, d.month)] = sums.get((d.year, d.month), 0.0) + y
        count[(d.year, d.month)] = count.get((d.year, d.month), 0) + 1
    return {k: v for k, v in sums.items() if count[k] >= 27}


def _errors(preds: list[float], facts: list[float]) -> tuple[float, float]:
    tot = sum(facts)
    return (round(100 * sum(abs(p - f) for p, f in zip(preds, facts)) / tot, 1),
            round(100 * (sum(preds) - tot) / tot, 1))


def fit_forecast(points: list[tuple[date, float]], temps: dict[date, float], *, end: date) -> dict[str, Any] | None:
    """Модель для прогноза на день `end`.

    Обычно — форма за 2 года, уровень — по последним 365 дням. Если последний год отличается от
    двухлетней модели больше чем на LEVEL_CHANGE (утепление, новый котёл, другие жильцы), старый
    год описывает уже другой дом: форма берётся по последнему году (тогда recent = True, а level —
    насколько последний год отличается от двух)."""
    base = fit_days(points, temps, end=end)
    if base is None:
        return None
    k = level_factor(base, points, temps, end=end)
    if abs(k - 1) > LEVEL_CHANGE:
        recent = fit_days(points, temps, end=end, days=365)
        if recent is not None:
            return {**recent, "level": k, "recent": True}
    return {**scaled(base, k), "recent": False}


def check_last_year(points: list[tuple[date, float]], temps: dict[date, float], *, end: date) -> dict[str, Any] | None:
    """Проверка на прошлом годе, как в жизни: модель — по 2 годам до (end − 365 дней), уровень —
    по году перед этим днём, температура — норма из архива до того же дня; прогноз 12 месяцев
    сравнивается с фактом. Для сравнения — прежний способ (по прошлым годам) на тех же месяцах и та же
    модель с фактической погодой («если бы погоду знали»: точность самой модели).
    Ошибка по месяцам — с весом по объёму (Σ|прогноз − факт| / Σ факт), за год — со знаком."""
    cut = end - timedelta(days=365)
    past = [(d, y) for d, y in points if d <= cut]
    model = fit_forecast(past, temps, end=cut)
    if model is None:
        return None
    norm = normals({d: t for d, t in temps.items() if d <= cut})
    actual = _monthly([(d, y) for d, y in points if cut < d <= end])
    history = _monthly(past)
    first = next_month(cut.year, cut.month)
    wins = history_forecast.windows(history, first)
    new, known, old, facts = [], [], [], []
    ym = first
    for _ in range(12):
        f = actual.get(ym)
        o = history_forecast.month_estimate(history, ym[1], wins)["units"]
        if f and o is not None:
            facts.append(f)
            new.append(month_forecast(model, *ym, {}, {}, norm)["units"])
            known.append(month_forecast(model, *ym, temps, {}, norm)["units"])
            old.append(o)
        ym = next_month(*ym)
    if len(facts) < 9 or sum(facts) <= 0:
        return None
    wape, year = _errors(new, facts)
    old_wape, old_year = _errors(old, facts)
    known_wape, known_year = _errors(known, facts)
    return {"months": len(facts), "wape": wape, "year": year, "old_wape": old_wape, "old_year": old_year,
            "weather_wape": known_wape, "weather_year": known_year}


def public(model: dict[str, Any] | None) -> dict[str, Any] | None:
    """Описание модели для атрибутов сенсора и панели."""
    if not model:
        return None
    return {k: model.get(k) for k in ("kind", "granularity", "t_heat", "t_cool", "b", "h", "c", "r2", "cv_rmse",
                                      "n", "from", "to", "level", "recent", "bill_ratio", "check")}
