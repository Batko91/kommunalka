"""Живая проверка панели «Коммуналка» и ссылок на старые сущности. Без значений в выводе.

Запуск в контейнере homeassistant (после apply_ui.py):
    docker exec homeassistant python3 /config/kommunalka_tools/live_check.py
Токен HA — временный файл /config/kommunalka_tools/ha_token (удалить сразу после запуска).
1) Каждый markdown панели рендерится шаблонизатором самого HA (render_template): ошибок нет,
   в тексте нет «None». 2) Где ещё упоминаются сущности hududgaz_cabinet / het_uz
   (автоматизации, скрипты, сцены, другие панели) — только имя файла и число упоминаний.
"""
import asyncio
import glob
import json
import os

import aiohttp

STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
OLD_PANELS = {"lovelace.hududgaz", "lovelace.hududgaz_gas", "lovelace.het_uz"}  # hududgaz_gas — панель «Газ», созданная через API


def old_entities() -> set[str]:
    reg = json.load(open("/config/.storage/core.entity_registry", encoding="utf-8"))["data"]["entities"]
    return {r["entity_id"] for r in reg if r.get("platform") in ("hududgaz_cabinet", "het_uz")}


def references(ids: set[str]) -> dict[str, int]:
    files = [f"/config/{n}" for n in ("automations.yaml", "scripts.yaml", "scenes.yaml", "configuration.yaml")]
    files += [p for p in glob.glob("/config/.storage/lovelace*") if os.path.basename(p) not in OLD_PANELS]
    files += glob.glob("/config/packages/**/*.yaml", recursive=True)
    out: dict[str, int] = {}
    for path in files:
        if not os.path.isfile(path):
            continue
        text = open(path, encoding="utf-8", errors="replace").read()
        count = sum(text.count(e) for e in ids)
        if count:
            out[path.replace("/config/", "")] = count
    return out


def markdowns(node):
    if isinstance(node, dict):
        if node.get("type") == "markdown" and "content" in node:
            yield node.get("title") or "(без заголовка)", node["content"]
        for v in node.values():
            yield from markdowns(v)
    elif isinstance(node, list):
        for v in node:
            yield from markdowns(v)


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
                    if msg.get("id") == n and msg.get("type") == "result":
                        return msg

            cfg = (await call({"type": "lovelace/config", "url_path": "kommunalka-panel"})).get("result") or {}
            cards = list(markdowns(cfg))
            bad = []
            for title, content in cards:
                n += 1
                sid = n
                await ws.send_json({"id": sid, "type": "render_template", "template": content,
                                    "report_errors": True, "strict": False, "timeout": 10})
                result = None
                while result is None:
                    msg = await ws.receive_json()
                    if msg.get("id") != sid:
                        continue
                    if msg.get("type") == "result" and not msg.get("success"):
                        result = {"error": (msg.get("error") or {}).get("message", "?")}
                    elif msg.get("type") == "event":
                        result = msg.get("event") or {}
                await call({"type": "unsubscribe_events", "subscription": sid})
                text = str(result.get("result", ""))
                if result.get("error"):
                    bad.append(f"{title}: ошибка шаблона: {str(result['error'])[:150]}")
                elif "None" in text:
                    bad.append(f"{title}: в выводе «None»")
            print(f"вкладок {len(cfg.get('views', []))}, markdown отрисовано HA: {len(cards)}, с проблемами: {len(bad)}")
            for b in bad:
                print("  ", b)
    refs = references(old_entities())
    print("упоминания старых сущностей вне старых панелей:", refs or "нет")


asyncio.run(main())
