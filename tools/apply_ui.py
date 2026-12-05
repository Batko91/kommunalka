"""Поставить панель «Коммуналка» через WebSocket API HA (без перезапуска).

Запуск в контейнере homeassistant ПОСЛЕ генератора tools/kommunalka_dashboard.py
(он кладёт kommunalka_ui.json в /config/kommunalka_tools):
    docker exec homeassistant python3 /config/kommunalka_tools/apply_ui.py
Токен — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
Старые панели «Газ» и «Электроэнергия» не трогает. Печатает только успех или ошибку.
"""
import asyncio
import json
import os

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
URL_PATH = "kommunalka-panel"  # в url_path панели HA обязателен дефис


async def main() -> None:
    token = open(f"{STAGE}/ha_token", encoding="utf-8-sig").read().strip()
    cfg = json.load(open(f"{STAGE}/kommunalka_ui.json", encoding="utf-8"))
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect("ws://127.0.0.1:8123/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": token})
            auth = await ws.receive_json()
            if auth.get("type") != "auth_ok":
                print("авторизация WS:", auth.get("type"))
                return
            counter = 0

            async def call(payload: dict) -> dict:
                nonlocal counter
                counter += 1
                payload["id"] = counter
                await ws.send_json(payload)
                while True:
                    msg = await ws.receive_json()
                    if msg.get("id") == counter:
                        return msg

            def report(label: str, r: dict) -> bool:
                err = r.get("error") or {}
                ok = bool(r.get("success"))
                print(f"{label}: {'OK' if ok else 'ОШИБКА ' + str(err.get('code')) + ' ' + str(err.get('message'))[:120]}")
                return ok

            r = await call({"type": "lovelace/dashboards/list"})
            if not any(d.get("url_path") == URL_PATH for d in r.get("result", [])):
                if not report("создать панель «Коммуналка»", await call({
                    "type": "lovelace/dashboards/create", "url_path": URL_PATH, "title": "Коммуналка",
                    "icon": "mdi:home-lightning-bolt", "show_in_sidebar": True, "require_admin": False,
                })):
                    return
            else:
                print("панель «Коммуналка» уже есть — обновляю содержимое")
            report(f"содержимое панели ({len(cfg.get('views', []))} вкладок)", await call(
                {"type": "lovelace/config/save", "url_path": URL_PATH, "config": cfg}))
            back = await call({"type": "lovelace/config", "url_path": URL_PATH})
            same = (back.get("result") or {}).get("views") == cfg.get("views")
            print("проверка: сохранённое совпадает с файлом" if same else "проверка: сохранённое НЕ совпадает с файлом")


asyncio.run(main())
