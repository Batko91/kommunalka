"""ИИ в живом HA (REST, с ПК): сущности ИИ, служба и разбор — только числа и да/нет, без значений.

    python -I -X utf8 tools/ai_live_check.py <файл с токеном HA> [--press]
Адрес HA — переменная HA_URL (по умолчанию http://homeassistant.local:8123); токен не печатается.
--press — ОДИН платный разбор (кнопка «Разобрать сейчас»). Только по слову владельца.
Печатает: сколько сущностей ИИ, есть ли служба, есть ли разбор и ошибка, какие пути ушли в ИИ вне списка разрешённых.
"""
import importlib.util
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "ai_digest", ROOT / "custom_components" / "kommunalka" / "core" / "ai_digest.py")
digest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(digest)
TOKEN = Path(sys.argv[1]).read_text(encoding="utf-8-sig").strip()


def call(method: str, path: str, body=None, timeout: int = 30):
    req = urllib.request.Request(
        BASE + path, method=method, data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8")
        return json.loads(raw) if raw else None


def ai_entities() -> dict[str, list[dict]]:
    ents = [s for s in call("GET", "/api/states")
            if s["entity_id"].split(".")[0] in ("sensor", "button")
            and "ИИ" in str(s["attributes"].get("friendly_name", ""))]
    return {
        "analysis": [s for s in ents if s["attributes"].get("device_class") == "timestamp"],
        "button": [s for s in ents if s["entity_id"].startswith("button.")],
        "other": [s for s in ents if s["entity_id"].startswith("sensor.")
                  and s["attributes"].get("device_class") != "timestamp"],
    }


kinds = ai_entities()
print("сущностей ИИ:", {k: len(v) for k, v in kinds.items()})
services = {d["domain"]: d["services"] for d in call("GET", "/api/services")}
print("служба kommunalka.ai_analyze:", "ai_analyze" in services.get("kommunalka", {}))
print("служба ai_task.generate_data:", "generate_data" in services.get("ai_task", {}))

if "--press" in sys.argv:
    if not kinds["button"]:
        sys.exit("кнопки ИИ нет — ИИ не включён")
    before = kinds["analysis"][0]["state"] if kinds["analysis"] else None
    print("разбор… (до 4 мин)")
    try:
        call("POST", "/api/services/button/press", {"entity_id": kinds["button"][0]["entity_id"]}, timeout=240)
    except urllib.error.HTTPError as err:
        print("кнопка: HTTP", err.code)
    except TimeoutError:
        print("кнопка: ответ дольше 4 мин — смотрю состояние")
    for _ in range(24):
        kinds = ai_entities()
        a = kinds["analysis"][0] if kinds["analysis"] else None
        if a and (a["state"] != before or a["attributes"].get("error")) and not a["attributes"].get("running"):
            break
        time.sleep(10)

for s in kinds["analysis"]:
    a = s["attributes"]
    sent = set(a.get("sent_keys") or [])
    print("разбор есть:", s["state"] not in ("unknown", "unavailable"), "| вывод не пустой:", bool(a.get("summary")),
          "| важно:", bool(a.get("important")), "| замечаний:", len(a.get("warnings") or []),
          "| услуг в ответе:", len(a.get("utilities") or {}))
    err_text = a.get("error")
    print("ошибка:", re.sub(r"\d", "#", str(err_text)) if err_text else "нет")
    print("ушло путей:", len(sent), "| вне списка разрешённых:", sorted(sent - digest.ALLOWED_PATHS))
for s in kinds["other"]:
    print(s["entity_id"].split(".")[1].split("_")[0], "— число есть:", s["state"] not in ("unknown", "unavailable"))
