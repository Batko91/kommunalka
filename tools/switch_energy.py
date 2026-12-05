"""«Энергия»: заменить ряды старых интеграций на ряды «Коммуналки» (тот же ряд, новый entry_id).

Запуск в контейнере homeassistant: docker exec homeassistant python3 /config/kommunalka_tools/switch_energy.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
Перед сохранением кладёт копию настроек в /config/kommunalka_tools/energy_prefs_<дата>.json (не в git).
Меняются только строки, точно равные ID старых рядов; остальное не трогается. Печать — без ID.
"""
import asyncio
import json
import os
from datetime import datetime

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
SERIES = {
    ("hududgaz_cabinet", "gas"): ("gas_consumption", "accruals", "payments"),
    ("het_uz", "power"): ("energy_consumption", "energy_cost", "billed_energy", "payments"),
}


def mapping() -> dict[str, tuple[str, str]]:
    ids: dict[str, str] = {}
    for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]:
        if e["domain"] in ("hududgaz_cabinet", "het_uz"):
            ids.setdefault(e["domain"], e["entry_id"])
        elif e["domain"] == "kommunalka" and (e.get("data") or {}).get("utility"):
            ids.setdefault("kommunalka_" + e["data"]["utility"], e["entry_id"])
    out: dict[str, tuple[str, str]] = {}
    for (old_domain, utility), series in SERIES.items():
        old, new = ids.get(old_domain), ids.get("kommunalka_" + utility)
        if old and new:
            for s in series:
                out[f"{old_domain}:{old.lower()}_{s}"] = (f"kommunalka:{new.lower()}_{s}", f"{utility}/{s}")
    return out


def replace(node, table, hits):
    if isinstance(node, dict):
        return {k: replace(v, table, hits) for k, v in node.items()}
    if isinstance(node, list):
        return [replace(v, table, hits) for v in node]
    if isinstance(node, str) and node in table:
        new, label = table[node]
        hits[label] = hits.get(label, 0) + 1
        return new
    return node


async def main() -> None:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    table = mapping()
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

            prefs = (await call({"type": "energy/get_prefs"})).get("result") or {}
            backup = f"{STAGE}/energy_prefs_{datetime.now():%Y%m%d_%H%M}.json"
            json.dump(prefs, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            print("копия настроек «Энергии»:", backup.rsplit("/", 1)[-1])
            hits: dict[str, int] = {}
            changed = {k: replace(v, table, hits) for k, v in prefs.items() if isinstance(v, list)}
            changed = {k: v for k, v in changed.items() if v != prefs[k]}
            if not changed:
                print("заменять нечего (старых рядов в «Энергии» нет)")
                return
            print("замены:", hits)
            r = await call({"type": "energy/save_prefs", **changed})
            print("сохранение:", "OK" if r.get("success") else "ОШИБКА " + str((r.get("error") or {}).get("message"))[:150])
            back = json.dumps((await call({"type": "energy/get_prefs"})).get("result") or {})
            left = sum(1 for old in table if old in back)
            new = sum(1 for nw, _ in table.values() if nw in back)
            print(f"проверка: старых рядов осталось {left}, новых в настройках {new}")


asyncio.run(main())
