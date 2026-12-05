"""Проверка прогноза на истории: модель по погоде (core/weather_model.py) против прежней (core/forecast.py).

Запуск в контейнере homeassistant (рядом лежит копия core/ как пакет kcore):
  docker exec homeassistant python3 /config/kommunalka_tools/forecast_backtest.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).

Для каждого ресурса и каждого «тестового года» (12 месяцев): модель учится на 24 месяцах ДО него,
прогноз делается (а) по нормальной температуре (как в жизни — будущая погода неизвестна) и
(б) по фактической (сколько даёт сама модель, если бы погоду знали). Прежний способ — по месяцам
до тестового года. Печатаются только проценты ошибки и форма модели, без расхода и денег.
Свет сравнивается по счётчику (кВт·ч АСКУЭ), не по счетам: в 2026 норма в счёте сменилась.
"""
import asyncio
import json
import os
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

import aiohttp

sys.path.insert(0, os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__)))
from kcore import forecast as old  # noqa: E402
from kcore import weather as w  # noqa: E402
from kcore import weather_model as wm  # noqa: E402
from kcore.periods import next_month, prev_month  # noqa: E402

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
TEST_YEARS = [(2025, 12), (2024, 12)]  # первый месяц тестового года
POWER_GAP = ((2023, 5), (2025, 3))     # у света показаний почти нет — месяцы не берём


def entries() -> dict[str, str]:
    out = {}
    for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]:
        u = (e.get("data") or {}).get("utility")
        if e["domain"] == "kommunalka" and u:
            out.setdefault(u, e["entry_id"].lower())
    return out


def months_from(first: tuple[int, int], count: int) -> list[tuple[int, int]]:
    out, ym = [], first
    for _ in range(count):
        out.append(ym)
        ym = next_month(*ym)
    return out


def pct(pred: float | None, fact: float) -> float | None:
    return None if pred is None or not fact else 100 * (pred - fact) / fact


def wape(preds: list[float | None], facts: list[float]) -> str:
    """Ошибка по месяцам с весом по объёму (Σ|прогноз − факт| / Σ факт) и ошибка за год."""
    pairs = [(p, f) for p, f in zip(preds, facts) if p is not None]
    if not pairs:
        return "нет данных"
    tot = sum(f for _, f in pairs)
    month = 100 * sum(abs(p - f) for p, f in pairs) / tot
    year = 100 * (sum(p for p, _ in pairs) - tot) / tot
    return f"по месяцам ±{month:4.0f} %, за год {year:+6.1f} %"


def scaled(model: dict, k: float) -> dict:
    return {**model, "b": model["b"] * k, "h": model["h"] * k, "c": model["c"] * k}


def level(model: dict, actual: list[tuple[date, float]], temps: dict[date, float]) -> float:
    """Поправка уровня: факт последних 365 дней к модели на те же дни (по их погоде)."""
    last = max(d for d, _ in actual)
    pts = [(d, y) for d, y in actual if (last - d).days < 365 and d in temps]
    pred = sum(wm.predict(model, temps[d]) for d, _ in pts)
    return sum(y for _, y in pts) / pred if pred > 0 else 1.0


async def stats(call, ids: list[str], period: str, tz: ZoneInfo) -> dict[str, dict[date, float]]:
    r = await call({"type": "recorder/statistics_during_period", "start_time": "2021-01-01T00:00:00+00:00",
                    "statistic_ids": ids, "period": period, "types": ["change"]})
    out = {}
    for sid, rows in (r.get("result") or {}).items():
        series = {}
        for row in rows:
            start = row["start"]
            when = (datetime.fromtimestamp(start / 1000, tz) if isinstance(start, (int, float))
                    else datetime.fromisoformat(start).astimezone(tz))
            if row.get("change") is not None:
                series[when.date()] = series.get(when.date(), 0.0) + row["change"]
        out[sid] = series
    return out


def monthly(daily: dict[date, float], full_only: bool = True) -> dict[tuple[int, int], float]:
    sums: dict[tuple[int, int], float] = {}
    count: dict[tuple[int, int], int] = {}
    for d, v in daily.items():
        sums[(d.year, d.month)] = sums.get((d.year, d.month), 0.0) + v
        count[(d.year, d.month)] = count.get((d.year, d.month), 0) + 1
    return {k: v for k, v in sums.items() if not full_only or count[k] >= 27}


def run(label: str, kind: str, cons: dict[tuple[int, int], float], daily: dict[date, float] | None,
        temps: dict[date, float], gap: tuple | None = None, detail: bool = False) -> None:
    print()
    print(f"=== {label} ===")
    for first in TEST_YEARS:
        test = months_from(first, 12)
        last_train = prev_month(*first)
        cutoff = date(*first, 1)
        norm = w.normals({d: t for d, t in temps.items() if d < cutoff})
        train_cons = {k: v for k, v in cons.items() if k < first and not (gap and gap[0] <= k <= gap[1])}
        variants: dict[str, dict | None] = {}
        if kind == "day":
            # месяцы провала (у света расход там размазан ровно) в модель не берём
            pts = sorted((d, v) for d, v in daily.items()
                         if d < cutoff and not (gap and gap[0] <= (d.year, d.month) <= gap[1]))
            if pts:
                end = max(d for d, _ in pts)
                m24 = wm.fit_days(pts, temps, end=end)
                variants["2 года"] = m24
                variants["1 год"] = wm.fit_days(pts, temps, end=end, days=365)
                variants["2 года + уровень посл. года"] = scaled(m24, level(m24, pts, temps)) if m24 else None
        else:
            rows = [(y, m, v) for (y, m), v in cons.items()]
            m24 = wm.fit_months(rows, temps, end=last_train)
            variants["2 года"] = m24
            variants["1 год"] = wm.fit_months(rows, temps, end=last_train, months=12)
        facts = [cons.get(ym) for ym in test]
        have = [(ym, f) for ym, f in zip(test, facts) if f]
        if len(have) < 9:
            print(f"тест {first[0]}-{first[1]:02d}…: мало факта ({len(have)} мес.)")
            continue
        f_ok = [f for _, f in have]
        wins = old.windows(train_cons, first)
        p_old = [old.month_estimate(train_cons, ym[1], wins)["units"] for ym, _ in have]
        print(f"тест {first[0]}-{first[1]:02d} … {test[-1][0]}-{test[-1][1]:02d}")
        print(f"  {'прежний (по прошлым годам)':34}", wape(p_old, f_ok))
        for name, model in variants.items():
            if not model:
                print(f"  {name:34} модели нет (мало данных)")
                continue
            p_n = [wm.month_forecast(model, *ym, {}, {}, norm)["units"] for ym, _ in have]
            p_f = [wm.month_forecast(model, *ym, temps, {}, norm)["units"] for ym, _ in have]
            shape = model["kind"] + (f" холод<{model['t_heat']}" if model.get("t_heat") is not None else "")
            shape += f" жара>{model['t_cool']}" if model.get("t_cool") is not None else ""
            print(f"  {name:34} {wape(p_n, f_ok)}   [знай погоду: {wape(p_f, f_ok)}]  {shape}, R² {model.get('r2')}")
            if detail and name == "2 года + уровень посл. года":
                print("     по месяцам, % (прежний / новый):",
                      " ".join(f"{ym[1]:02d}:{100 * (po - f) / f:+.0f}/{100 * (pn - f) / f:+.0f}"
                               for (ym, f), po, pn in zip(have, p_old, p_n) if po is not None))


async def main() -> None:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    tz = ZoneInfo(json.load(open("/config/.storage/core.config", encoding="utf-8"))["data"]["time_zone"])
    temps = {date.fromisoformat(k): v for k, v in
             json.load(open("/config/.storage/kommunalka.weather", encoding="utf-8"))["data"]["days"].items()}
    print("погода: дней", len(temps), "с", min(temps), "по", max(temps))
    ids = entries()
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect("ws://127.0.0.1:8123/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": token})
            if (await ws.receive_json()).get("type") != "auth_ok":
                print("авторизация WS не прошла")
                return
            n = 0

            async def call(payload: dict) -> dict:
                nonlocal n
                n += 1
                payload["id"] = n
                await ws.send_json(payload)
                while True:
                    msg = await ws.receive_json()
                    if msg.get("id") == n:
                        return msg

            day_ids = [f"kommunalka:{ids['gas']}_gas_consumption", f"kommunalka:{ids['power']}_energy_consumption"]
            daily = await stats(call, day_ids, "day", tz)
            month_ids = [f"kommunalka:{ids['water']}_water_consumption"] if "water" in ids else []
            mon = await stats(call, month_ids, "month", tz) if month_ids else {}

    gas = daily.get(day_ids[0]) or {}
    power = daily.get(day_ids[1]) or {}
    print("газ: дней", len(gas), "| свет: дней", len(power))
    run("ГАЗ (суточная модель, м³ по счётчику)", "day", monthly(gas), gas, temps, detail=True)
    run("СВЕТ (суточная модель, кВт·ч по счётчику)", "day", monthly(power), power, temps, POWER_GAP, detail=True)
    if month_ids:
        water = {(d.year, d.month): v for d, v in (mon.get(month_ids[0]) or {}).items()}
        run("ВОДА (месячная модель, м³ по начислениям)", "month", water, None, temps)


asyncio.run(main())
