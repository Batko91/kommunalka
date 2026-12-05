"""Состояние записей «Коммуналки» и их сущностей — без значений и ID (в них № счёта/логин).

Запуск в контейнере homeassistant: docker exec homeassistant python3 /config/kommunalka_tools/check_entities.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
Печатает: состояние записи, сколько сущностей, ключи сущностей в unknown/unavailable.
"""
import asyncio
import json
import os

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))


async def main() -> None:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    utility = {
        e["entry_id"]: (e.get("data") or {}).get("utility")
        for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]
        if e["domain"] == "kommunalka"
    }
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
                        return msg.get("result")

            entries = await call({"type": "config_entries/get", "domain": "kommunalka"}) or []
            regs = [r for r in await call({"type": "config/entity_registry/list"}) or [] if r.get("platform") == "kommunalka"]
            states = {s["entity_id"]: s for s in await call({"type": "get_states"}) or []}
            for e in entries:
                eid = e["entry_id"]
                mine = [r for r in regs if r.get("config_entry_id") == eid]
                bad, restored = [], 0
                for r in mine:
                    key = str(r.get("unique_id", ""))[len(eid) + 1:]
                    st = states.get(r["entity_id"])
                    if st is None or st["state"] in ("unknown", "unavailable"):
                        bad.append(key + ("" if st is None else "=" + st["state"][:5]))
                    if st and (st.get("attributes") or {}).get("restored"):
                        restored += 1
                print(f"{utility.get(eid)}: запись {e.get('state')}, сущностей {len(mine)}, "
                      f"отключено {sum(1 for r in mine if r.get('disabled_by'))}, восстановленных {restored}")
                print("   без значения:", sorted(bad) or "нет")


asyncio.run(main())
