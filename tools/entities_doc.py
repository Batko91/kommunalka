"""Пересобрать docs/СУЩНОСТИ.md из translations/ru.json и en.json (ключи хаба — из hub_sensor.py).

    python -I -X utf8 tools/entities_doc.py
"""
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
comp = root / "custom_components" / "kommunalka"
ru = json.loads((comp / "translations/ru.json").read_text(encoding="utf-8"))["entity"]
en = json.loads((comp / "translations/en.json").read_text(encoding="utf-8"))["entity"]
hub = set(re.findall(r'key="([a-z_0-9]+)"', (comp / "hub_sensor.py").read_text(encoding="utf-8")))
TITLES = {"gas": "🔥 Газ (Hududgaz)", "power": "⚡ Свет (HET.uz)", "water": "💧 Вода (Сувсоз)"}
PLAT = {"sensor": "сенсор", "select": "выбор", "number": "число", "button": "кнопка"}
out = ["# Сущности «Коммуналки»", "",
       "Полный список сущностей по записям. Таблица собрана `tools/entities_doc.py` из `translations/ru.json` и `en.json` — названия те же, что в Home Assistant.",
       "", "**Источник:** «кабинет» — данные приходят из личного кабинета; «хаб» — считает сама интеграция (погода, модели, оповещения, сверка). "
       "Сенсоры хаба есть у каждой записи, но часть из них — только у газа или только у света. "
       "Сенсоры света `export_*` создаются, только если у счёта есть отдача в сеть (солнечные панели). "
       "Сущности ИИ (`ai_analysis`, `*_ai_plan`, `*_ai_forecast`, `ai_analyze`) появляются, только если ИИ включён в «Настроить» → «ИИ: разбор и план».", ""]
counts = {}
for u in ("gas", "power", "water"):
    rows = []
    for plat in ("sensor", "select", "number", "button"):
        for key, val in ru.get(plat, {}).items():
            if not key.startswith(u + "_"):
                continue
            short = key[len(u) + 1:]
            src = "хаб" if plat == "sensor" and short in hub else "кабинет"
            if u == "power" and short.startswith("export_"):
                src += ", только с солнечными панелями"
            if short.startswith("ai_"):
                src = "хаб, только с включённым ИИ"
                if short == "ai_forecast":
                    src += " и флажком «ИИ-прогноз рядом с нашим»"
            name = val.get("name", "").replace("{meter}", "")
            name_en = en.get(plat, {}).get(key, {}).get("name", "").replace("{meter}", "")
            rows.append(f"| `{short}` | {PLAT[plat]} | {name} | {name_en} | {src} |")
    counts[u] = len(rows)
    out += [f"## {TITLES[u]} — {len(rows)}", "", "| Ключ | Тип | Название | English | Источник |", "|---|---|---|---|---|", *rows, ""]
common = []
for plat in ("sensor", "select", "number", "button"):
    for key, val in ru.get(plat, {}).items():
        if key.split("_", 1)[0] in ("gas", "power", "water"):
            continue
        name = val.get("name", "")
        name_en = en.get(plat, {}).get(key, {}).get("name", "")
        common.append(f"| `{key}` | {PLAT[plat]} | {name} | {name_en} | хаб, только с включённым ИИ |")
if common:
    counts["common"] = len(common)
    out += [f"## 🤖 Общие (ИИ) — {len(common)}", "", "Одна на весь Home Assistant, не на запись.", "",
            "| Ключ | Тип | Название | English | Источник |", "|---|---|---|---|---|", *common, ""]
out += ["## Как найти сущность", "",
        "ID сущностей зависят от названия записи и могут содержать номер счёта или логин, поэтому в документации их нет. "
        "Найти: **Настройки → Устройства и службы → Коммуналка → запись → сущности**, или по атрибутам: у прогноза на 12 месяцев есть атрибуты `months`, `method`, `model`.", "",
        "Атрибуты-таблицы (история по месяцам, ОСВ, список оповещений, модель прогноза) в базу не пишутся (`_unrecorded_attributes`) — база не растёт.", ""]
(root / "docs" / "СУЩНОСТИ.md").write_text("\n".join(out), encoding="utf-8", newline="\n")
print(counts)
