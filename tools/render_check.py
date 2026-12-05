"""Офлайн-проверка панели «Коммуналка»: генератор на подставном .storage + рендер всех markdown.

Запуск (нужен jinja2, например в отдельном venv):
    python -I -X utf8 tools/render_check.py   # нужен jinja2 [--show]
Данные синтетические. Проверяется: генератор находит все сущности; все карточки ссылаются на
сущности из реестра; каждый markdown рендерится без ошибок и без «None» — и с полными данными,
и в состоянии «история ещё грузится» (все сенсоры unknown, атрибутов нет).
"""
import json
import os
import re
import runpy
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from jinja2.sandbox import ImmutableSandboxedEnvironment

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "kommunalka"
KEY = re.compile(r'(?:^\s+|Description\()key="([a-z0-9_]+)"', re.M)
SHOW = "--show" in sys.argv
EIDS = {"gas": "01TESTGASENTRY", "power": "01TESTPOWERENTRY", "water": "01TESTWATERENTRY"}
UTILS = ("gas", "power", "water")

keys = {u: KEY.findall((PKG / u / "sensor.py").read_text(encoding="utf-8")) for u in UTILS}
keys["gas"].append("osv")  # класс OsvSensor, не описание
HUB = re.compile(r'HubSensor\(key="([a-z0-9_]+)"(?:, utilities=\("(gas|power)",\))?')
for k, only in HUB.findall((PKG / "hub_sensor.py").read_text(encoding="utf-8")):
    for u in ((only,) if only else ("gas", "power")):
        keys[u].append(k)
for block in (PKG / "hub_sensor.py").read_text(encoding="utf-8").split("HubSensor(key=")[1:]:
    if '"water")' in block.split("value_fn")[0]:
        keys["water"].append(block.split('"')[1])
keys["water"] += ["reading_input_7", "send_reading"]  # поле показания (счётчик loc_id 7) и кнопка
AI_KEYS = ("ai_plan", "ai_forecast")
for _u in UTILS:
    keys[_u] += list(AI_KEYS)
GLOBAL_AI = {"kommunalka_ai_analysis": "sensor.kommunalka_ai_analysis",
             "kommunalka_ai_analyze": "button.kommunalka_ai_analyze"}
selects = {"osv_year", "osv_month"}


def entity_id(u: str, k: str) -> str:
    if k.startswith("reading_input_"):
        return f"number.{u}_{k}"
    if k == "send_reading":
        return f"button.{u}_{k}"
    return f"{'select' if k in selects else 'sensor'}.{u}_{k}"


def run_generator(with_ai: bool) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="kommunalka_ui_"))
    (tmp / "storage").mkdir()
    (tmp / "storage" / "core.config_entries").write_text(json.dumps({"data": {"entries": [
        {"domain": "kommunalka", "entry_id": EIDS[u], "data": {"utility": u}} for u in UTILS
    ] + [{"domain": "hududgaz_cabinet", "entry_id": "OLD", "data": {}}]}}), encoding="utf-8")
    ents = [{"platform": "kommunalka", "unique_id": f"{EIDS[u]}_{k}", "entity_id": entity_id(u, k)}
            for u in UTILS for k in list(keys[u]) + (sorted(selects) if u == "gas" else [])
            if with_ai or k not in AI_KEYS]
    if with_ai:
        ents += [{"platform": "kommunalka", "unique_id": uid, "entity_id": eid} for uid, eid in GLOBAL_AI.items()]
    (tmp / "storage" / "core.entity_registry").write_text(json.dumps({"data": {"entities": ents}}), encoding="utf-8")
    os.environ["KOMMUNALKA_STORAGE"] = str(tmp / "storage")
    os.environ["KOMMUNALKA_STAGE"] = str(tmp / "stage")
    runpy.run_path(str(ROOT / "tools" / "kommunalka_dashboard.py"), run_name="__main__")
    return json.loads((tmp / "stage" / "kommunalka_ui.json").read_text(encoding="utf-8"))


cfg_off = run_generator(False)
cfg = run_generator(True)

# ---- синтетические состояния ----
months_gas = [
    {"period": "2026-12", "name": "Декабрь 2026", "season": "winter", "units": 619.4, "cost": 788800.0,
     "last_year_units": 638.0, "so_far": 150.0, "basis": {"model": "weather"}, "temp": 4.3},
    {"period": "2027-04", "name": "Апрель 2027", "season": "summer", "units": 160.0, "cost": 230000.0,
     "last_year_units": None, "so_far": None, "basis": {"model": "weather"}, "temp": None},
]
months_power = [
    {"period": "2026-12", "name": "Декабрь 2026", "season": "all", "units": 410.2, "cost": 290000.0,
     "last_year_units": 455.0, "so_far": 80.0, "basis": {}},
    {"period": "2027-01", "name": "Январь 2027", "season": "all", "units": 470.0, "cost": 330000.0,
     "last_year_units": None, "so_far": None, "basis": {}},
]
years = {"2025": {"gas": [None] * 6 + [1.0] * 6, "accrued": [None] * 12, "paid": [10.0] * 12,
                  "kwh": [300.0] * 12, "sum": [200000.0] * 12, "meter_kwh": [305.0] * 12,
                  "total": {"gas": 6.0, "accrued": None, "paid": 120.0, "kwh": 3600.0, "sum": 2400000.0,
                            "meter_kwh": 3660.0}}}
osv = {"period": "2026-11", "year": 2026, "month": 11, "month_name": "Ноябрь", "saldo_in": 1000.5,
       "saldo_out": 2000.5, "status": "Кредитор", "gas": 563.0,
       "scales": [{"season": "winter", "label": "Социальная норма", "level": 1, "from": 0, "to": 500,
                   "price": 1000.0, "old": False,
                   "rows": [{"period": "11.2026", "m3": 500.0, "price": 1000.0, "sum": 500000.0}]}],
       "accrual_total": 1.0, "accrual_pok": 1.0, "accrual_standard": 0.0, "accrual_act": 0.0, "accrual_fine": 0.0,
       "repayment_total": 2.0, "repayment_munis": 0.0, "repayment_online": 2.0, "repayment_ticket": 0.0,
       "repayment_transfer": 0.0, "repayment_act": 0.0}
FULL = {
    "sensor.gas_balance": ("1000.5", {"status": "Кредитор"}),
    "sensor.gas_last_payment": ("100000", {"payments": [
        {"date": "2026-11-29", "time": "17:18", "amount": 100000, "source": "PAYNET"},
        {"date": "2026-10-05", "time": None, "amount": 300000, "source": None}]}),
    "sensor.gas_last_payment_date": ("2026-11-28T05:12:00+00:00", {}),
    "sensor.gas_meter_reading": ("15563", {"readings_total": 2, "readings": [
        {"date": "2026-11-28", "value": 15563.0, "consume": 20.5},
        {"date": "2026-11-27", "value": 15542.5, "consume": None}]}),
    "sensor.gas_meter_last_check": ("2026-12-01T00:00:00+00:00", {}),
    "sensor.gas_osv": ("Ноябрь 2026", {"osv": osv, "first_period": "2021-07"}),
    "sensor.gas_used_gas_this_month": ("150", {"years": years}),
    "sensor.gas_forecast_month_cost": ("788800", {}),
    "sensor.gas_forecast_year_gas": ("3700.5", {}),
    "sensor.gas_forecast_year_cost": ("4419800", {"months": months_gas, "trend": 1.017, "paid_12m": 1000000.0,
                                                  "avg_payment_12m": 83333.33, "balance_in_12m": -3177300.3,
                                                  "method": "weather", "model": {
                                                      "kind": "heat", "granularity": "day", "t_heat": 15.5,
                                                      "t_cool": None, "b": 2.0, "h": 0.8, "c": 0.0, "r2": 0.91,
                                                      "cv_rmse": 22.0, "n": 730, "from": "2024-12-05",
                                                      "to": "2026-12-04", "level": 0.82, "recent": True, "bill_ratio": None,
                                                      "check": {"months": 12, "wape": 19.4, "year": 12.7,
                                                                "old_wape": 18.1, "old_year": 16.9,
                                                                "weather_wape": 9.5, "weather_year": 2.1}}}),
    "sensor.gas_balance_enough_until": ("2026-12-01", {"months": 0}),
    "sensor.gas_recommended_payment": ("349000", {}),
    "sensor.gas_tariff_price": ("1000", {"season_now": "winter", "tier_now": 1, "used_this_month": 150.0,
                                         "winter": "0–500 м³: 1000", "summer": "0–100 м³: 1000",
                                         "winter_months": ["Январь", "Декабрь"],
                                         "tariff_history": [{"season": "winter", "from": "2024-01", "to": "2026-11",
                                                             "tiers": "0–500 м³: 1000"}]}),
    "sensor.gas_tariff_remaining": ("350", {}),
    "sensor.gas_readings_daily": ("20.85", {"from": "2026-11-22", "to": "2026-11-28", "days": 7}),
    "sensor.power_forecast_month_cost": ("290000", {}),
    "sensor.power_forecast_year_energy": ("5200", {}),
    "sensor.power_forecast_year_cost": ("3600000", {"months": months_power, "trend": 0.97, "paid_12m": 3000000.0,
                                                    "avg_payment_12m": 250000.0, "balance_in_12m": -500000.0,
                                                    "tiers": "0–200 кВт·ч: 600; от 200 кВт·ч: 800",
                                                    "method": "weather", "model": {
                                                        "kind": "both", "granularity": "day", "t_heat": 12.0,
                                                        "t_cool": 24.0, "b": 9.0, "h": 0.3, "c": 0.6, "r2": 0.64,
                                                        "cv_rmse": 30.0, "n": 600, "from": "2025-04-01",
                                                        "to": "2026-12-04", "level": 1.03, "recent": False, "bill_ratio": 0.977,
                                                        "check": None}}),
    "sensor.power_balance_enough_until": ("unknown", {"months": None}),
    "sensor.power_recommended_payment": ("300000", {}),
    "sensor.power_current_tariff_price": ("600", {"tiers_from_month": "2026-11", "month_kwh": 80.0,
                                                  "kwh_to_next_step": 120.0, "steps": [
                                                      {"from_kwh": 0.0, "to_kwh": 200.0, "price": 600.0},
                                                      {"from_kwh": 200.0, "to_kwh": None, "price": 800.0}]}),
    "sensor.power_history_loaded_to": ("2026-12-04", {"years": years, "first_month": "2021-01"}),
    "sensor.power_export_year": ("317.5", {"months": [{"month": "2026-10", "taken_kwh": 500, "exported_kwh": 210},
                                                      {"month": "2026-11", "taken_kwh": 600, "exported_kwh": None}]}),
    "sensor.power_year_payments": ("1000000", {"last_payments": [
        {"date": "2026-11-02", "amount": 500000.0, "source": "Click"}]}),
    "sensor.power_month_to_date_year_ago": ("70", {"from": "2026-12-01", "to": "2026-12-04", "prev_from": "2025-12-01",
                                                   "prev_to": "2025-12-04", "kwh": 80.0, "prev_kwh": 70.0,
                                                   "change_pct": 14.3, "cost": 48000.0, "prev_cost": 42000.0}),
    "sensor.power_year_to_date_year_ago": ("5000", {"from": "2026-01-01", "to": "2026-12-04", "prev_from": "2025-01-01",
                                                    "prev_to": "2025-12-04", "kwh": 5100.0, "prev_kwh": 5000.0,
                                                    "change_pct": 2.0, "cost": 3e6, "prev_cost": 2.9e6}),
    # ---- вода ----
    "sensor.water_meter_reading": ("12", {"history": [
        {"date": "2026-05-19", "value": 900.0, "status": "Штатные показания"},
        {"date": "2026-10-09", "value": 950.0, "status": "Снятие счетчика"},
        {"date": "2026-10-09", "value": 0.0, "status": "Установка счетчика"},
        {"date": "2026-11-04", "value": 12.0, "status": "Штатные показания"}],
        "intervals": [{"from": "2026-05-19", "to": "2026-10-09", "m3": 50.0, "days": 143},
                      {"from": "2026-10-09", "to": "2026-11-04", "m3": 12.0, "days": 26}],
        "meters": [], "last_reading_date": "2026-11-04", "reading_due": False}),
    "sensor.water_year_water": ("70", {"months": [
        {"period": "2026-11", "m3_total": 7.0, "tariff": 2128.0, "charged": 14896.0, "paid": 20000.0, "closing": 5000.0},
        {"period": "2026-12", "m3_total": 6.0, "tariff": 3472.0, "charged": 20832.0, "paid": 0.0, "closing": -15832.0}]}),
    "sensor.water_forecast_year_cost": ("250000", {"months": [
        {"period": "2026-12", "name": "Декабрь 2026", "season": "all", "units": 6.0, "cost": 20832.0,
         "last_year_units": 6.5, "so_far": 6.0, "basis": {}}], "trend": 1.02, "paid_12m": 200000.0,
        "avg_payment_12m": 16666.0, "balance_in_12m": -40000.0, "tariff": {"tiers": "от 0 м³: 3 472"}}),
    "sensor.water_forecast_month_cost": ("20832", {}),
    "sensor.water_recommended_payment": ("22000", {}),
    "sensor.water_balance_enough_until": ("2027-01-10", {}),
    "sensor.water_forecast_year_water": ("72", {}),
    "sensor.water_alerts_active": ("1", {"alerts": [
        {"key": "water:stale:2026-12", "level": "important", "title": "Вода: передайте показания",
         "message": "В декабре показания счётчика воды ещё не передавали.", "since": "2026-12-20T09:00:00",
         "acked": False}], "history": [
        {"time": "2026-12-20T09:00", "utility": "water", "kind": "stale", "level": "important",
         "title": "Вода: передайте показания", "message": "…", "key": "water:stale:2026-12"}]}),
    # ---- хаб: оповещения, модели, погода ----
    "sensor.gas_alerts_active": ("1", {"alerts": [
        {"key": "gas:debt:2026-12", "level": "critical", "title": "Газ: долг", "message": "Долг 100 000 сум.",
         "since": "2026-12-05T10:00", "acked": False}],
        "history": [{"time": "2026-12-05T10:00", "utility": "gas", "kind": "debt", "level": "critical",
                     "title": "Газ: долг", "message": "…", "key": "gas:debt:2026-12"}]}),
    "sensor.power_alerts_active": ("0", {"alerts": [], "history": [
        {"time": "2026-12-04T09:00", "utility": "power", "kind": "stale", "level": "info",
         "title": "Свет: данные не обновляются", "message": "…", "key": "power:stale:2026-12-04"}]}),
    "sensor.gas_login_ok": ("ok", {}), "sensor.power_login_ok": ("login_required", {}),
    "sensor.gas_penalty_estimate": ("0", {}), "sensor.power_penalty_estimate": ("1200", {}),
    "sensor.gas_anomaly_last": ("2025-02-11", {"backtest_per_year": {"2025": 1}}),
    "sensor.power_anomaly_last": ("unknown", {"backtest_per_year": {}}),
    "sensor.gas_reconcile_last": ("0.0", {"period": "2026-11", "checked": 31, "mismatched": 0, "mismatches": []}),
    "sensor.power_reconcile_last": ("unknown", {"checked": 0}),
    "sensor.gas_weather_temperature": ("3.4", {"date": "2026-12-04", "history_from": "2021-03-01",
                                               "history_days": 2105, "forecast": {"2026-12-05": 2.1, "2026-12-06": -1.5}}),
    "sensor.gas_model_heat_rate": ("1.12", {"seasons": {"2025/26": {"t_base": 22.0, "h": 1.1, "b": 2.5,
                                                                   "cv_rmse": 25.3, "n": 361}}}),
    "sensor.gas_model_balance_temp": ("22.0", {}), "sensor.gas_model_base_load": ("2.5", {}),
    "sensor.gas_model_error": ("26.3", {}), "sensor.gas_normalized_year": ("3600", {}),
    "sensor.gas_change_without_weather": ("-16.5", {}), "sensor.gas_forecast_month_weather": ("640", {}),
    "sensor.gas_heating_month": ("120", {}), "sensor.gas_base_month": ("12.5", {}),
    "sensor.gas_heating_share_year": ("84.4", {}),
    "sensor.gas_navien_gas_per_hour": ("0.85", {"flame_entity": "binary_sensor.navien_flame", "hours": 210.5}),
    "sensor.gas_flame_hours_yesterday": ("9.5", {}),
    "sensor.power_baseload": ("631", {"now_w": 1306.0, "before_w": 631.0, "year_ago_w": 1066.0, "rising": False}),
    "sensor.power_cooling_rate": ("1.1", {"t_base": 24.5}),
    "sensor.kommunalka_ai_analysis": ("2026-12-07T08:30:00+05:00", {
        "summary": "Декабрь холоднее нормы, газ идёт по плану.", "important": True,
        "important_text": "Свет: до второй ступени осталось 20 кВт·ч.",
        "utilities": {"gas": {"comment": "Холоднее нормы на 2 °C.", "tier_note": "До конца нормы 350 м³.",
                              "tips": ["Ночью 18 °C"]}},
        "warnings": ["Свет: ИИ ошибся в числах"], "error": "", "running": False}),
    "sensor.gas_ai_plan": ("620.4", {"plan_sum": 790000.0, "per_day_units": 18.2, "tier_note": "x",
                                     "comment": "c", "tips": []}),
    "sensor.gas_ai_forecast": ("640", {"ai_year_units": 3900.0, "ai_why": "Холодный декабрь.", "forecast_note": "",
                                       "our_month_units": 619.4, "our_year_units": 3700.5}),
    "sensor.power_ai_forecast": ("unknown", {"ai_year_units": None, "ai_why": "", "forecast_note": "ИИ ошибся в числах",
                                             "our_month_units": 410.2, "our_year_units": 5200.0}),
}


def as_timestamp(v, default=None):
    try:
        return datetime.fromisoformat(v).timestamp()
    except Exception:  # noqa: BLE001
        return default


def float_f(v, default=None):
    try:
        return float(v)
    except Exception:  # noqa: BLE001
        return default


def env_for(states: dict, today: datetime | None = None) -> ImmutableSandboxedEnvironment:
    env = ImmutableSandboxedEnvironment()
    env.globals["now"] = lambda: today or datetime.now()
    env.filters["float"] = float_f
    env.filters["timestamp_custom"] = lambda t, f: datetime.fromtimestamp(t, timezone.utc).strftime(f)
    env.globals.update(states=lambda e: states.get(e, ("unknown", {}))[0],
                       state_attr=lambda e, a: states.get(e, ("", {}))[1].get(a),
                       as_timestamp=as_timestamp)
    return env


def walk(node, path=""):
    """Все карточки панели вместе с путём «вкладка / секция»."""
    if isinstance(node, dict):
        if "type" in node and ("content" in node or "entity" in node or "entities" in node):
            yield path, node
        for k, v in node.items():
            yield from walk(v, path + "/" + str(node.get("title") or k) if k in ("views", "sections", "cards") else path)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v, path)


errors: list[str] = []
known = ({entity_id(u, k) for u in UTILS for k in keys[u]} | {entity_id("gas", k) for k in selects}
         | set(GLOBAL_AI.values()))
cards = list(walk(cfg))
used: set[str] = set()
for where, card in cards:
    for ref in [card.get("entity")] + [x.get("entity") for x in card.get("entities", []) if isinstance(x, dict)]:
        if ref and not ref.startswith("kommunalka:"):
            used.add(ref)
            if ref not in known:
                errors.append(f"{where}: ссылка на неизвестную сущность {ref}")
    if card.get("type") == "markdown":
        for ref in re.findall(r"'((?:sensor|select)\.[a-z0-9_]+)'", card["content"]):
            used.add(ref)
            if ref not in known:
                errors.append(f"{where}: в шаблоне неизвестная сущность {ref}")

rendered = 0
for label, states, today in (("полные данные", FULL, None), ("история грузится", {}, None),
                             ("5 декабря", FULL, datetime(2027, 12, 5, 12, 0))):
    env = env_for(states, today)
    for where, card in cards:
        if card.get("type") != "markdown":
            continue
        try:
            out = env.from_string(card["content"]).render()
        except Exception as err:  # noqa: BLE001
            errors.append(f"[{label}] {where} «{card.get('title')}»: {type(err).__name__}: {err}")
            continue
        rendered += 1
        for bad in ("None", "{{", "{%"):
            if bad in out:
                errors.append(f"[{label}] {where} «{card.get('title')}»: в выводе «{bad}»")
        if SHOW and label == "полные данные":
            print("=" * 20, where, card.get("title") or "")
            print(out)

egg = [c for _, c in cards if c.get("type") == "markdown" and "ACDC.uz" in c["content"]]
if not egg or "ACDC.uz" in env_for(FULL, datetime(2027, 6, 1)).from_string(egg[0]["content"]).render():
    errors.append("пасхалка: «ACDC.uz» должна показываться на «Сводке» только 5 декабря")
elif "ACDC.uz" not in env_for(FULL, datetime(2027, 12, 5)).from_string(egg[0]["content"]).render():
    errors.append("пасхалка: 5 декабря не показалась")
if "ai" not in [v.get("path") for v in cfg["views"]]:
    errors.append("нет вкладки «ИИ» при включённом ИИ")
if "ai" in [v.get("path") for v in cfg_off["views"]]:
    errors.append("вкладка «ИИ» есть при выключенном ИИ")
if len(cfg_off["views"]) != len(cfg["views"]) - 1:
    errors.append("при выключенном ИИ изменилось что-то кроме вкладки «ИИ»")
print("вкладки:", [v["title"] for v in cfg["views"]])
print(f"карточек: {len(cards)}; отрисовано markdown: {rendered}; сущностей задействовано: {len(used)} из {len(known)}")
print("не на панели:", sorted(known - used))
for e in errors:
    print("ОШИБКА", e)
print(f"\n{len(errors)} ошибок")
sys.exit(1 if errors else 0)
