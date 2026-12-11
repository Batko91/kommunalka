"""У каждой сущности есть подпись во всех файлах переводов. python -I tests/test_translations.py"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402
from _load import check, finish  # noqa: E402

PKG = _load.ROOT
KEY = re.compile(r'(?:^\s+|Description\()(?:translation_key|key)="([a-z0-9_]+)"', re.M)
ATTR = re.compile(r'_attr_translation_key = "([a-z0-9_]+)"')


def keys(path: Path, prefix: str) -> set[str]:
    text = path.read_text(encoding="utf-8")
    return {f"{prefix}_{k}" for k in KEY.findall(text)} | set(ATTR.findall(text))


sensors = (keys(PKG / "gas" / "sensor.py", "gas") | keys(PKG / "power" / "sensor.py", "power")
           | keys(PKG / "water" / "sensor.py", "water"))
selects = set(ATTR.findall((PKG / "gas" / "select.py").read_text(encoding="utf-8")))
check("сенсоров найдено (20 газ + 28 свет, из них 3 отдачи в сеть, + 19 вода)", len(sensors), 67)
HUB = re.compile(r'HubSensor\(key="([a-z0-9_]+)"(?:, utilities=\("(gas|power)",\))?')
hub = set()
for key, only in HUB.findall((PKG / "hub_sensor.py").read_text(encoding="utf-8")):
    hub |= {f"{u}_{key}" for u in ((only,) if only else ("gas", "power"))}
for block in (PKG / "hub_sensor.py").read_text(encoding="utf-8").split("HubSensor(key=")[1:]:
    if '"water")' in block.split("value_fn")[0]:
        hub.add("water_" + block.split('"')[1])
check("сенсоров хаба (5×2 + 13 газ + 2 свет + 3 вода)", len(hub), 28)
sensors |= hub
for name in ("strings.json", "translations/ru.json", "translations/en.json"):
    data = json.loads((PKG / name).read_text(encoding="utf-8"))
    ent = data["entity"]
    missing = sorted(k for k in sensors if "name" not in ent.get("sensor", {}).get(k, {}))
    missing += sorted(k for k in selects if "name" not in ent.get("select", {}).get(k, {}))
    check(f"{name}: у всех сущностей есть подпись", missing, [])
    check(f"{name}: шаги входа", sorted(data["config"]["step"]), ["captcha", "gas", "gas_login", "gas_phone", "power",
                                                      "reconfigure", "user", "water", "water_code", "water_pin",
                                                      "water_reauth"])
    check(f"{name}: газ — по логину или по телефону", sorted(data["config"]["step"]["gas"]["menu_options"]),
          ["gas_login", "gas_phone"])
    check(f"{name}: поля входа газа", (sorted(data["config"]["step"]["gas_login"]["data"]),
                                       sorted(data["config"]["step"]["gas_phone"]["data"])),
          (["password", "username"], ["password", "phone"]))
    check(f"{name}: неверный номер", "invalid_phone" in data["config"]["error"], True)
    check(f"{name}: меню", sorted(data["config"]["step"]["user"]["menu_options"]), ["gas", "power", "water"])
    check(f"{name}: поле и кнопка воды", ("name" in ent.get("number", {}).get("water_reading_input", {}),
          "name" in ent.get("button", {}).get("water_send_reading", {})), (True, True))
    check(f"{name}: действие воды", "send_water_reading" in data["services"], True)
    check(f"{name}: шаги опций", sorted(data["options"]["step"]), ["ai", "alerts", "init", "polling"])
    check(f"{name}: меню опций", sorted(data["options"]["step"]["init"]["menu_options"]), ["ai", "alerts", "polling"])
    check(f"{name}: виды оповещений", len(data["selector"]["kinds"]["options"]), 13)
    ai_keys = ["ai_analysis"] + [f"{u}_ai_{k}" for u in ("gas", "power", "water") for k in ("plan", "forecast")]
    check(f"{name}: сущности ИИ", [k for k in ai_keys if "name" not in ent.get("sensor", {}).get(k, {})], [])
    check(f"{name}: кнопка ИИ", "name" in ent.get("button", {}).get("ai_analyze", {}), True)
    check(f"{name}: кнопка «Газ: войти заново»", "name" in ent.get("button", {}).get("gas_relogin", {}), True)
    check(f"{name}: действие ИИ", "ai_analyze" in data["services"], True)
    check(f"{name}: частоты ИИ", sorted(data["selector"]["ai_frequency"]["options"]), ["day", "manual", "month", "week"])
    check(f"{name}: нет службы ai_task", "no_ai_task" in data["options"].get("abort", {}), True)
    check(f"{name}: пасхалка", "ACDC.uz" in data["config"]["error"]["acdc"], True)
finish()
