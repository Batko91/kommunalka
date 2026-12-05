"""Проверка 1.1.0 до установки — на живых данных, отдельным процессом в контейнере HA. Печатает только числа.

    docker exec homeassistant python3 /config/kommunalka_tools/precheck.py
Нужно: новый пакет в /config/kommunalka_tools/pkg/kommunalka, временный токен HA в /config/kommunalka_tools/ha_token.
1) импорт всех модулей пакета в настоящем HA (без запуска);
2) суточные ряды газа и света — из статистики «Коммуналки» (WS), ОСВ — из кэша .storage;
3) погода Open-Meteo (архив с 2021-03 + прогноз): кладётся в .storage/kommunalka.weather в формате
   интеграции — после установки она не будет скачивать её заново;
4) модели, прогон аномалий по всей истории (сколько срабатываний в год), сверка, фон дома,
   какие оповещения сработали бы сейчас (только ключи).
"""
import asyncio
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, f"{STAGE}/pkg")
TZ = timezone(timedelta(hours=5))

import kommunalka.config_flow  # noqa: E402,F401
import kommunalka.hub  # noqa: E402,F401
import kommunalka.hub_sensor  # noqa: E402,F401
import kommunalka.sensor  # noqa: E402,F401
import kommunalka as pkg  # noqa: E402
from kommunalka.core import alerts, analysis, weather  # noqa: E402
from kommunalka.gas import osv  # noqa: E402

print("импорт пакета в HA: OK", getattr(pkg, "__doc__", "")[-20:].strip())


def entries() -> dict[str, str]:
    out = {}
    for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]:
        if e["domain"] == "kommunalka" and (e.get("data") or {}).get("utility"):
            out[e["data"]["utility"]] = e["entry_id"]
    return out


async def stats(ws, ids: list[str]) -> dict[str, list[tuple[date, float]]]:
    await ws.send_json({"id": 1, "type": "recorder/statistics_during_period", "start_time": "2021-01-01T00:00:00+05:00",
                        "statistic_ids": ids, "period": "day", "types": ["change"]})
    while True:
        msg = await ws.receive_json()
        if msg.get("id") == 1:
            break
    out = {}
    for sid, rows in (msg.get("result") or {}).items():
        pts = []
        for r in rows:
            start = r["start"]
            moment = datetime.fromtimestamp(start / 1000, timezone.utc) if isinstance(start, (int, float)) else datetime.fromisoformat(start)
            pts.append((moment.astimezone(TZ).date(), float(r.get("change") or 0.0)))
        out[sid] = pts
    return out


async def get_weather(session) -> dict:
    try:  # уже скачано в последние 12 ч — не дёргать Open-Meteo ещё раз
        have = json.load(open("/config/.storage/kommunalka.weather", encoding="utf-8"))["data"]
        if datetime.now(timezone.utc) - datetime.fromisoformat(have["fetched_at"]) < timedelta(hours=12):
            return have
    except (OSError, KeyError, ValueError):
        pass
    cfg = json.load(open("/config/.storage/core.config", encoding="utf-8"))["data"]
    lat, lon = weather.round_coord(cfg["latitude"]), weather.round_coord(cfg["longitude"])
    tz = cfg.get("time_zone") or "Asia/Tashkent"
    today = datetime.now(TZ).date()
    days = {}
    async with session.get(weather.ARCHIVE_URL, params=weather.archive_params(
            lat, lon, weather.HISTORY_START, today - timedelta(days=weather.ARCHIVE_LAG_DAYS), tz)) as r:
        r.raise_for_status()
        days.update({d.isoformat(): t for d, t in weather.parse_daily(await r.json()).items()})
    async with session.get(weather.FORECAST_URL, params=weather.forecast_params(lat, lon, tz)) as r:
        r.raise_for_status()
        got = weather.parse_daily(await r.json())
    forecast = {}
    for d, t in got.items():
        if d < today:
            days[d.isoformat()] = t
        else:
            forecast[d.isoformat()] = t
    data = {"lat": lat, "lon": lon, "days": dict(sorted(days.items())), "forecast": forecast,
            "fetched_at": datetime.now(timezone.utc).isoformat(), "archive_at": today.isoformat()}
    json.dump({"version": 1, "minor_version": 1, "key": "kommunalka.weather", "data": data},
              open("/config/.storage/kommunalka.weather", "w", encoding="utf-8"), ensure_ascii=False)
    return data


async def main() -> None:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    ids = entries()
    gid, pid = ids.get("gas", "").lower(), ids.get("power", "").lower()
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect("ws://127.0.0.1:8123/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": token})
            if (await ws.receive_json()).get("type") != "auth_ok":
                print("авторизация WS не прошла")
                return
            st = await stats(ws, [f"kommunalka:{gid}_gas_consumption", f"kommunalka:{pid}_energy_consumption"])
        w = await get_weather(session)
    gas_daily = st.get(f"kommunalka:{gid}_gas_consumption") or []
    power_daily = st.get(f"kommunalka:{pid}_energy_consumption") or []
    temps = {date.fromisoformat(k): v for k, v in w["days"].items()}
    fc = {date.fromisoformat(k): v for k, v in w["forecast"].items()}
    print(f"погода: {len(temps)} дней с {min(temps)} по {max(temps)}, прогноз {len(fc)} дн. → .storage/kommunalka.weather")
    print(f"ряды: газ {len(gas_daily)} дн. ({gas_daily[0][0] if gas_daily else '-'} – {gas_daily[-1][0] if gas_daily else '-'}), "
          f"свет {len(power_daily)} дн.")

    cache = json.load(open(f"/config/.storage/kommunalka.{ids['gas']}.osv", encoding="utf-8"))["data"]
    osv_months = {k: m for k, m in ((k, osv.build_month(v.get("row") or {}, v.get("rates"), v.get("groups")))
                                    for k, v in cache["months"].items()) if m}
    today = datetime.now(TZ).date()
    g = analysis.gas({"daily": gas_daily, "osv_months": osv_months}, temps, fc, {}, today)
    c = g["cache"]
    fit = c.get("fit") or {}
    print(f"газ, модель 365 дн.: T_base {fit.get('t_base')} °C, CV(RMSE) {fit.get('cv_rmse')} %, R² {fit.get('r2')}, дней {fit.get('n')}")
    for label, s in (c.get("seasons") or {}).items():
        print(f"   сезон {label}: T_base {s['t_base']}, CV {s['cv_rmse']} %, R² {s['r2']}, дней {s['n']}")
    print("   изменение без погоды, %:", (c.get("change") or {}).get("percent"))
    print("   доля отопления за год, %:", (g.get("split_year") or {}).get("heating_share"),
          "| дней месяца по модели:", (g.get("weather_month") or {}).get("model_days"))
    print("   прогон аномалий по истории (в год):", c.get("backtest"), "| нет газа в мороз (в год):", c.get("backtest_rules"))
    print("   свежие аномалии:", [e["date"] + "/" + e["rule"] for e in g.get("anomalies") or []],
          "| правила:", [e["rule"] + "/" + e["date"] for e in g.get("rule_events") or []])
    rec = g.get("reconcile") or {}
    print(f"   сверка ОСВ: месяцев {rec.get('checked')}, расходятся {rec.get('mismatched')}:",
          [(m["period"], m["percent"]) for m in rec.get("mismatches") or []])

    reading_dates = {d for d, v in power_daily}
    p = analysis.power({"daily": power_daily, "reading_dates": reading_dates, "months": []}, temps, {}, today)
    pc = p["cache"]
    sf = pc.get("summer_fit") or {}
    print(f"свет: фон дома {p.get('baseload_w')} Вт, рост: {p.get('growth')}; "
          f"лето CDD: T_base {sf.get('t_base')}, CV {sf.get('cv_rmse')} %, R² {sf.get('r2')}")
    print("   прогон аномалий по истории (в год):", pc.get("backtest"))
    print("   свежие аномалии:", [e["date"] + "/" + e["rule"] for e in p.get("anomalies") or []],
          "| правила:", [e["rule"] + "/" + e["date"] for e in p.get("rule_events") or []])

    snap = {"utility": "gas", "daily": gas_daily, **analysis.for_alerts(g)}
    print("газ: сработали бы (без баланса и прогноза):", [x.key for x in alerts.rules(snap, {}, today)])
    snap = {"utility": "power", **analysis.for_alerts(p)}
    print("свет: сработали бы (без баланса и прогноза):", [x.key for x in alerts.rules(snap, {}, today)])


asyncio.run(main())
