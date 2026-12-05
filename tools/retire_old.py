"""Выключить прежние интеграции газа и света — обратимо. Без --apply только показывает план.

Запуск в контейнере homeassistant:
    docker exec homeassistant python3 /config/kommunalka_tools/retire_old.py [--apply]
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
--apply: записи hududgaz_cabinet и het_uz → «отключено пользователем» (config_entries/disable),
старые панели газа и света убираются из бокового меню (show_in_sidebar: false).
Вернуть: включить записи в «Устройства и службы», панели — в «Панели» → показать в меню.
Удаление (записи, панели, статистика) — отдельно и только по слову владельца.
"""
import asyncio
import os
import sys

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
OLD_DOMAINS = ("hududgaz_cabinet", "het_uz")
OLD_PANEL_PREFIXES = ("hududgaz", "het-uz", "het_uz")
APPLY = "--apply" in sys.argv


async def main() -> None:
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

            def ok(r: dict) -> str:
                return "OK" if r.get("success") else "ОШИБКА " + str((r.get("error") or {}).get("message"))[:120]

            for domain in OLD_DOMAINS:
                entries = (await call({"type": "config_entries/get", "domain": domain})).get("result") or []
                for e in entries:
                    print(f"запись {domain}: состояние {e.get('state')}, отключена: {e.get('disabled_by') or 'нет'}")
                    if APPLY and not e.get("disabled_by"):
                        r = await call({"type": "config_entries/disable", "entry_id": e["entry_id"], "disabled_by": "user"})
                        print(f"   отключить: {ok(r)}")
            panels = (await call({"type": "lovelace/dashboards/list"})).get("result") or []
            for p in panels:
                if not str(p.get("url_path", "")).startswith(OLD_PANEL_PREFIXES):
                    continue
                print(f"панель /{p['url_path']} «{p.get('title')}»: в меню {p.get('show_in_sidebar')}")
                if APPLY and p.get("show_in_sidebar"):
                    r = await call({"type": "lovelace/dashboards/update", "dashboard_id": p["id"], "show_in_sidebar": False})
                    print(f"   убрать из меню: {ok(r)}")
            if not APPLY:
                print("(пробный прогон: ничего не изменено; для выполнения — --apply)")


asyncio.run(main())
