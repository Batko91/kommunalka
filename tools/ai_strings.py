"""Тексты ИИ-разбора во всех файлах переводов (strings.json — английский). Запуск: python -I -X utf8 tools/ai_strings.py

Повторный запуск безопасен: ключи перезаписываются теми же значениями."""
import json
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "kommunalka"
UTILITIES = ("gas", "power", "water")
T = {
    "ru": {
        "kind": "ИИ: важное",
        "menu": "ИИ: разбор и план",
        "step": {
            "title": "ИИ: разбор, план и ИИ-прогноз",
            "description": (
                "Дополнительная функция. ИИ в выбранный срок разбирает расход газа, света и воды, составляет план "
                "на месяц (чтобы не уйти на дорогую ступень тарифа) и даёт советы.\n\n"
                "**Что уходит в ИИ:** расход по месяцам за 2 года, начисления, оплаты, баланс и долг, наш прогноз, "
                "ступени тарифа и остаток соцнормы, температура и прогноз погоды, активные оповещения и необычный "
                "расход, дата показаний воды, отдача в сеть.\n**Не уходит никогда:** номер лицевого счёта, ФИО, адрес, логины "
                "и пароли, серийный номер счётчика.\n\n"
                "Сначала добавьте в Home Assistant ИИ-помощника — например, интеграцию Anthropic (ключ API вводится "
                "там) — и в её настройках поднимите «Максимум токенов» до 8000. Очистите поле — функция выключится."
            ),
            "data": {
                "entity": "Какой ИИ отвечает (пусто — выключено)",
                "frequency": "Как часто разбирать",
                "forecast": "ИИ-прогноз рядом с нашим",
            },
        },
        "abort": "В этом Home Assistant нет службы ai_task.generate_data (нужен 2025.8 или новее).",
        "freq": {"day": "Каждый день", "week": "Раз в неделю (с понедельника)",
                 "month": "Раз в месяц (с 3-го числа)", "manual": "Только по кнопке"},
        "analysis": "ИИ: разбор",
        "plan": "ИИ: план месяца",
        "forecast": "ИИ-прогноз на месяц",
        "button": "Разобрать сейчас (ИИ)",
        "service": {"name": "ИИ: разобрать сейчас",
                    "description": "Попросить ИИ разобрать расходы и составить план сейчас (как кнопка «Разобрать сейчас»). "
                                   "Платный запрос к выбранному ИИ."},
    },
    "en": {
        "kind": "AI: important",
        "menu": "AI: analysis and plan",
        "step": {
            "title": "AI: analysis, plan and AI forecast",
            "description": (
                "Optional feature. On the chosen schedule the AI reviews gas, power and water use, makes a plan for "
                "the month (to stay below the next, more expensive tariff step) and gives tips.\n\n"
                "**Sent to the AI:** monthly use for 2 years, charges, payments, balance and debt, our forecast, "
                "tariff steps and the remaining social norm, temperature and weather forecast, active alerts and "
                "unusual use, the water reading date, export to the grid.\n**Never sent:** account number, full name, address, logins and "
                "passwords, meter serial number.\n\n"
                "First add an AI assistant to Home Assistant — for example the Anthropic integration (the API key "
                "goes there) — and raise its «Maximum tokens» to 8000. Clear the field to turn the feature off."
            ),
            "data": {
                "entity": "AI assistant (empty — off)",
                "frequency": "How often",
                "forecast": "AI forecast next to ours",
            },
        },
        "abort": "This Home Assistant has no ai_task.generate_data action (2025.8 or newer is needed).",
        "freq": {"day": "Every day", "week": "Weekly (from Monday)", "month": "Monthly (from the 3rd)",
                 "manual": "Button only"},
        "analysis": "AI: analysis",
        "plan": "AI: month plan",
        "forecast": "AI forecast for the month",
        "button": "Analyze now (AI)",
        "service": {"name": "AI: analyze now",
                    "description": "Ask the AI to review usage and make a plan now (same as the «Analyze now» button). "
                                   "A paid request to the chosen AI."},
    },
}


def apply(data: dict, t: dict) -> None:
    data["selector"]["kinds"]["options"]["ai"] = t["kind"]
    data["selector"]["ai_frequency"] = {"options": t["freq"]}
    data["options"]["step"]["init"]["menu_options"]["ai"] = t["menu"]
    data["options"]["step"]["ai"] = t["step"]
    data["options"].setdefault("abort", {})["no_ai_task"] = t["abort"]
    ent = data["entity"]
    ent["sensor"]["ai_analysis"] = {"name": t["analysis"]}
    for u in UTILITIES:
        ent["sensor"][f"{u}_ai_plan"] = {"name": t["plan"]}
        ent["sensor"][f"{u}_ai_forecast"] = {"name": t["forecast"]}
    ent.setdefault("button", {})["ai_analyze"] = {"name": t["button"]}
    data["services"]["ai_analyze"] = t["service"]


for name, lang in (("strings.json", "en"), ("translations/en.json", "en"), ("translations/ru.json", "ru")):
    path = PKG / name
    data = json.loads(path.read_text(encoding="utf-8"))
    apply(data, T[lang])
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("обновлено:", name)
