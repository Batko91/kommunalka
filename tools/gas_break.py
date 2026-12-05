"""Когда изменился расход газа при той же погоде (утепление и т. п.) — поиск даты перелома.

Запуск в контейнере homeassistant (рядом копия core/ как пакет kcore):
  docker exec homeassistant python3 /config/kommunalka_tools/gas_break.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
Печатает только даты, пороги и проценты — без расхода и денег.
"""
import asyncio
import json
import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp

sys.path.insert(0, os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__)))
from kcore import weather as w  # noqa: E402
from kcore import weather_model as wm  # noqa: E402

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))


def gas_entry() -> str:
    for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]:
        if e["domain"] == "kommunalka" and (e.get("data") or {}).get("utility") == "gas":
            return e["entry_id"].lower()
    raise SystemExit("записи газа нет")


async def daily_gas(tz: ZoneInfo) -> list[tuple[date, float]]:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    sid = f"kommunalka:{gas_entry()}_gas_consumption"
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect("ws://127.0.0.1:8123/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": token})
            if (await ws.receive_json()).get("type") != "auth_ok":
                raise SystemExit("авторизация WS не прошла")
            await ws.send_json({"id": 1, "type": "recorder/statistics_during_period", "period": "day",
                                "start_time": "2021-01-01T00:00:00+00:00", "statistic_ids": [sid], "types": ["change"]})
            while True:
                msg = await ws.receive_json()
                if msg.get("id") == 1:
                    break
    out: dict[date, float] = {}
    for row in (msg.get("result") or {}).get(sid, []):
        start = row["start"]
        when = (datetime.fromtimestamp(start / 1000, tz) if isinstance(start, (int, float))
                else datetime.fromisoformat(start).astimezone(tz))
        if row.get("change") is not None:
            out[when.date()] = out.get(when.date(), 0.0) + row["change"]
    return sorted(out.items())


def sse(model: dict, pts: list[tuple[date, float]], temps: dict) -> float:
    return sum((y - wm.predict(model, temps[d])) ** 2 for d, y in pts if d in temps)


def season_units(model: dict, norm: dict) -> tuple[float, float]:
    """(отопительный сезон окт–апр, лето май–сен) при обычной погоде — для сравнения моделей."""
    heat = sum(wm.month_forecast(model, 2027 if m < 7 else 2026, m, {}, {}, norm)["units"] for m in (10, 11, 12, 1, 2, 3, 4))
    summer = sum(wm.month_forecast(model, 2027, m, {}, {}, norm)["units"] for m in (5, 6, 7, 8, 9))
    return heat, summer


def main() -> None:
    tz = ZoneInfo(json.load(open("/config/.storage/core.config", encoding="utf-8"))["data"]["time_zone"])
    store = json.load(open("/config/.storage/kommunalka.weather", encoding="utf-8"))["data"]
    temps = {date.fromisoformat(k): v for k, v in store["days"].items()}
    norm = w.normals(temps)
    gas = asyncio.run(daily_gas(tz))
    gas = [(d, y) for d, y in gas if d in temps]
    first, last = gas[0][0], gas[-1][0]
    print("газ: дней", len(gas), "с", first, "по", last)

    # 1) модель по всей истории и отклонение факта от неё по месяцам отопления
    full = wm.fit_days(gas, temps, end=last, days=(last - first).days + 1)
    print(f"модель по всей истории: {full['kind']}, порог {full['t_heat']} °C, R² {full['r2']}")
    by: dict[tuple[int, int], list[float]] = {}
    for d, y in gas:
        f, p = by.setdefault((d.year, d.month), [0.0, 0.0])
        by[(d.year, d.month)] = [f + y, p + wm.predict(full, temps[d])]
    print("факт к модели по месяцам отопления (окт–апр):")
    line = []
    for (yy, mm), (f, p) in sorted(by.items()):
        if mm in (10, 11, 12, 1, 2, 3, 4) and p > 0:
            line.append(f"{mm:02d}.{yy % 100:02d} {100 * (f / p - 1):+.0f}%")
    for i in range(0, len(line), 7):
        print("  " + "  ".join(line[i:i + 7]))

    # 2) дата перелома: две модели (до и после) с наименьшей суммарной ошибкой
    best = None
    d = date(first.year, first.month, 1) + timedelta(days=200)
    d = d.replace(day=1)
    while d <= last - timedelta(days=150):
        pre = [(x, y) for x, y in gas if x < d]
        post = [(x, y) for x, y in gas if x >= d]
        m1 = wm.fit_days(pre, temps, end=d - timedelta(days=1), days=730)
        m2 = wm.fit_days(post, temps, end=last, days=730)
        if m1 and m2:
            win = [(x, y) for x, y in pre if x >= d - timedelta(days=730)]
            total = sse(m1, win, temps) + sse(m2, post, temps)
            base = sse(wm.fit_days(win + post, temps, end=last, days=(last - win[0][0]).days + 1), win + post, temps)
            gain = 100 * (1 - total / base)
            if best is None or gain > best[1]:
                best = (d, gain, m1, m2)
        d = (d + timedelta(days=32)).replace(day=1)
    d, gain, m1, m2 = best
    print(f"\nперелом: с {d:%m.%Y} (две модели вместо одной уменьшают ошибку на {gain:.0f} %)")
    for name, m in (("до", m1), ("после", m2)):
        print(f"  {name:5}: {m['kind']}, порог отопления {m['t_heat']} °C, R² {m['r2']}, дней {m['n']} ({m['from']} … {m['to']})")
    h1, s1 = season_units(m1, norm)
    h2, s2 = season_units(m2, norm)
    print(f"  при обычной погоде после перелома: отопительный сезон {100 * (h2 / h1 - 1):+.0f} %, "
          f"лето {100 * (s2 / s1 - 1):+.0f} %, год {100 * ((h2 + s2) / (h1 + s1) - 1):+.0f} %")
    if m1.get("h") and m2.get("h"):
        print(f"  газ на градус холода: {100 * (m2['h'] / m1['h'] - 1):+.0f} %; без отопления (база): "
              f"{100 * (m2['b'] / m1['b'] - 1):+.0f} %" if m1["b"] else "")

    # 3) прогноз на 12 месяцев при обычной погоде: как сейчас в интеграции (2 года + уровень последнего
    #    года) против модели только по данным после перелома
    two = wm.fit_days(gas, temps, end=last)
    now = wm.scaled(two, wm.level_factor(two, gas, temps, end=last))
    ym, a_sum, b_sum, months = (last.year, last.month), 0.0, 0.0, []
    for _ in range(12):
        ym = (ym[0] + 1, 1) if ym[1] == 12 else (ym[0], ym[1] + 1)
        a_u = wm.month_forecast(now, *ym, {}, {}, norm)["units"]
        b_u = wm.month_forecast(m2, *ym, {}, {}, norm)["units"]
        a_sum, b_sum = a_sum + a_u, b_sum + b_u
        months.append(f"{ym[1]:02d}:{100 * (a_u / b_u - 1):+.0f}%" if b_u else f"{ym[1]:02d}:—")
    print()
    print(f"прогноз на 12 мес. при обычной погоде: интеграция (2 года + уровень {now['level']}) к модели "
          f"«только после перелома»: {100 * (a_sum / b_sum - 1):+.1f} %")
    print("  по месяцам:", " ".join(months))


main()
