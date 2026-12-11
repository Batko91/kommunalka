"""Проверка мастеров «Коммуналки» через REST, без сохранения: открыть → посмотреть → закрыть.

    python -I -X utf8 tools/flow_check.py
Адрес HA — переменная HA_URL, токен — файл из HA_TOKEN_FILE (по умолчанию ha_token.txt); токен не печатается. Печатаются только типы
шагов, имена полей и коды ошибок. Сеть кабинетов не трогается: пасхалка отвечает до входа,
формы «Перенастроить» и «Оповещения» только открываются и закрываются.
"""
import json
import os
import urllib.request

BASE = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
TOKEN = open(os.environ.get("HA_TOKEN_FILE", "ha_token.txt"), encoding="utf-8-sig").read().strip()


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(BASE + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else {}


def fields(step: dict) -> list[str]:
    return [f.get("name") for f in step.get("data_schema") or []]


def show(label: str, step: dict) -> None:
    print(f"{label}: type={step.get('type')} step={step.get('step_id')} fields={fields(step)} "
          f"errors={step.get('errors')} menu={step.get('menu_options')} reason={step.get('reason')}")


entries = {e["entry_id"]: e for e in call("GET", "/api/config/config_entries/entry?domain=kommunalka")}
print("записей kommunalka:", len(entries), "| состояния:", sorted(e.get("state") for e in entries.values()))

# 1) пасхалка в газе, свете и воде и неверный номер газа (до обращения к кабинетам)
for label, steps, body in (
    ("пасхалка (gas_login)", ("gas", "gas_login"), {"username": "ACDC.uz", "password": "x"}),
    ("неверный номер (gas_phone)", ("gas", "gas_phone"), {"phone": "+998 90 123", "password": "x"}),
    ("пасхалка (power)", ("power",), {"login": "ACDC.uz", "password": "x"}),
    ("пасхалка (water)", ("water",), {"account": "ACDC.uz"}),
):
    flow = call("POST", "/api/config/config_entries/flow", {"handler": "kommunalka", "show_advanced_options": False})
    fid = flow["flow_id"]
    for menu_step in steps:
        step = call("POST", f"/api/config/config_entries/flow/{fid}", {"next_step_id": menu_step})
    show(f"  {steps[-1]} до ввода", step)
    step = call("POST", f"/api/config/config_entries/flow/{fid}", body)
    show(label, step)
    call("DELETE", f"/api/config/config_entries/flow/{fid}")

# 2) перенастройка и опции каждой записи
for eid in entries:
    flow = call("POST", "/api/config/config_entries/flow",
                {"handler": "kommunalka", "show_advanced_options": False, "entry_id": eid})
    show("перенастроить", flow)
    if flow.get("flow_id") and flow.get("type") in ("form", "menu"):
        call("DELETE", f"/api/config/config_entries/flow/{flow['flow_id']}")
    opt = call("POST", "/api/config/config_entries/options/flow", {"handler": eid, "show_advanced_options": False})
    show("  опции", opt)
    if opt.get("type") == "menu":
        opt = call("POST", f"/api/config/config_entries/options/flow/{opt['flow_id']}", {"next_step_id": "alerts"})
        show("  опции → оповещения", opt)
    if opt.get("flow_id"):
        call("DELETE", f"/api/config/config_entries/options/flow/{opt['flow_id']}")
print("готово: все формы закрыты без сохранения")
