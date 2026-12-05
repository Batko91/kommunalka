"""«Энергия»: добавить воду «Коммуналки» источником «Вода» (расход м³ + начисления как стоимость).

Запуск в контейнере homeassistant: docker exec homeassistant python3 /config/kommunalka_tools/add_water_energy.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
Перед сохранением кладёт копию настроек в /config/kommunalka_tools/energy_prefs_<дата>.json (не в git).
Другие источники не трогает. Повторный запуск ничего не дублирует. Печать — без ID.
Кабинет воды даёт одну цифру на месяц: точка ряда стоит на 1-м числе месяца.
"""
import asyncio
import json
import os
from datetime import datetime

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))


def water_entry() -> str | None:
    for e in json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))["data"]["entries"]:
        if e["domain"] == "kommunalka" and (e.get("data") or {}).get("utility") == "water":
            return e["entry_id"]
    return None


async def main() -> None:
    entry = water_entry()
    if not entry:
        print("записи «Вода» нет — добавлять нечего")
        return
    consumption = f"kommunalka:{entry.lower()}_water_consumption"
    cost = f"kommunalka:{entry.lower()}_accruals"
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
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

            ids = {s["statistic_id"]: s for s in (await call({"type": "recorder/list_statistic_ids",
                                                               "statistic_type": "sum"})).get("result") or []}
            for sid, label in ((consumption, "расход м³"), (cost, "начисления")):
                meta = ids.get(sid)
                print(f"ряд «{label}»:", "есть" if meta else "НЕТ", "| единица:", (meta or {}).get("statistics_unit_of_measurement"))
            if consumption not in ids:
                print("ряда расхода нет — ничего не меняю")
                return

            prefs = (await call({"type": "energy/get_prefs"})).get("result") or {}
            sources = list(prefs.get("energy_sources") or [])
            print("источники сейчас:", [s.get("type") for s in sources])
            if any(s.get("stat_energy_from") == consumption for s in sources):
                print("вода «Коммуналки» уже есть в «Энергии» — ничего не меняю")
                return
            backup = f"{STAGE}/energy_prefs_{datetime.now():%Y%m%d_%H%M}.json"
            json.dump(prefs, open(backup, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            print("копия настроек «Энергии»:", backup.rsplit("/", 1)[-1])

            # Поля — как у газового источника (у них одна схема), лишние — пустые.
            gas = next((s for s in sources if s.get("type") == "gas"), {})
            water = {k: None for k in gas if k not in ("type", "stat_energy_from", "stat_cost")}
            water.update({"type": "water", "stat_energy_from": consumption, "stat_cost": cost,
                          "entity_energy_price": None, "number_energy_price": None})
            r = await call({"type": "energy/save_prefs", "energy_sources": sources + [water]})
            print("сохранение:", "OK" if r.get("success") else "ОШИБКА " + str((r.get("error") or {}).get("message"))[:200])

            back = (await call({"type": "energy/get_prefs"})).get("result") or {}
            print("источники после:", [s.get("type") for s in back.get("energy_sources") or []])
            val = (await call({"type": "energy/validate"})).get("result") or {}
            for i, src in enumerate(back.get("energy_sources") or []):
                issues = (val.get("energy_sources") or [[]] * (i + 1))[i] if i < len(val.get("energy_sources") or []) else []
                if src.get("type") == "water" or issues:
                    print(f"проверка «{src.get('type')}»:", [x.get("type") for x in issues] or "без замечаний")


asyncio.run(main())
