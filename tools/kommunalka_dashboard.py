"""Панель «Коммуналка» (газ + свет) для Home Assistant. Только stdlib.

Запуск ВНУТРИ контейнера homeassistant при работающем HA:
    docker exec homeassistant python3 /config/kommunalka_tools/kommunalka_dashboard.py
Только читает /config/.storage и кладёт конфигурацию панели в /config/kommunalka_tools/kommunalka_ui.json;
применяет её tools/apply_ui.py через WebSocket API (без перезапуска).
ID сущностей и статистик ищутся здесь по записям kommunalka (data.utility = gas/power):
номеров счетов, логинов и сумм в файлах проекта нет.
Пути можно подменить переменными KOMMUNALKA_STORAGE / KOMMUNALKA_STAGE (офлайн-проверка render_check.py).
"""

from __future__ import annotations

import json
import os
import sys

STORAGE = os.environ.get("KOMMUNALKA_STORAGE", "/config/.storage")
STAGE = os.environ.get("KOMMUNALKA_STAGE") or os.path.dirname(os.path.abspath(__file__))
OUT = "kommunalka_ui.json"
DOMAIN = "kommunalka"
NAMES = {"gas": "Газ", "power": "Свет", "water": "Вода"}
UNIT = {"gas": "м³", "power": "кВт·ч", "water": "м³"}
MONTHS = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
          "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
# ключи сенсоров прогноза, у которых в названии ресурс
KEY = {
    "gas": {"month_units": "forecast_month_gas", "year_units": "forecast_year_gas"},
    "power": {"month_units": "forecast_month_energy", "year_units": "forecast_year_energy"},
    "water": {"month_units": "month_water", "year_units": "forecast_year_water"},
}


def load(name: str) -> dict | None:
    path = os.path.join(STORAGE, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def entries() -> dict[str, str]:
    """{'gas': entry_id, 'power': entry_id, 'water': entry_id} — первая запись каждого типа (воды может не быть)."""
    out: dict[str, str] = {}
    for e in (load("core.config_entries") or {}).get("data", {}).get("entries", []):
        if e.get("domain") == DOMAIN and e.get("data", {}).get("utility") in ("gas", "power", "water"):
            out.setdefault(e["data"]["utility"], e["entry_id"])
    return out


ENTRIES: dict[str, str] = {}
REG: dict[str, str] = {}  # unique_id → entity_id


def E(utility: str, key: str) -> str:  # noqa: N802 — коротко, используется очень часто
    uid = f"{ENTRIES[utility]}_{key}"
    if uid not in REG:
        sys.exit(f"нет сущности «{NAMES[utility]}»: {key} (загружена ли новая версия интеграции?)")
    return REG[uid]


def exists(utility: str, key: str) -> bool:
    """Есть ли сущность (например, сенсоры отдачи в сеть — только у счетов с солнечными панелями)."""
    return utility in ENTRIES and f"{ENTRIES[utility]}_{key}" in REG


def S(utility: str, series: str) -> str:  # noqa: N802
    return f"{DOMAIN}:{ENTRIES[utility].lower()}_{series}"


def has(utility: str) -> bool:
    return utility in ENTRIES


def present() -> list[str]:
    return [u for u in ("gas", "power", "water") if has(u)]


def attr_sum(attr: str) -> str:
    """Jinja: сложить списки-атрибуты сенсора «Активных оповещений» всех подключённых ресурсов."""
    return "(" + " + ".join(f"(state_attr('{E(u, 'alerts_active')}', '{attr}') or [])" for u in present()) + ")"


# Jinja-хелперы: n — число с пробелами, k — с одним знаком, m2 — с двумя, d — ISO-дата как ДД.ММ.ГГГГ,
# dt — дата/время сущности, dd — дата из состояния сенсора-даты (пусто → «дольше 2 лет»), pct — % со знаком
MACROS = (
    "{%- macro n(v) -%}{{ '—' if v is none else ('{:,.0f}'.format(v) | replace(',', ' ')) }}{%- endmacro -%}"
    "{%- macro k(v) -%}{{ '—' if v is none else ('{:,.1f}'.format(v) | replace(',', ' ')) }}{%- endmacro -%}"
    "{%- macro m2(v) -%}{{ '—' if v is none else ('{:,.2f}'.format(v) | replace(',', ' ')) }}{%- endmacro -%}"
    "{%- macro d(v) -%}{{ '' if not v else (v[8:10] ~ '.' ~ v[5:7] ~ '.' ~ v[0:4]) }}{%- endmacro -%}"
    "{%- macro dt(e) -%}{%- set t = as_timestamp(states(e), none) -%}"
    "{{ '—' if t is none else (t | timestamp_custom('%d.%m.%Y')) }}{%- endmacro -%}"
    "{%- macro dd(e) -%}{%- set v = states(e) -%}"
    "{{ (v[8:10] ~ '.' ~ v[5:7] ~ '.' ~ v[0:4]) if v and v[4:5] == '-' else 'дольше 2 лет' }}{%- endmacro -%}"
    "{%- macro pct(v) -%}{{ '—' if v is none else (('+' if v > 0 else '') ~ v ~ ' %') }}{%- endmacro -%}"
)


def md(content: str, title: str | None = None, **extra) -> dict:
    card = {"type": "markdown", "content": content, **extra}
    if title:
        card["title"] = title
    return card


def month_graph(title: str, statistic: str, days: int = 2200, period: str = "month") -> dict:
    return {
        "type": "statistics-graph",
        "title": title,
        "entities": [{"entity": statistic}],
        "period": period,
        "chart_type": "bar",
        "stat_types": ["change"],
        "days_to_show": days,
        "hide_legend": True,
    }


def year_table(title: str, entity: str, series: str, fmt: str) -> str:
    """Таблица: месяцы вниз, годы вправо (последние 6 лет с данными) — из атрибута years."""
    return (
        MACROS
        + "{%- set y = state_attr('@H@', 'years') or {} -%}"
        "{%- set ns = namespace(ys=[]) -%}"
        "{%- for x in y | list | sort -%}"
        "{%- if y[x]['@S@'] | reject('none') | list | count > 0 -%}{%- set ns.ys = ns.ys + [x] -%}{%- endif -%}"
        "{%- endfor -%}"
        "{%- set ys = ns.ys[-6:] -%}"
        "{%- set mn = ['Янв','Фев','Мар','Апр','Май','Июн','Июл','Авг','Сен','Окт','Ноя','Дек'] -%}"
        "{%- if ys %}\n**" + title + "**\n\n"
        "| |{% for x in ys %} {{ x }} |{% endfor %}\n"
        "|:--|{% for x in ys %}--:|{% endfor %}\n"
        "{%- for i in range(12) %}\n"
        "| {{ mn[i] }} |{% for x in ys %} {{ @F@(y[x]['@S@'][i]) }} |{% endfor %}\n"
        "{%- endfor %}\n"
        "| **Год** |{% for x in ys %} **{{ @F@(y[x]['total']['@S@']) }}** |{% endfor %}\n"
        "{%- else %}\nИстория ещё загружается…\n{%- endif %}"
    ).replace("@H@", entity).replace("@S@", series).replace("@F@", fmt)


# ---------------- «Сводка» ----------------

def summary_view() -> dict:
    gas = {
        "type": "entities",
        "title": "Газ",
        "icon": "mdi:fire",
        "entities": [
            {"entity": E("gas", "balance"), "name": "Баланс"},
            {"entity": E("gas", "balance_enough_until"), "name": "Баланса хватит до", "format": "date"},
            {"entity": E("gas", "forecast_month_gas"), "name": "Расход за месяц (прогноз)"},
            {"entity": E("gas", "forecast_month_cost"), "name": "Начисление за месяц (прогноз)"},
            {"entity": E("gas", "recommended_payment"), "name": "Платить в месяц"},
            {"entity": E("gas", "meter_reading"), "name": "Показание счётчика"},
            {"entity": E("gas", "meter_last_check"), "name": "Дата показания", "format": "date"},
        ],
    }
    power = {
        "type": "entities",
        "title": "Свет",
        "icon": "mdi:flash",
        "entities": [
            {"entity": E("power", "balance"), "name": "Баланс"},
            {"entity": E("power", "balance_enough_until"), "name": "Баланса хватит до", "format": "date"},
            {"entity": E("power", "forecast_month_energy"), "name": "Расход за месяц (прогноз)"},
            {"entity": E("power", "forecast_month_cost"), "name": "Начисление за месяц (прогноз)"},
            {"entity": E("power", "recommended_payment"), "name": "Платить в месяц"},
            {"entity": E("power", "last_crawl_reading"), "name": "Показание счётчика"},
            {"entity": E("power", "last_crawl_date"), "name": "Дата показания"},
        ],
    }
    w = has("water")
    total = (
        MACROS
        + "{%- macro row(label, g, p, w) -%}"
        "| {{ label }} | {{ n(g) }} | {{ n(p) }} |" + (" {{ n(w) }} |" if w else "")
        + " **{{ n(none if g is none and p is none and w is none else (g or 0) + (p or 0) + (w or 0)) }}** |"
        "{%- endmacro -%}"
        "| | Газ | Свет |" + (" Вода |" if w else "") + " Всего |\n|:--|--:|--:|" + ("--:|" if w else "") + "--:|\n"
        "{{ row('Начисление за этот месяц (прогноз)', states('@GM@') | float(none), states('@PM@') | float(none), @WM@) }}\n"
        "{{ row('Начисления на 12 месяцев (прогноз)', states('@GY@') | float(none), states('@PY@') | float(none), @WY@) }}\n"
        "{{ row('Оплачено за последние 12 месяцев', state_attr('@GY@', 'paid_12m'), state_attr('@PY@', 'paid_12m'), @WP@) }}\n"
        "{{ row('Платить в месяц, чтобы хватило на год', states('@GR@') | float(none), states('@PR@') | float(none), @WR@) }}\n"
        "| Баланса хватит до | {{ dd('@GE@') }} | {{ dd('@PE@') }} |" + (" {{ dd('@WE@') }} |" if w else "") + " |\n"
        "\n<small>Суммы в сумах. Прогноз — по истории каждого кабинета (вкладка «Прогноз»).</small>"
        "{%- if now().strftime('%m-%d') == '12-05' %}\n\n🎂 **Сегодня день рождения «Коммуналки»** — "
        "5 декабря 2026 газ и свет впервые встретились в одной интеграции. Сделано в ACDC.uz ⚡"
        "{%- endif %}"
    )
    for tag, (u, key) in {
        "@GM@": ("gas", "forecast_month_cost"), "@PM@": ("power", "forecast_month_cost"),
        "@GY@": ("gas", "forecast_year_cost"), "@PY@": ("power", "forecast_year_cost"),
        "@GR@": ("gas", "recommended_payment"), "@PR@": ("power", "recommended_payment"),
        "@GE@": ("gas", "balance_enough_until"), "@PE@": ("power", "balance_enough_until"),
    }.items():
        total = total.replace(tag, E(u, key))
    water_vals = {
        "@WM@": "states('@X@') | float(none)".replace("@X@", E("water", "forecast_month_cost")) if w else "none",
        "@WY@": "states('@X@') | float(none)".replace("@X@", E("water", "forecast_year_cost")) if w else "none",
        "@WP@": "state_attr('@X@', 'paid_12m')".replace("@X@", E("water", "forecast_year_cost")) if w else "none",
        "@WR@": "states('@X@') | float(none)".replace("@X@", E("water", "recommended_payment")) if w else "none",
        "@WE@": E("water", "balance_enough_until") if w else "",
    }
    for tag, value in water_vals.items():
        total = total.replace(tag, value)
    return {
        "title": "Сводка",
        "path": "summary",
        "icon": "mdi:home-lightning-bolt",
        "cards": [md(total, "Итого: " + " + ".join(NAMES[u].lower() for u in present())), gas, power]
        + ([water_summary_card()] if w else []),
    }


# ---------------- «Газ»: ОСВ как на сайте + обзор ----------------

def gas_header_card() -> str:
    """Баланс со статусом, последний платёж и последнее показание с датами."""
    return (
        MACROS
        + "{%- set b = states('@BAL@') | float(none) -%}"
        "{%- set st = state_attr('@BAL@', 'status') -%}"
        "{%- set p = (state_attr('@LP@', 'payments') or [none])[0] -%}"
        "Баланс{{ ' (' ~ st ~ ')' if st }}\n"
        "# {{ m2(b) }} сум\n\n"
        "| | |\n|:--|--:|\n"
        "| Последний платёж | **{{ n(states('@LP@') | float(none)) }} сум** |\n"
        "| Дата платежа | {{ (d(p.date) ~ (' ' ~ p.time if p.time else '')) if p else dt('@LPD@') }}"
        "{{ ' · ' ~ p.source if p and p.source }} |\n"
        "| Последнее показание | **{{ n(states('@MR@') | float(none)) }} м³** |\n"
        "| Дата показания | {{ dt('@MLC@') }} |"
    ).replace("@BAL@", E("gas", "balance")).replace("@LP@", E("gas", "last_payment")).replace(
        "@LPD@", E("gas", "last_payment_date")).replace("@MR@", E("gas", "meter_reading")).replace(
        "@MLC@", E("gas", "meter_last_check"))


def gas_osv_card() -> str:
    """Страница ОСВ выбранного месяца — из атрибута osv сенсора «ОСВ за выбранный месяц»."""
    return (
        MACROS
        + "{%- set o = state_attr('@OSV@', 'osv') -%}"
        "{%- set fp = state_attr('@OSV@', 'first_period') -%}"
        "{%- if not o %}\n## {{ states('@OSV@') }}\n\nНет данных за этот месяц."
        "{% if fp %} История в кабинете — с {{ fp[5:7] }}.{{ fp[0:4] }}.{% endif %}\n"
        "{%- else %}\n"
        "## **{{ o.month_name }}** {{ o.year }}\n\n"
        "| | |\n|:--|--:|\n"
        "| Сальдо начало | **{{ m2(o.saldo_in) }}** сум |\n"
        "| Кон. сальдо | **{{ m2(o.saldo_out) }}** сум |\n\n"
        "### Начисления: {{ m2(o.accrual_total) }} сум\n\n"
        "**Расход газа: {{ n(o.gas) }} м³**\n"
        "{%- for s in o.scales %}\n\n"
        "<ha-icon icon=\"{{ 'mdi:snowflake' if s.season == 'winter' else 'mdi:white-balance-sunny' }}\"></ha-icon> "
        "**{{ s.label }}**{% if not s.old %} · {{ s.level }}-шкала {{ s.from }}–{{ s.to }} м³{% endif %}"
        "{%- for r in s.rows %}<br>[Период: {{ r.period }}] {{ n(r.m3) }} м³ × {{ n(r.price) }} сум"
        " = **{{ n(r.sum) }} сум**{%- endfor %}"
        "{%- endfor %}\n\n"
        "| | |\n|:--|--:|\n"
        "| По показанию | {{ m2(o.accrual_pok) }} сум |\n"
        "| По норме | {{ m2(o.accrual_standard) }} сум |\n"
        "| По актам | {{ m2(o.accrual_act) }} сум |"
        "{%- if o.accrual_fine %}\n| Пеня | {{ m2(o.accrual_fine) }} сум |{%- endif %}\n\n"
        "### Всего оплачено: {{ m2(o.repayment_total) }} сум\n\n"
        "| | |\n|:--|--:|\n"
        "| МУНИС | {{ m2(o.repayment_munis) }} сум |\n"
        "| Эл.Платежи | {{ m2(o.repayment_online) }} сум |\n"
        "| Квитанция | {{ m2(o.repayment_ticket) }} сум |"
        "{%- if o.repayment_transfer %}\n| Перевод | {{ m2(o.repayment_transfer) }} сум |{%- endif %}"
        "{%- if o.repayment_act %}\n| По актам | {{ m2(o.repayment_act) }} сум |{%- endif %}\n"
        "{%- endif %}"
    ).replace("@OSV@", E("gas", "osv"))


def gas_month_tile(name: str, selected: bool) -> dict:
    """Кнопка месяца; у выбранного — своя иконка и цвет (видна только одна из пары)."""
    month = E("gas", "osv_month")
    act = {
        "action": "perform-action",
        "perform_action": "select.select_option",
        "target": {"entity_id": month},
        "data": {"option": name},
    }
    return {
        "type": "tile",
        "entity": month,
        "name": name,
        "hide_state": True,
        "icon": "mdi:calendar-check" if selected else "mdi:calendar-blank-outline",
        "color": "deep-orange" if selected else "disabled",
        "tap_action": act,
        "icon_tap_action": act,
        "grid_options": {"columns": 4, "rows": 1},
        "visibility": [{"condition": "state", "entity": month, ("state" if selected else "state_not"): name}],
    }


def gas_view() -> dict:
    now = {
        "type": "entities",
        "title": "Газ сейчас (веб-кабинет)",
        "entities": [
            {"entity": E("gas", "balance"), "name": "Баланс"},
            {"entity": E("gas", "accrued_this_month"), "name": "Начислено за месяц"},
            {"entity": E("gas", "paid_this_month"), "name": "Оплачено за месяц"},
            {"entity": E("gas", "used_gas_this_month"), "name": "Расход за месяц"},
            {"entity": E("gas", "readings_daily"), "name": "Расход в сутки (7 дней)"},
            {"entity": E("gas", "tariff_price"), "name": "Цена м³ сейчас"},
            {"entity": E("gas", "tariff_tier_limit"), "name": "Граница текущей ступени"},
            {"entity": E("gas", "tariff_remaining"), "name": "До следующей ступени"},
        ],
    }
    return {
        "title": "Газ",
        "path": "gas",
        "icon": "mdi:fire",
        "type": "sections",
        "max_columns": 3,
        "sections": [
            {
                "type": "grid",
                "cards": [
                    {"type": "heading", "heading": "ОСВ — оборотно-сальдовая ведомость", "icon": "mdi:wallet-outline"},
                    {
                        "type": "tile",
                        "entity": E("gas", "osv_year"),
                        "name": "Год",
                        "icon": "mdi:calendar-range",
                        "hide_state": True,
                        "features": [{"type": "select-options"}],
                        "features_position": "inline",
                        "grid_options": {"columns": 12},
                    },
                    *[gas_month_tile(name, sel) for name in MONTHS for sel in (True, False)],
                    md(gas_header_card(), grid_options={"columns": 12}),
                ],
            },
            {"type": "grid", "cards": [md(gas_osv_card(), grid_options={"columns": 12})]},
            {
                "type": "grid",
                "cards": [
                    {"type": "heading", "heading": "Сейчас и по месяцам", "icon": "mdi:fire"},
                    {**now, "grid_options": {"columns": 12}},
                    {**month_graph("Расход газа по месяцам, м³", S("gas", "gas_consumption")), "grid_options": {"columns": 12}},
                    {**month_graph("Начислено по месяцам, сум", S("gas", "accruals")), "grid_options": {"columns": 12}},
                    {**month_graph("Оплачено по месяцам, сум", S("gas", "payments")), "grid_options": {"columns": 12}},
                ],
            },
        ],
    }


# ---------------- «Свет» ----------------

def power_compare_row(label: str, key: str, prev: str, change: str | None, entity: str, fmt: str) -> str:
    diff = "{{ pct(state_attr(e, '" + change + "')) }}" if change else ""
    return (
        "| " + label + " | {{ " + fmt + "(state_attr(e, '" + key + "')) }} | {{ "
        + fmt + "(state_attr(e, '" + prev + "')) }} | " + diff + " |\n"
    ).replace("state_attr(e,", "state_attr('" + entity + "',")


def power_compare_card() -> str:
    em, ey = E("power", "month_to_date_year_ago"), E("power", "year_to_date_year_ago")
    period = (
        "{{ d(state_attr('@X@','from')) }} – {{ d(state_attr('@X@','to')) }} против "
        "{{ d(state_attr('@X@','prev_from')) }} – {{ d(state_attr('@X@','prev_to')) }}"
    )
    return (
        MACROS
        + "{%- if state_attr('" + em + "', 'to') %}\n"
        "Месяц: " + period.replace("@X@", em) + "  \n"
        "Год: " + period.replace("@X@", ey) + "\n\n"
        "| | Сейчас | Год назад | Разница |\n"
        "|:--|--:|--:|--:|\n"
        + power_compare_row("Месяц, кВт·ч", "kwh", "prev_kwh", "change_pct", em, "k")
        + power_compare_row("Месяц, сум", "cost", "prev_cost", None, em, "n")
        + power_compare_row("С начала года, кВт·ч", "kwh", "prev_kwh", "change_pct", ey, "k")
        + power_compare_row("С начала года, сум", "cost", "prev_cost", None, ey, "n")
        + "{%- else %}\nИстория ещё загружается…\n{%- endif %}"
    )


def power_export_months_card() -> str:
    """Таблица «взято / передано в сеть» по месяцам этого года — как график отдачи на сайте HET.uz."""
    ey = E("power", "export_year")
    return (
        MACROS
        + "{%- set ms = state_attr('" + ey + "', 'months') or [] -%}"
        "{%- if ms %}\n"
        "| Месяц | Взято из сети, кВт·ч | Передано в сеть, кВт·ч |\n"
        "|:--|--:|--:|\n"
        "{%- for m in ms %}\n"
        "| {{ m.month[5:7] ~ '.' ~ m.month[0:4] }} | {{ n(m.taken_kwh) }} | {{ n(m.exported_kwh) }} |\n"
        "{%- endfor %}\n"
        "{%- else %}\nВ этом году закрытых месяцев с отдачей ещё нет.\n{%- endif %}"
    )


def power_export_cards() -> list[dict]:
    """Солнечные панели: только если у счёта есть отдача в сеть (иначе сенсоров нет и карточек тоже)."""
    if not exists("power", "export_year"):
        return []
    now = {
        "type": "entities",
        "title": "Солнечные панели — передано в сеть",
        "entities": [
            {"entity": E("power", "eco_current_month_calc_kwh"), "name": "Этот месяц"},
            {"entity": E("power", "export_yesterday"), "name": "Вчера"},
            {"entity": E("power", "export_last_month"), "name": "Прошлый месяц"},
            {"entity": E("power", "export_year"), "name": "С начала года"},
        ],
    }
    return [
        now,
        md(power_export_months_card(), "Взято и передано по месяцам"),
        month_graph("Передано в сеть по дням за 60 дней, кВт·ч", S("power", "energy_export"), 60, "day"),
    ]


def power_view() -> dict:
    now = {
        "type": "entities",
        "title": "Свет сейчас (кабинет HET.uz)",
        "entities": [
            {"entity": E("power", "balance"), "name": "Баланс"},
            {"entity": E("power", "current_month_calc_kwh"), "name": "Этот месяц, кВт·ч"},
            {"entity": E("power", "current_month_calc_sum"), "name": "Этот месяц, начислено"},
            {"entity": E("power", "current_tariff_price"), "name": "Цена кВт·ч сейчас"},
            {"entity": E("power", "yesterday_consumption"), "name": "Вчера"},
            {"entity": E("power", "last_month_consumption"), "name": "Прошлый месяц, кВт·ч"},
            {"entity": E("power", "last_month_charge"), "name": "Прошлый месяц, начислено"},
            {"entity": E("power", "year_consumption"), "name": "С начала года, кВт·ч"},
            {"entity": E("power", "year_charge"), "name": "С начала года, начислено"},
            {"entity": E("power", "month_payments"), "name": "Оплачено в этом месяце"},
            {"entity": E("power", "last_crawl_reading"), "name": "Показание счётчика"},
            {"entity": E("power", "last_payment"), "name": "Последний платёж"},
            {"entity": E("power", "last_payment_date"), "name": "Дата платежа"},
            {"entity": E("power", "history_loaded_to"), "name": "История загружена по"},
        ],
    }
    return {
        "title": "Свет",
        "path": "power",
        "icon": "mdi:flash",
        "cards": [
            now,
            md(power_compare_card(), "Тот же период год назад"),
            month_graph("По дням за 60 дней, кВт·ч (по счётчику)", S("power", "energy_consumption"), 60, "day"),
            month_graph("По месяцам, кВт·ч (по счетам)", S("power", "billed_energy")),
            month_graph("По месяцам, начислено, сум", S("power", "energy_cost")),
            month_graph("По месяцам, оплачено, сум", S("power", "payments"), 4600),
        ] + power_export_cards(),
    }


# ---------------- «Вода» ----------------

def water_summary_card() -> dict:
    return {
        "type": "entities",
        "title": "Вода",
        "icon": "mdi:water",
        "entities": [
            {"entity": E("water", "balance"), "name": "Баланс"},
            {"entity": E("water", "balance_enough_until"), "name": "Баланса хватит до", "format": "date"},
            {"entity": E("water", "month_water"), "name": "Начислено м³ в этом месяце"},
            {"entity": E("water", "forecast_month_cost"), "name": "Начисление за месяц (прогноз)"},
            {"entity": E("water", "recommended_payment"), "name": "Платить в месяц"},
            {"entity": E("water", "meter_reading"), "name": "Показание счётчика"},
            {"entity": E("water", "last_reading_date"), "name": "Дата показания", "format": "date"},
        ],
    }


def water_inputs() -> list[str]:
    """Поля «Показание для передачи» — по одному на счётчик."""
    prefix = f"{ENTRIES['water']}_reading_input_"
    return [eid for uid, eid in sorted(REG.items()) if uid.startswith(prefix)]


def water_readings_card() -> str:
    return (
        MACROS
        + "{%- set h = state_attr('@MR@', 'history') or [] -%}"
        "{%- set iv = state_attr('@MR@', 'intervals') or [] -%}"
        "{%- if h %}| Дата | Показание, м³ | Отметка |\n|:--|--:|:--|"
        "{%- for r in (h | reverse | list)[:12] %}\n| {{ d(r.date) }} | {{ n(r.value) }} | {{ r.status }} |{%- endfor %}"
        "{%- if iv %}\n\n**Расход между показаниями**\n\n| С | По | м³ | Литров в сутки |\n|:--|:--|--:|--:|"
        "{%- for i in (iv | reverse | list)[:8] %}\n| {{ d(i.from) }} | {{ d(i.to) }} | {{ n(i.m3) }} "
        "| {{ n(i.m3 * 1000 / i.days) if i.days else '—' }} |{%- endfor %}{%- endif %}"
        "\n\n<small>Смена счётчика рвёт цепочку: расход старого — до снятия, нового — с установки.</small>"
        "{%- else %}Показаний пока нет.{%- endif %}"
    ).replace("@MR@", E("water", "meter_reading"))


def water_months_card() -> str:
    return (
        MACROS
        + "{%- set mo = state_attr('@YW@', 'months') or [] -%}"
        "{%- if mo %}| Месяц | м³ | Тариф | Начислено | Оплачено | Сальдо |\n|:--|--:|--:|--:|--:|--:|"
        "{%- for r in (mo | reverse | list)[:13] %}\n| {{ r.period[5:7] }}.{{ r.period[:4] }} | {{ k(r.m3_total) }} "
        "| {{ n(r.tariff) }} | {{ n(r.charged) }} | {{ n(r.paid) }} | {{ n(r.closing) }} |{%- endfor %}"
        "\n\n<small>Сальдо на конец месяца: + переплата, − долг. Тариф — сум за м³.</small>"
        "{%- else %}История ещё загружается…{%- endif %}"
    ).replace("@YW@", E("water", "year_water"))


def water_view() -> dict:
    now = {
        "type": "entities",
        "title": "Вода сейчас (кабинет Сувсоз)",
        "entities": [
            {"entity": E("water", "balance"), "name": "Баланс"},
            {"entity": E("water", "tariff_price"), "name": "Тариф за м³"},
            {"entity": E("water", "month_water"), "name": "Этот месяц, м³"},
            {"entity": E("water", "month_charge"), "name": "Этот месяц, начислено"},
            {"entity": E("water", "last_month_water"), "name": "Прошлый месяц, м³"},
            {"entity": E("water", "last_month_charge"), "name": "Прошлый месяц, начислено"},
            {"entity": E("water", "year_water"), "name": "С начала года, м³"},
            {"entity": E("water", "year_charge"), "name": "С начала года, начислено"},
            {"entity": E("water", "year_payments"), "name": "С начала года, оплачено"},
            {"entity": E("water", "last_payment"), "name": "Последний платёж"},
            {"entity": E("water", "last_payment_date"), "name": "Дата платежа"},
        ],
    }
    send = {
        "type": "entities",
        "title": "Передать показание",
        "entities": [
            {"entity": E("water", "meter_reading"), "name": "Прошлое показание"},
            {"entity": E("water", "last_reading_date"), "name": "Дата прошлого показания"},
            {"entity": E("water", "inspect_until"), "name": "Госпроверка счётчика до"},
        ] + [{"entity": eid, "name": "Сейчас на счётчике, м³"} for eid in water_inputs()],
        "footer": {
            "type": "buttons",
            "entities": [{
                "entity": E("water", "send_reading"),
                "name": "Передать показание",
                "icon": "mdi:send",
                "show_state": False,
                "tap_action": {
                    "action": "perform-action",
                    "perform_action": "button.press",
                    "target": {"entity_id": E("water", "send_reading")},
                    "confirmation": {"text": "Передать показание в кабинет Сувсоз? Отменить отправку нельзя."},
                },
            }],
        },
    }
    howto = (
        "**Как передать показание.** Вводите только **цифры чёрного цвета** (целые м³), красные — не нужно. "
        "Нажмите «Передать показание» и подтвердите. Проверки: не меньше прошлого и без скачка больше 100 м³ "
        "(иначе — через действие «Вода: передать показание» с отметкой «Да, проверил»). Поле очищается "
        "после отправки и после перезапуска HA. С 20-го числа, если в месяце показаний ещё не было, придёт напоминание."
    )
    return {
        "title": "Вода",
        "path": "water",
        "icon": "mdi:water",
        "cards": [
            now,
            send,
            md(howto),
            md(water_readings_card(), "Показания счётчика"),
            md(water_months_card(), "По месяцам"),
            month_graph("По месяцам, м³ (по начислениям)", S("water", "water_consumption")),
            month_graph("По месяцам, начислено, сум", S("water", "accruals")),
            month_graph("По месяцам, оплачено, сум", S("water", "payments")),
        ],
    }


# ---------------- «Прогноз» ----------------

FORECAST_WEATHER_NOTE = {
    "gas": (
        "Прогноз по погоде: суточный расход газа за последние 2 года сопоставлен с наружной температурой "
        "(Open-Meteo), уровень — по последнему году; если последний год отличается от двух больше чем на 7 % "
        "(утепление, новый котёл), модель строится по последнему году. Будущие дни: прогноз погоды на 16 дней, "
        "дальше — средняя температура этого дня за прошлые годы. Текущий месяц — факт по суточным показаниям + модель на "
        "оставшиеся дни. Сумма — по ступеням соцнормы своего сезона от объёма каждого месяца."
    ),
    "water": (
        "Прогноз по счётчику: расход между показаниями за последние 2 года (м³ в сутки; погода учитывается, "
        "только если связь видна по данным) × дни месяца. Текущий месяц — начисление кабинета. "
        "Сумма — по действующему тарифу за м³."
    ),
    "power": (
        "Прогноз по погоде: суточный расход по счётчику за последние 2 года сопоставлен с наружной температурой "
        "(месяцы 05.2023–03.2025 без показаний не берутся), уровень — по последнему году. Будущие дни: прогноз "
        "погоды на 16 дней, дальше — средняя температура дня за прошлые годы. кВт·ч пересчитаны со счётчика на "
        "счёт (по счёту выходит на 2–3 % меньше: медиана за 6 месяцев). Сумма — по ступеням от кВт·ч каждого месяца."
    ),
}

MODEL_KIND = {"flat": "от погоды не зависит", "heat": "растёт в холод", "cool": "растёт в жару",
              "both": "растёт и в холод, и в жару"}

FORECAST_NOTE = {
    "gas": (
        "Прогноз: расход последних 12 месяцев × доля месяца в году (по 3 последним годам, веса 3/2/1); "
        "текущий месяц — факт по суточным показаниям + оценка на оставшиеся дни. "
        "Сумма — по ступеням действующего тарифа своего сезона."
    ),
    "water": (
        "Прогноз: начисленные м³ за последние 12 месяцев × доля месяца в году (по 3 последним годам, веса 3/2/1); "
        "текущий месяц — начисление кабинета. Сумма — по действующему тарифу за м³."
    ),
    "power": (
        "Прогноз: расход по счетам за последние 12 месяцев × доля месяца в году (по 3 последним годам, "
        "веса 3/2/1; месяцы 05.2023–03.2025, когда счета шли по норме, не учитываются); текущий месяц — "
        "начислено по кабинету + оценка на оставшиеся дни. Сумма — по ступеням последнего счёта."
    ),
}


def forecast_summary(u: str) -> str:
    return (
        MACROS
        + "{%- set e = '@YC@' -%}"
        "{%- set mo = state_attr(e, 'months') or [] -%}"
        "{%- if mo %}"
        "{%- set tr = state_attr(e, 'trend') -%}"
        "{%- set cur = mo[0] -%}"
        "\n| | |\n|:--|--:|\n"
        "| Этот месяц ({{ cur.name }}), прогноз | **{{ k(cur.units) }} @U@ · {{ n(cur.cost) }} сум** |\n"
        "| …из них уже израсходовано | {{ k(cur.so_far) }} @U@ |\n"
        "| Тот же месяц год назад | {{ k(cur.last_year_units) }} @U@ |\n"
        "| Следующие 12 месяцев | **{{ n(states('@YU@') | float(none)) }} @U@ · {{ n(states(e) | float(none)) }} сум** |\n"
        "| Расход за 12 мес. к предыдущим 12 | {{ '—' if tr is none else ('%+.0f' | format((tr - 1) * 100)) ~ ' %' }} |\n"
        "| Оплачено за последние 12 месяцев | {{ n(state_attr(e, 'paid_12m')) }} сум |\n"
        "| В среднем в месяц | {{ n(state_attr(e, 'avg_payment_12m')) }} сум |\n"
        "| Баланса хватит до | **{{ dd('@EU@') }}** |\n"
        "| Платить в месяц, чтобы хватило на год | **{{ n(states('@RP@') | float(none)) }} сум** |\n"
        "| Баланс через 12 мес., если платить как прошлый год | {{ n(state_attr(e, 'balance_in_12m')) }} сум |\n"
        "{%- set md = state_attr(e, 'model') -%}"
        "{%- if state_attr(e, 'method') == 'weather' and md %}"
        "{%- set kinds = @KINDS@ -%}{%- set ck = md.check %}"
        "\n\n**Модель** (данные {{ d(md['from']) }} – {{ d(md['to']) }}): "
        "расход {{ kinds[md.kind] | default(md.kind) }}"
        "{%- if md.t_heat is not none %}, порог холода {{ k(md.t_heat) }} °C{%- endif %}"
        "{%- if md.t_cool is not none %}, порог жары {{ k(md.t_cool) }} °C{%- endif %}"
        "{%- if md.r2 is not none %}, совпадение с фактом R² {{ m2(md.r2) }}{%- endif %}"
        "{%- if md.recent %}. Последний год {{ pct(((md.level - 1) * 100) | round(0) | int) }} к модели за 2 года при той же "
        "погоде — дом изменился, поэтому модель по последнему году"
        "{%- elif md.level is not none %}, последний год {{ pct(((md.level - 1) * 100) | round(0) | int) }} к модели{%- endif %}."
        "{%- if ck %}  \nПроверка на последнем году (модель по данным до него): ошибка по месяцам ±{{ k(ck.wape) }} % "
        "(прежний способ ±{{ k(ck.old_wape) }} %), за год {{ pct(ck.year) }} (прежний {{ pct(ck.old_year) }})."
        "{%- if ck.weather_wape is defined and ck.weather_wape is not none %} Если бы погоду знали заранее: "
        "±{{ k(ck.weather_wape) }} %, за год {{ pct(ck.weather_year) }} — остальное дала непредсказуемая погода "
        "и перемены в доме.{%- endif %}{%- endif %}"
        "\n\n<small>@WNOTE@</small>"
        "{%- else %}\n\n<small>@NOTE@</small>{%- endif %}"
        "{%- else %}\nПрогноз появится после загрузки истории…{%- endif %}"
    ).replace("@YC@", E(u, "forecast_year_cost")).replace("@YU@", E(u, KEY[u]["year_units"])).replace(
        "@EU@", E(u, "balance_enough_until")).replace("@RP@", E(u, "recommended_payment")).replace(
        "@U@", UNIT[u]).replace("@NOTE@", FORECAST_NOTE[u]).replace("@WNOTE@", FORECAST_WEATHER_NOTE[u]).replace(
        "@KINDS@", json.dumps(MODEL_KIND, ensure_ascii=False))


def forecast_table(u: str) -> str:
    seasons = u == "gas"
    head = "| Месяц |" + (" Сезон |" if seasons else "") + "{{ ' t, °C |' if wx else '' }} Прогноз, @U@ | Год назад, @U@ | Начисление, сум |\n"
    align = "|:--|" + (":--|" if seasons else "") + "{{ '--:|' if wx else '' }}--:|--:|--:|"
    season = "{{ 'зима' if r.season == 'winter' else 'лето' }} | " if seasons else ""
    temp = "{% if wx %}{{ '—' if r.temp is none else ('%+.1f' | format(r.temp)) }} | {% endif %}"
    return (
        MACROS
        + "{%- set mo = state_attr('" + E(u, "forecast_year_cost") + "', 'months') or [] -%}"
        "{%- set wx = mo and (mo | map(attribute='temp') | select('number') | list | count) > 0 -%}"
        "{%- if mo %}\n" + head + align
        + "{%- for r in mo %}\n| {{ r.name }} | " + season + temp + "{{ k(r.units) }} | {{ k(r.last_year_units) }} "
        "| {{ n(r.cost) }} |{%- endfor %}"
        "{%- else %}\nИстория ещё загружается…{%- endif %}"
    ).replace("@U@", UNIT[u])


def gas_tariff_card() -> str:
    return (
        MACROS
        + "{%- set e = '" + E("gas", "tariff_price") + "' -%}"
        "{%- set h = state_attr(e, 'tariff_history') or [] -%}"
        "\n| | |\n|:--|--:|\n"
        "| Сейчас сезон | {{ 'зима' if state_attr(e, 'season_now') == 'winter' else 'лето' }} |\n"
        "| Израсходовано в этом месяце | {{ k(state_attr(e, 'used_this_month')) }} м³ |\n"
        "| Ступень | {{ state_attr(e, 'tier_now') or '—' }} |\n"
        "| Цена м³ | **{{ n(states(e) | float(none)) }} сум** |\n"
        "| До следующей ступени | {{ k(states('" + E("gas", "tariff_remaining") + "') | float(none)) }} м³ |\n"
        "\n**Зима** ({{ (state_attr(e, 'winter_months') or []) | join(', ') }}): {{ state_attr(e, 'winter') or '—' }}  \n"
        "**Лето**: {{ state_attr(e, 'summer') or '—' }}"
        "{%- if h %}\n\n**История тарифов**\n\n| С | По | Сезон | Ступени, сум/м³ |\n|:--|:--|:--|:--|"
        "{%- for r in h | reverse %}\n| {{ r['from'][5:7] }}.{{ r['from'][0:4] }} | {{ r['to'][5:7] }}.{{ r['to'][0:4] }} "
        "| {{ 'зима' if r.season == 'winter' else 'лето' }} | {{ r.tiers }} |{%- endfor %}{%- endif %}"
    )


def power_tariff_card() -> str:
    return (
        MACROS
        + "{%- set e = '" + E("power", "current_tariff_price") + "' -%}"
        "{%- set steps = state_attr(e, 'steps') or [] -%}"
        "\n| | |\n|:--|--:|\n"
        "| Израсходовано в этом месяце | {{ k(state_attr(e, 'month_kwh')) }} кВт·ч |\n"
        "| Цена кВт·ч | **{{ n(states(e) | float(none)) }} сум** |\n"
        "| До следующей ступени | {{ k(state_attr(e, 'kwh_to_next_step')) }} кВт·ч |\n"
        "| Ступени взяты из счёта за | {{ state_attr(e, 'tiers_from_month') or '—' }} |"
        "{%- if steps %}\n\n| От, кВт·ч | До, кВт·ч | Цена, сум |\n|:--|:--|--:|"
        "{%- for s in steps %}\n| {{ k(s.from_kwh) }} | {{ '—' if s.to_kwh is none else k(s.to_kwh) }} "
        "| {{ n(s.price) }} |{%- endfor %}{%- endif %}"
    )


def gas_readings_card() -> str:
    return (
        MACROS
        + "{%- set e = '" + E("gas", "meter_reading") + "' -%}"
        "{%- set r = state_attr(e, 'readings') or [] -%}"
        "{%- set dd_ = '" + E("gas", "readings_daily") + "' -%}"
        "{%- if r %}\nВсего показаний в истории: **{{ state_attr(e, 'readings_total') }}**"
        "{%- if states(dd_) | float(none) is not none %} · средний расход в сутки за последние "
        "{{ state_attr(dd_, 'days') }} дн.: **{{ k(states(dd_) | float(none)) }} м³**{%- endif %}\n\n"
        "| Дата | Показание, м³ | Расход, м³ |\n|:--|--:|--:|"
        "{%- for x in r %}\n| {{ d(x.date) }} | {{ n(x.value) }} | {{ k(x.consume) }} |{%- endfor %}"
        "{%- else %}\nИстория показаний ещё загружается…{%- endif %}"
    )


def forecast_view() -> dict:
    return {
        "title": "Прогноз",
        "path": "forecast",
        "icon": "mdi:crystal-ball",
        "cards": [
            md(forecast_summary("gas"), "Газ: прогноз по всей истории"),
            md(forecast_summary("power"), "Свет: прогноз по всей истории"),
            md(forecast_table("gas"), "Газ: 12 месяцев"),
            md(forecast_table("power"), "Свет: 12 месяцев"),
            md(gas_tariff_card(), "Газ: тариф"),
            md(power_tariff_card(), "Свет: тариф"),
            md(gas_readings_card(), "Газ: показания счётчика (24 последних)"),
        ] + ([
            md(forecast_summary("water"), "Вода: прогноз по всей истории"),
            md(forecast_table("water"), "Вода: 12 месяцев"),
        ] if has("water") else []),
    }


# ---------------- «Платежи и годы» ----------------

def gas_payments_card() -> str:
    return (
        MACROS
        + "{%- set p = state_attr('" + E("gas", "last_payment") + "', 'payments') or [] -%}"
        "{%- if p %}\n| Дата | Время | Сумма, сум | Оператор |\n|:--|:--|--:|:--|"
        "{%- for r in p %}\n| {{ d(r['date']) }} | {{ r['time'] or '' }} | {{ n(r['amount']) }} | {{ r['source'] or '' }} |{%- endfor %}"
        "{%- else %}\nИстория ещё загружается…{%- endif %}"
    )


def power_payments_card() -> str:
    return (
        MACROS
        + "{%- set p = state_attr('" + E("power", "year_payments") + "', 'last_payments') or [] -%}"
        "{%- if p %}\n| Дата | Сумма, сум | Способ |\n|:--|--:|:--|"
        "{%- for r in p %}\n| {{ d(r['date']) }} | {{ n(r['amount']) }} | {{ r['source'] or '' }} |{%- endfor %}"
        "{%- else %}\nВ этом году платежей ещё нет.{%- endif %}"
    )


def years_view() -> dict:
    gh, ph = E("gas", "used_gas_this_month"), E("power", "history_loaded_to")
    return {
        "title": "Платежи и годы",
        "path": "years",
        "icon": "mdi:table",
        "cards": [
            md(gas_payments_card(), "Газ: платежи (20 последних)"),
            md(power_payments_card(), "Свет: платежи этого года"),
            md(year_table("Газ: расход, м³", gh, "gas", "k")),
            md(year_table("Свет: расход по счетам, кВт·ч", ph, "kwh", "n")),
            md(year_table("Газ: начислено, сум", gh, "accrued", "n")),
            md(year_table("Свет: начислено, сум", ph, "sum", "n")),
            md(year_table("Газ: оплачено, сум", gh, "paid", "n")),
            md(year_table("Свет: оплачено, сум", ph, "paid", "n")),
            md(year_table("Свет: по счётчику (АСКУЭ), кВт·ч", ph, "meter_kwh", "n")),
        ],
    }


# ---------------- «Сравнение периодов» ----------------

def periods_view() -> dict:
    def paid(u: str) -> dict:
        return {
            "type": "statistics-graph",
            "title": f"{NAMES[u]}: оплаты за выбранный период, сум",
            "entities": [{"entity": S(u, "payments")}],
            "chart_type": "bar",
            "stat_types": ["change"],
            "energy_date_selection": True,
            "hide_legend": True,
        }

    return {
        "title": "Сравнение периодов",
        "path": "periods",
        "icon": "mdi:calendar-compare",
        "cards": [
            md(
                "Выберите день, неделю, месяц или год. Чтобы сравнить с прошлым годом, откройте меню у выбора "
                "даты → **Сравнить данные**. Газ — по суточным показаниям (с 07.2021), свет — по счётчику "
                "(с 03.2021). Графики берут данные из настроек «Энергии»."
            ),
            {"type": "energy-date-selection"},
            {"type": "energy-compare"},
            {"type": "energy-usage-graph", "title": "Свет, кВт·ч"},
            {"type": "energy-gas-graph", "title": "Газ, м³"},
            {"type": "energy-sources-table", "title": "Итого за период"},
            paid("gas"),
            paid("power"),
        ],
    }


# ---------------- «Погода и модели» (этап 3) ----------------

def gas_model_card() -> str:
    return (
        MACROS
        + "{%- set m = state_attr('@HR@', 'seasons') -%}"
        "{%- set tb = states('@TB@') | float(none) -%}"
        "{%- set h = states('@HR@') | float(none) -%}"
        "{%- set b = states('@BL@') | float(none) -%}"
        "{%- set cv = states('@CV@') | float(none) -%}"
        "{%- if h is none %}Модель ещё считается: нужна погода и хотя бы 60 дней расхода.\n"
        "{%- else %}"
        "| Что | Значение |\n|:--|--:|\n"
        "| Дом начинает топить, когда средняя за сутки ниже | **{{ k(tb) }} °C** |\n"
        "| Каждый градус холода (градусо-день) | **{{ m2(h) }} м³** |\n"
        "| Без отопления (вода, плита) | **{{ k(b) }} м³ в сутки** |\n"
        "| Точность модели, CV(RMSE) | {{ k(cv) }} %{{ ' — хорошо' if cv is not none and cv < 30 else '' }} |\n"
        "| Год при обычной погоде | {{ n(states('@NAC@') | float(none)) }} м³ |\n"
        "| К прошлому году без учёта погоды | **{{ pct(states('@CH@') | float(none)) }}** |\n"
        "| Прогноз этого месяца по погоде | {{ n(states('@FW@') | float(none)) }} м³ |\n"
        "| Этот месяц: отопление / вода и плита | {{ k(states('@HM@') | float(none)) }} / {{ k(states('@BM@') | float(none)) }} м³ |\n"
        "| Доля отопления за год | {{ k(states('@HS@') | float(none)) }} % |\n"
        "{%- if m %}\n\n**По отопительным сезонам** (июль–июнь)\n\n"
        "| Сезон | Топит ниже | м³ на °C·сут | Без отопления, м³/сут | Точность | Дней |\n|:--|--:|--:|--:|--:|--:|\n"
        "{%- for s in m | list | sort %}\n"
        "| {{ s }} | {{ k(m[s].t_base) }} °C | {{ m2(m[s].h) }} | {{ k(m[s].b) }} | {{ k(m[s].cv_rmse) }} % | {{ m[s].n }} |"
        "{%- endfor %}{%- endif %}\n\n"
        "<small>Модель: расход = без отопления + м³ на градусо-день × (порог − средняя температура). "
        "«Без учёта погоды» — последний год против прошлого, оба пересчитаны на обычную погоду "
        "(средние по дням с 2021 года). Минус — тратите меньше.</small>"
        "{%- endif %}"
    ).replace("@HR@", E("gas", "model_heat_rate")).replace("@TB@", E("gas", "model_balance_temp")) \
        .replace("@BL@", E("gas", "model_base_load")).replace("@CV@", E("gas", "model_error")) \
        .replace("@NAC@", E("gas", "normalized_year")).replace("@CH@", E("gas", "change_without_weather")) \
        .replace("@FW@", E("gas", "forecast_month_weather")).replace("@HM@", E("gas", "heating_month")) \
        .replace("@BM@", E("gas", "base_month")).replace("@HS@", E("gas", "heating_share_year"))


def weather_card() -> str:
    return (
        MACROS
        + "{%- set f = state_attr('@W@', 'forecast') or {} -%}"
        "Вчера в среднем: **{{ k(states('@W@') | float(none)) }} °C** · история с {{ d(state_attr('@W@', 'history_from')) }}"
        " ({{ state_attr('@W@', 'history_days') or 0 }} дней)\n"
        "{%- if f %}\n\n| Дата | Средняя, °C |\n|:--|--:|\n"
        "{%- for x in f | list | sort %}{%- if loop.index <= 10 %}\n| {{ d(x) }} | {{ k(f[x]) }} |{%- endif %}{%- endfor %}"
        "{%- endif %}\n\n<small>Погода — Open-Meteo по координатам дома, округлённым до 0,1°.</small>"
    ).replace("@W@", E("gas", "weather_temperature"))


def navien_card() -> str:
    return (
        MACROS
        + "{%- set r = state_attr('@NR@', 'flame_entity') -%}"
        "{%- if not r %}Датчик пламени Navien не выбран: Коммуналка → Газ → Настроить → «Navien: датчик пламени».\n"
        "{%- else %}"
        "| | |\n|:--|--:|\n"
        "| Газа на час горения (30 дней) | **{{ m2(states('@NR@') | float(none)) }} м³/ч** |\n"
        "| Часов горения за последние сутки | {{ k(states('@FH@') | float(none)) }} ч |\n"
        "| Часов всего за 30 дней | {{ k(state_attr('@NR@', 'hours')) }} ч |\n"
        "\n<small>Часы горения — из истории датчика пламени в HA; м³ — суточный расход из кабинета.</small>"
        "{%- endif %}"
    ).replace("@NR@", E("gas", "navien_gas_per_hour")).replace("@FH@", E("gas", "flame_hours_yesterday"))


def power_model_card() -> str:
    return (
        MACROS
        + "{%- set g = state_attr('@BL@', 'now_w') -%}"
        "| | |\n|:--|--:|\n"
        "| Фон дома (самые тихие дни за 90 дней) | **{{ n(states('@BL@') | float(none)) }} Вт** |\n"
        "| Тихие дни последних 2 недель | {{ n(g) }} Вт |\n"
        "| Те же дни год назад | {{ n(state_attr('@BL@', 'year_ago_w')) }} Вт |\n"
        "| Кондиционер: кВт·ч на градусо-день жары | {{ m2(states('@CR@') | float(none)) }} |\n"
        "| Летом включается выше | {{ k(state_attr('@CR@', 't_base')) }} °C |\n"
        "\n<small>Фон — то, что работает всегда (холодильник, роутер, насосы, дежурные режимы). "
        "Тревога, если он вырос на 25 % и на 30 Вт и к недавнему, и к прошлому году.</small>"
    ).replace("@BL@", E("power", "baseload")).replace("@CR@", E("power", "cooling_rate"))


def checks_card() -> str:
    return (
        MACROS
        + "{%- macro rec(e) -%}{%- set c = state_attr(e, 'checked') -%}"
        "{{ '—' if not c else (c ~ ' мес., расходятся ' ~ (state_attr(e, 'mismatched') or 0)) }}{%- endmacro -%}"
        "{%- macro bt(e) -%}{%- set b = state_attr(e, 'backtest_per_year') or {} -%}"
        "{%- for y in b | list | sort %}{{ y }}: {{ b[y] }}{{ ', ' if not loop.last }}{% else %}ни одного{% endfor %}"
        "{%- endmacro -%}"
        "| | Газ | Свет |\n|:--|:--|:--|\n"
        "| Сверка начислений с тарифом | {{ rec('@GR@') }} | {{ rec('@PR@') }} |\n"
        "| Последний сверенный месяц, расхождение | {{ pct(states('@GR@') | float(none)) }} | {{ pct(states('@PR@') | float(none)) }} |\n"
        "| Необычный расход по всей истории (по годам) | {{ bt('@GA@') }} | {{ bt('@PA@') }} |\n"
        "| Последний необычный день | {{ d(states('@GA@') if states('@GA@')[4:5] == '-' else '') or '—' }} "
        "| {{ d(states('@PA@') if states('@PA@')[4:5] == '-' else '') or '—' }} |\n"
        "\n<small>Газ: тревога, если два дня подряд расход заметно выше, чем модель ждёт при такой погоде. "
        "Свет: сутки в 1,5 раза больше любого дня за 4 недели. Пороги подобраны по истории дома, "
        "чтобы ложных тревог было не больше одной-двух в год.</small>"
    ).replace("@GR@", E("gas", "reconcile_last")).replace("@PR@", E("power", "reconcile_last")) \
        .replace("@GA@", E("gas", "anomaly_last")).replace("@PA@", E("power", "anomaly_last"))


def models_view() -> dict:
    temp = f"{DOMAIN}:weather_temperature"
    return {
        "title": "Погода и модели",
        "path": "models",
        "icon": "mdi:weather-partly-snowy",
        "cards": [
            md(gas_model_card(), "Газ и погода"),
            {"type": "statistics-graph", "title": "Газ в сутки и температура (60 дней)", "period": "day",
             "days_to_show": 60, "chart_type": "line", "stat_types": ["change", "mean"],
             "entities": [{"entity": S("gas", "gas_consumption"), "name": "Газ, м³"},
                          {"entity": temp, "name": "Температура, °C"}]},
            {"type": "statistics-graph", "title": "Градусо-дни отопления по месяцам", "period": "month",
             "days_to_show": 2200, "chart_type": "bar", "stat_types": ["change"], "hide_legend": True,
             "entities": [{"entity": f"{DOMAIN}:weather_hdd"}]},
            md(weather_card(), "Погода"),
            md(navien_card(), "Navien: котёл"),
            md(power_model_card(), "Свет: фон дома и кондиционер"),
            md(checks_card(), "Проверки"),
        ],
    }


# ---------------- «Оповещения» (этап 2) ----------------

LEVEL = "{%- macro lv(x) -%}{{ {'critical': '🔴', 'important': '🟠', 'info': '🔵'}.get(x, '⚪') }}{%- endmacro -%}"


def alerts_card() -> str:
    return (
        MACROS + LEVEL
        + "{%- set a = " + attr_sum("alerts") + " -%}"
        "{%- if a %}"
        "{%- for r in a %}\n{{ lv(r.level) }} **{{ r.title }}**{{ ' · прочитано' if r.acked }}  \n"
        "{{ r.message }}  \n<small>с {{ d(r.since[:10]) }} {{ r.since[11:16] }} · `{{ r.key }}`</small>\n"
        "{%- endfor %}"
        "{%- else %}Тишина: долгов нет, счётчики живы, расход обычный. ⚡{%- endif %}"
    )


def history_card() -> str:
    return (
        MACROS + LEVEL
        + "{%- set h = " + attr_sum("history") + " | sort(attribute='time', reverse=true) -%}"
        "{%- if h %}| Когда | | Что |\n|:--|:--|:--|\n"
        "{%- for r in h[:30] %}\n| {{ d(r.time[:10]) }} {{ r.time[11:16] }} | {{ lv(r.level) }} | {{ r.title }} |"
        "{%- endfor %}"
        "{%- else %}Оповещений ещё не было.{%- endif %}"
    )


def alerts_view() -> dict:
    status = {
        "type": "entities",
        "title": "Состояние",
        "entities": [
            {"entity": E("gas", "login_ok"), "name": "Газ: вход в кабинет"},
            {"entity": E("power", "login_ok"), "name": "Свет: вход в кабинет"},
            {"entity": E("gas", "penalty_estimate"), "name": "Газ: пеня (оценка)"},
            {"entity": E("power", "penalty_estimate"), "name": "Свет: пеня (оценка)"},
        ] + ([
            {"entity": E("water", "login_ok"), "name": "Вода: вход в кабинет"},
            {"entity": E("water", "penalty_estimate"), "name": "Вода: пеня (оценка)"},
        ] if has("water") else []),
    }
    ack = {
        "type": "button",
        "name": "Понял — отметить все",
        "icon": "mdi:check-all",
        "show_state": False,
        "tap_action": {
            "action": "perform-action",
            "perform_action": f"{DOMAIN}.acknowledge",
            "confirmation": {"text": "Отметить все оповещения прочитанными? Критичные перестанут повторяться."},
        },
    }
    howto = (
        "**Как устроено.** 🔵 обычные — уведомление в HA; 🟠 важные — ещё пуш на телефон с кнопками "
        "«Понял» и «Открыть»; 🔴 критичные (долг) — ещё Алиса с 9 до 21 ч, раз в сутки, пока не нажмёте «Понял».\n\n"
        "**Настроить** (какие оповещения, телефоны, колонки, пороги): Настройки → Устройства и службы → "
        "Коммуналка → любая запись → «Настроить». Настройки общие для газа и света."
    )
    return {
        "title": "Оповещения",
        "path": "alerts",
        "icon": "mdi:bell-ring",
        "cards": [md(alerts_card(), "Сейчас"), ack, status, md(history_card(), "История"), md(howto)],
    }


# ---------------- «ИИ» (только если ИИ включён в «Настроить» → «ИИ») ----------------

AI_UID = f"{DOMAIN}_ai_analysis"
AI_BUTTON_UID = f"{DOMAIN}_ai_analyze"
AI_HOWTO = (
    "**Как это работает.** ИИ-помощник, выбранный в «Коммуналка» → Настроить → ИИ: разбор и план, в выбранный срок получает "
    "сводку: расход по месяцам за 2 года, начисления, оплаты, баланс и долг, наш прогноз, ступени тарифа и остаток соцнормы, температуру и прогноз погоды, "
    "активные оповещения и необычный расход, дату показаний воды, отдачу в сеть. "
    "Номер счёта, ФИО, адрес, логины и серийный номер счётчика не уходят. Числа плана ИИ берёт из нашего "
    "прогноза и ступеней; ИИ-прогноз — его собственная оценка, рядом с нашей для сравнения. "
    "Выключить — очистить поле «Какой ИИ отвечает»."
)


def ai_on() -> bool:
    return AI_UID in REG


def ai_summary_card() -> str:
    return (
        MACROS
        + "{%- set a = '@A@' -%}"
        "{%- if states(a) in ('unknown', 'unavailable', '') -%}\n"
        "Разбора ещё не было. Нажмите «Разобрать сейчас» или дождитесь срока из настроек.\n"
        "{%- else -%}\n"
        "{%- if state_attr(a, 'important') %}\n> ⚠️ **{{ state_attr(a, 'important_text') or '' }}**\n{% endif %}\n"
        "{{ state_attr(a, 'summary') or '' }}\n\n"
        "_Разбор от {{ dt(a) }}_\n"
        "{%- endif -%}"
        "{%- set w = state_attr(a, 'warnings') or [] -%}"
        "{%- if w %}\n\n_Замечания: {{ w | join('; ') }}_{% endif -%}"
        "{%- if state_attr(a, 'error') %}\n\n**Последняя попытка не удалась:** {{ state_attr(a, 'error') }}{% endif -%}"
        "{%- if state_attr(a, 'running') %}\n\n_Разбор идёт…_{% endif -%}"
    ).replace("@A@", REG[AI_UID])


def ai_utility_card(u: str) -> str:
    return (
        MACROS
        + "{%- set a = '@A@' -%}{%- set p = '@P@' -%}"
        "{%- set x = (state_attr(a, 'utilities') or {}).get('@U@') or {} -%}"
        "{%- set v = states(p) | float(none) -%}"
        "{%- if not x and v is none -%}\nРазбора по этой услуге ещё нет.\n{%- else -%}\n"
        "{{ x.get('comment') or '' }}\n\n"
        "| План на месяц | |\n|:--|--:|\n"
        "| Можно потратить | {{ k(v) }} @UNIT@ |\n"
        "| Это в деньгах | {{ n(state_attr(p, 'plan_sum')) }} сум |\n"
        "| В день до конца месяца | {{ k(state_attr(p, 'per_day_units')) }} @UNIT@ |\n"
        "{%- if x.get('tier_note') %}\n\n**Ступень:** {{ x.get('tier_note') }}{% endif %}"
        "{%- if x.get('tips') %}\n\n**Советы:**\n{% for t in x.get('tips') %}\n- {{ t }}{% endfor %}{% endif %}\n"
        "{%- endif -%}"
    ).replace("@A@", REG[AI_UID]).replace("@P@", E(u, "ai_plan")).replace("@U@", u).replace("@UNIT@", UNIT[u])


def ai_forecast_card() -> str:
    rows, why = [], []
    for u in present():
        if not exists(u, "ai_forecast"):
            continue
        f = E(u, "ai_forecast")
        rows.append(
            f"\n| {NAMES[u]}, {UNIT[u]} | {{{{ k(state_attr('{f}', 'our_month_units')) }}}} "
            f"| {{{{ k(states('{f}') | float(none)) }}}} | {{{{ k(state_attr('{f}', 'our_year_units')) }}}} "
            f"| {{{{ k(state_attr('{f}', 'ai_year_units')) }}}} |"
        )
        # заголовок услуги печатается, если есть объяснение ИЛИ пометка — пометка не прилипает к чужой строке
        why.append(
            f"{{% set w = state_attr('{f}', 'ai_why') %}}{{% set nt = state_attr('{f}', 'forecast_note') %}}"
            f"{{% if w or nt %}}\n\n**{NAMES[u]}:** {{{{ w or '' }}}}"
            f"{{% if nt %}} _({{{{ nt }}}})_{{% endif %}}{{% endif %}}"
        )
    return (MACROS + "| | Наш, месяц | ИИ, месяц | Наш, 12 мес. | ИИ, 12 мес. |\n|:--|--:|--:|--:|--:|"
            + "".join(rows) + "".join(why))


def ai_view() -> dict:
    cards = [md(ai_summary_card(), "ИИ: разбор")]
    for u in present():
        if exists(u, "ai_plan"):
            cards.append(md(ai_utility_card(u), NAMES[u]))
    if any(exists(u, "ai_forecast") for u in present()):
        cards.append(md(ai_forecast_card(), "Наш прогноз и ИИ-прогноз"))
    if AI_BUTTON_UID in REG:
        cards.append({
            "type": "buttons",
            "entities": [{
                "entity": REG[AI_BUTTON_UID],
                "name": "Разобрать сейчас",
                "icon": "mdi:robot",
                "show_state": False,
                "tap_action": {
                    "action": "perform-action",
                    "perform_action": "button.press",
                    "target": {"entity_id": REG[AI_BUTTON_UID]},
                    "confirmation": {"text": "Отправить сводку ИИ и получить разбор? Это платный запрос."},
                },
            }],
        })
    cards.append(md(AI_HOWTO))
    return {"title": "ИИ", "path": "ai", "icon": "mdi:robot-outline", "cards": cards}


def build() -> dict:
    global ENTRIES, REG
    ENTRIES = entries()
    missing = [NAMES[u] for u in ("gas", "power") if u not in ENTRIES]
    if missing:
        sys.exit("нет записи «Коммуналки»: " + ", ".join(missing))
    REG = {
        r["unique_id"]: r["entity_id"]
        for r in (load("core.entity_registry") or {}).get("data", {}).get("entities", [])
        if r.get("platform") == DOMAIN and r.get("unique_id")
    }
    views = [summary_view(), alerts_view(), gas_view(), power_view()] + ([water_view()] if has("water") else []) + (
        [ai_view()] if ai_on() else []) + [forecast_view(), models_view(), years_view(), periods_view()]
    return {"title": "Коммуналка", "views": views}


def main() -> None:
    cfg = build()
    os.makedirs(STAGE, exist_ok=True)
    with open(os.path.join(STAGE, OUT), "w", encoding="utf-8") as file:
        json.dump(cfg, file, ensure_ascii=False, indent=2)
    print(f"подготовлено: {OUT}; вкладок: {len(cfg['views'])}; сущностей kommunalka в реестре: {len(REG)}")


if __name__ == "__main__":
    main()
