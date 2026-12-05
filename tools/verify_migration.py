"""Сверка: ряды статистики старых интеграций и «Коммуналки» помесячно. Без сумм в выводе.

Запуск в контейнере homeassistant: docker exec homeassistant python3 /config/kommunalka_tools/verify_migration.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
Пары: hududgaz_cabinet:* → kommunalka:* (газ), het_uz:* → kommunalka:* (свет), ряд тот же.
Печать: «ряд: месяцев старый/новый, совпало N из M» и номера месяцев с расхождением > 0,5 %.
"""
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
TZ = timezone(timedelta(hours=5))
SERIES = {
    ("hududgaz_cabinet", "gas"): ("gas_consumption", "accruals", "payments"),
    ("het_uz", "power"): ("energy_consumption", "energy_cost", "billed_energy", "payments"),
}
TOLERANCE = 0.005


def month_of(start) -> str:
    if isinstance(start, (int, float)):
        moment = datetime.fromtimestamp(start / 1000, timezone.utc)
    else:
        moment = datetime.fromisoformat(str(start))
    return moment.astimezone(TZ).strftime("%Y-%m")


def entry_ids() -> dict[str, str]:
    out: dict[str, str] = {}
    for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]:
        if e["domain"] in ("hududgaz_cabinet", "het_uz"):
            out.setdefault(e["domain"], e["entry_id"])
        elif e["domain"] == "kommunalka" and (e.get("data") or {}).get("utility"):
            out.setdefault("kommunalka_" + e["data"]["utility"], e["entry_id"])
    return out


async def main() -> None:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    ids = entry_ids()
    pairs = []
    for (old_domain, utility), series in SERIES.items():
        old, new = ids.get(old_domain), ids.get("kommunalka_" + utility)
        if not old or not new:
            print(f"{utility}: нет записи {'старой' if not old else 'новой'} — пропускаю")
            continue
        for s in series:
            pairs.append((f"{utility}/{s}", f"{old_domain}:{old.lower()}_{s}", f"kommunalka:{new.lower()}_{s}"))
    this_month = datetime.now(TZ).strftime("%Y-%m")
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect("ws://127.0.0.1:8123/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": token})
            if (await ws.receive_json()).get("type") != "auth_ok":
                print("авторизация WS не прошла")
                return
            await ws.send_json({
                "id": 1, "type": "recorder/statistics_during_period",
                "start_time": "2014-01-01T00:00:00+05:00",
                "statistic_ids": [x for _, o, n in pairs for x in (o, n)],
                "period": "month", "types": ["change"],
            })
            while True:
                msg = await ws.receive_json()
                if msg.get("id") == 1:
                    break
            if not msg.get("success"):
                print("ошибка запроса статистики:", (msg.get("error") or {}).get("message"))
                return
            data = msg["result"]
    for label, old_id, new_id in pairs:
        old = {month_of(r["start"]): r.get("change") or 0.0 for r in data.get(old_id, [])}
        new = {month_of(r["start"]): r.get("change") or 0.0 for r in data.get(new_id, [])}
        months = sorted(set(old) | set(new))
        bad = []
        for m in months:
            a, b = old.get(m), new.get(m)
            if a is None or b is None or abs(a - b) > max(0.01, TOLERANCE * max(abs(a), abs(b))):
                bad.append(m + (" (текущий)" if m == this_month else ""))
        print(f"{label}: месяцев {len(old)}/{len(new)}, совпало {len(months) - len(bad)} из {len(months)}"
              + (f"; расходятся: {', '.join(bad[:12])}{' …' if len(bad) > 12 else ''}" if bad else ""))


asyncio.run(main())
