"""Что покажет прогноз по погоде на реальных данных — до установки новой версии.

Запуск в контейнере homeassistant (рядом лежит копия core/ как пакет kcore):
  docker exec homeassistant python3 /config/kommunalka_tools/forecast_preview.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).

Подбирает модели тем же кодом, что хаб (core.analysis.forecast_model), и печатает только форму
модели, пороги, точность и проценты: прогноз на 12 месяцев к факту последних 12 месяцев —
новым способом и прежним. Расход и деньги не печатаются.
"""
import asyncio
import json
import os
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

import aiohttp

sys.path.insert(0, os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__)))
from kcore import analysis  # noqa: E402
from kcore import forecast as old  # noqa: E402
from kcore import weather as w  # noqa: E402
from kcore import weather_model as wm  # noqa: E402
from kcore.periods import next_month  # noqa: E402

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
POWER_GAP = ((2023, 5), (2025, 3))
KIND = {"flat": "от погоды не зависит", "heat": "растёт в холод", "cool": "растёт в жару", "both": "холод и жара"}


def entries() -> dict[str, str]:
    out = {}
    for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]:
        u = (e.get("data") or {}).get("utility")
        if e["domain"] == "kommunalka" and u:
            out.setdefault(u, e["entry_id"].lower())
    return out


async def stats(call, ids: list[str], tz: ZoneInfo) -> dict[str, dict[date, float]]:
    r = await call({"type": "recorder/statistics_during_period", "start_time": "2021-01-01T00:00:00+00:00",
                    "statistic_ids": ids, "period": "day", "types": ["change"]})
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


def monthly(points: list[tuple[date, float]]) -> dict[tuple[int, int], float]:
    sums: dict[tuple[int, int], float] = {}
    count: dict[tuple[int, int], int] = {}
    for d, v in points:
        sums[(d.year, d.month)] = sums.get((d.year, d.month), 0.0) + v
        count[(d.year, d.month)] = count.get((d.year, d.month), 0) + 1
    return {k: v for k, v in sums.items() if count[k] >= 27}


def report(label: str, got: dict, today: date, temps: dict, fc: dict, norm: dict,
           cons: dict[tuple[int, int], float] | None) -> None:
    print()
    print(f"=== {label} ===")
    model = got.get("model")
    if not model:
        print("  модели нет — останется прежний способ")
        return
    shape = KIND.get(model["kind"], model["kind"])
    if model.get("t_heat") is not None:
        shape += f", порог холода {model['t_heat']} °C"
    if model.get("t_cool") is not None:
        shape += f", порог жары {model['t_cool']} °C"
    print(f"  модель: {shape}; R² {model.get('r2')}, разброс по точкам ±{model.get('cv_rmse')} %, "
          f"точек {model.get('n')} ({model.get('from')} … {model.get('to')})")
    if model.get("recent"):
        print("  дом изменился: модель по последнему году")
    if model.get("level") is not None:
        print(f"  последний год к модели за 2 года: {100 * (model['level'] - 1):+.0f} %")
    ck = model.get("check")
    if ck:
        print(f"  проверка на последнем году: по месяцам ±{ck['wape']} % (прежний ±{ck['old_wape']} %), "
              f"за год {ck['year']:+} % (прежний {ck['old_year']:+} %); знай погоду: ±{ck['weather_wape']} %, "
              f"за год {ck['weather_year']:+} %")
    if not cons:
        return
    first = next_month(today.year, today.month)
    mu = wm.units_by_month(model, today, temps, fc, norm, months=13)
    new12 = sum(mu[k]["units"] for k in list(mu)[1:13])
    wins = old.windows(cons, first)
    ym, old12 = first, 0.0
    for _ in range(12):
        old12 += old.month_estimate(cons, ym[1], wins)["units"] or 0.0
        ym = next_month(*ym)
    last12, ym = 0.0, (today.year - 1, today.month)
    for _ in range(12):
        last12 += cons.get(ym, 0.0)
        ym = next_month(*ym)
    if last12 > 0:
        print(f"  следующие 12 мес. к последним 12 мес. факта: новый {100 * (new12 / last12 - 1):+.1f} %, "
              f"прежний {100 * (old12 / last12 - 1):+.1f} %")
    temps_ahead = [mu[k]["temp"] for k in list(mu)[1:13]]
    print("  ожидаемая t по месяцам, °C:", " ".join(f"{t:+.0f}" if t is not None else "—" for t in temps_ahead))


async def main() -> None:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    tz = ZoneInfo(json.load(open("/config/.storage/core.config", encoding="utf-8"))["data"]["time_zone"])
    today = datetime.now(tz).date()
    store = json.load(open("/config/.storage/kommunalka.weather", encoding="utf-8"))["data"]
    temps = {date.fromisoformat(k): v for k, v in store["days"].items()}
    fc = {date.fromisoformat(k): v for k, v in (store.get("forecast") or {}).items()}
    norm = w.normals(temps)
    print("погода: дней", len(temps), "с", min(temps), "по", max(temps), "| прогноз дней:", len(fc))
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
            daily = await stats(call, day_ids, tz)
            states = (await call({"type": "get_states"})).get("result") or []

    gas = sorted((daily.get(day_ids[0]) or {}).items())
    power = sorted((daily.get(day_ids[1]) or {}).items())
    print("газ: дней", len(gas), "| свет: дней", len(power))
    g = analysis.forecast_model("gas", {"daily": gas}, temps, None, today)
    report("ГАЗ", g, today, temps, fc, norm, monthly(gas))
    p = analysis.forecast_model("power", {"daily": power}, temps, None, today, exclude=POWER_GAP)
    report("СВЕТ (по счётчику, без нормы счёта)", p, today, temps, fc, norm,
           {k: v for k, v in monthly(power).items() if not POWER_GAP[0] <= k <= POWER_GAP[1]})

    ivs = []
    for s in states:
        rows = (s.get("attributes") or {}).get("intervals")
        if s["entity_id"].startswith("sensor.") and isinstance(rows, list) and rows and "m3" in rows[0]:
            ivs = [{"from": date.fromisoformat(r["from"]), "to": date.fromisoformat(r["to"]), "m3": r["m3"]}
                   for r in rows if r.get("from") and r.get("to")]
            break
    print()
    print("вода: промежутков между показаниями", len(ivs))
    wv = analysis.forecast_model("water", {"intervals": ivs}, temps, None, today)
    report("ВОДА (по показаниям счётчика)", wv, today, temps, fc, norm, None)


asyncio.run(main())
