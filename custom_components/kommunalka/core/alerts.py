"""Оповещения: какие условия сейчас выполнены и как их доставлять. Чистый stdlib.

Правила работают по «снимку» ресурса (словарь, его собирают координаторы — см. hub.py) и
возвращают условия. Условие = ключ «ресурс:вид:период» + уровень + текст. Отправленное хранит
hub в .storage, поэтому одно условие с одним ключом приходит один раз (критичное — раз в сутки
до «Понял»), а после перезапуска пропущенное догоняется.

Уровни: info → уведомление HA; important → + пуш на телефон; critical → + Алиса (9–21).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from .periods import MONTHS_RU, days_in_month

INFO, IMPORTANT, CRITICAL = "info", "important", "critical"
LEVELS = (INFO, IMPORTANT, CRITICAL)

KINDS = (
    "stale", "login", "norm", "step", "runway", "short5", "debt", "report",
    "anomaly", "rule", "reconcile", "baseload", "ai",
)
KINDS_VERSION = 2
NEW_KINDS = {2: ("ai",)}  # версия списка видов → виды, которые в ней появились

DEFAULTS: dict[str, Any] = {
    "kinds": list(KINDS),
    "kinds_version": KINDS_VERSION,
    "gas_stale_days": 8,
    "power_stale_days": 2,
    "runway_days": 14,
    "norm_pct": 80,
    "norm_soon_days": 7,
    "power_steps": "200, 500, 1000",
    "voice_from": 9,
    "voice_to": 21,
    "notify": [],
    "voice": [],
    "flame_entity": "",
}


def upgrade_kinds(saved: dict[str, Any]) -> dict[str, Any]:
    """Новые виды оповещений включаются один раз у тех, кто уже сохранял список; выключенное потом — не трогаем."""
    if "kinds" not in saved:
        return saved
    version = int(saved.get("kinds_version") or 1)
    if version >= KINDS_VERSION:
        return saved
    kinds = list(saved["kinds"])
    for v in range(version + 1, KINDS_VERSION + 1):
        kinds += [k for k in NEW_KINDS.get(v, ()) if k not in kinds]
    return {**saved, "kinds": kinds, "kinds_version": KINDS_VERSION}

PENALTY_RATE = 0.001  # 0,1 % в день
PENALTY_CAP = 0.5     # не больше 50 % долга
PENALTY_FROM_DAY = 10  # оплатить до 10-го

NAMES = {"gas": "Газ", "power": "Свет", "water": "Вода"}
UNITS = {"gas": "м³", "power": "кВт·ч", "water": "м³"}


@dataclass
class Condition:
    utility: str
    kind: str
    period: str
    level: str
    title: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.utility}:{self.kind}:{self.period}"

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["key"] = self.key
        return out


def month_name(day: date) -> str:
    return f"{MONTHS_RU[day.month - 1].lower()} {day.year}"


def _n(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "—"
    text = f"{value:,.{digits}f}".replace(",", " ")
    return text.replace(".", ",")


def _d(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def parse_steps(text: str) -> list[float]:
    out = []
    for part in str(text or "").replace(";", ",").split(","):
        try:
            out.append(float(part.strip()))
        except ValueError:
            continue
    return sorted(v for v in out if v > 0)


def penalty(balance: float | None, today: date) -> float:
    """Оценка пени: долг × 0,1 % × дни после 10-го числа, не больше 50 % долга."""
    if balance is None or balance >= 0:
        return 0.0
    debt = -balance
    days = max(0, today.day - PENALTY_FROM_DAY)
    return round(min(debt * PENALTY_RATE * days, debt * PENALTY_CAP), 2)


# ---------------- правила ----------------

def login_rule(snap: dict[str, Any], settings: dict[str, Any], today: date) -> list[Condition]:
    """«Нужен вход». Отдельно: хаб зовёт его и для газа, который ждёт входа (остальные правила тогда молчат)."""
    s = {**DEFAULTS, **(settings or {})}
    if "login" not in set(s["kinds"]) or not snap.get("login_required"):
        return []
    u = snap["utility"]
    name = NAMES[u]
    since = snap.get("login_since") or today.isoformat()
    what = {
        "gas": "кабинет газа просит войти заново (нужна капча)",
        "water": "кабинет воды просит войти заново (код из SMS)",
    }.get(u, "кабинет HET.uz не принимает пароль")
    return [Condition(u, "login", since, IMPORTANT, f"{name}: нужен вход",
                      f"{what[:1].upper() + what[1:]}. Настройки → Устройства и службы → Коммуналка → «{name}».",
                      {"since": since})]


def rules(snap: dict[str, Any], settings: dict[str, Any], today: date) -> list[Condition]:
    """Все условия ресурса. snap — см. hub.KommunalkaHub.snapshot()."""
    s = {**DEFAULTS, **(settings or {})}
    kinds = set(s["kinds"])
    u = snap["utility"]
    name = NAMES[u]
    out: list[Condition] = []

    # (2) вход
    out.extend(login_rule(snap, settings, today))

    # (1) данные не обновляются; у воды — пора передать показания (раз в месяц, с 20-го)
    if u == "water" and "stale" in kinds and snap.get("reading_due"):
        lr = snap.get("last_reading") or {}
        before = ""
        if lr.get("date"):
            before = f" Прошлое — {_d(date.fromisoformat(lr['date']))}"
            before += f": {_n(lr.get('value'))} м³." if lr.get("value") is not None else "."
        out.append(Condition(u, "stale", today.strftime("%Y-%m"), IMPORTANT, "Вода: передайте показания",
                             f"В {month_name(today)} показания счётчика воды ещё не передавали.{before} "
                             "Панель «Коммуналка» → Вода → «Показание для передачи» → «Передать показание».",
                             {"last": lr.get("date")}))
    last = snap.get("last_data")
    limit = s["gas_stale_days"] if u == "gas" else s["power_stale_days"]
    if "stale" in kinds and last and u != "water":
        age = (today - date.fromisoformat(last)).days
        if age > limit:
            out.append(Condition(u, "stale", last, IMPORTANT, f"{name}: данные не обновляются",
                                 f"Последние данные — за {_d(date.fromisoformat(last))} ({age} дн. назад). "
                                 "Проверьте кабинет и счётчик.", {"last": last, "age": age}))

    month = today.strftime("%Y-%m")
    unit = UNITS[u]

    # (3) норма и ступени
    if "norm" in kinds and u == "gas":
        out += _gas_norm(snap, s, today, month)
    if "step" in kinds and u == "power":
        used = snap.get("month_used")
        for step in parse_steps(s["power_steps"]):
            if used is not None and used >= step:
                out.append(Condition(u, "step", f"{month}-{int(step)}", IMPORTANT,
                                     f"Свет: перешли {int(step)} кВт·ч",
                                     f"В {month_name(today)} уже {_n(used)} кВт·ч — дальше по цене "
                                     f"следующей ступени{_price(snap)}.", {"used": used, "step": step}))

    # (4) баланс и оплата
    balance = snap.get("balance")
    fc = snap.get("forecast") or {}
    if "debt" in kinds and balance is not None and balance < 0:
        out.append(Condition(u, "debt", month, CRITICAL, f"{name}: долг",
                             f"Долг {_n(-balance)} сум. Оплатите до 10-го, чтобы не было пени.",
                             {"debt": -balance, "penalty": penalty(balance, today)}))
    until = fc.get("enough_until")
    if "runway" in kinds and balance is not None and balance >= 0 and until:
        left = (date.fromisoformat(until) - today).days
        if left < s["runway_days"]:
            out.append(Condition(u, "runway", month, IMPORTANT, f"{name}: баланс на исходе",
                                 f"По прогнозу денег хватит до {_d(date.fromisoformat(until))} "
                                 f"(≈ {max(left, 0)} дн.). Рекомендуемый платёж — "
                                 f"{_n(fc.get('recommended_payment'))} сум.", {"until": until}))
    cost = (fc.get("current") or {}).get("cost")
    if "short5" in kinds and today.day >= 5 and balance is not None and balance >= 0 and cost:
        if balance < cost:
            out.append(Condition(u, "short5", month, IMPORTANT, f"{name}: баланса не хватит на месяц",
                                 f"Баланс {_n(balance)} сум, а за {month_name(today)} по прогнозу "
                                 f"начислят {_n(cost)} сум.", {"balance": balance, "cost": cost}))

    # (5) отчёт за закрытый месяц
    report = snap.get("closed_month")
    if "report" in kinds and report:
        out.append(_report(u, report, unit))

    # этап 3: аномалии, правила, сверка, фон дома
    for ev in snap.get("anomalies") or []:
        if "anomaly" in kinds:
            out.append(Condition(u, "anomaly", ev["date"], IMPORTANT, f"{name}: необычный расход",
                                 f"{_d(date.fromisoformat(ev['date']))}: {_n(ev.get('value'), 1)} {unit} — "
                                 f"{_rule_text(ev)}.", ev))
    for ev in snap.get("rule_events") or []:
        if "rule" in kinds:
            out.append(Condition(u, "rule", f"{ev['rule']}-{ev['date']}", IMPORTANT, f"{name}: {ev['title']}",
                                 ev["message"], ev))
    rec = snap.get("reconcile_last")
    if "reconcile" in kinds and rec and not rec.get("ok"):
        out.append(Condition(u, "reconcile", rec["period"], IMPORTANT, f"{name}: начисление не сходится",
                             f"За {rec['period']}: по ступеням {_n(rec['expected'])} сум, начислено "
                             f"{_n(rec['billed'])} сум ({rec['percent']:+.1f} %). Проверьте счёт.", rec))
    grow = snap.get("baseload_growth")
    if "baseload" in kinds and grow and grow.get("rising"):
        ago = f", год назад {_n(grow['year_ago_w'])} Вт" if grow.get("year_ago_w") else ""
        out.append(Condition(u, "baseload", today.strftime("%Y-%m"), IMPORTANT, "Свет: вырос фон дома",
                             f"Тихие дни последних 2 недель: {_n(grow['now_w'])} Вт, раньше "
                             f"{_n(grow['before_w'])} Вт{ago}. Что-то новое работает постоянно.", grow))
    return out


def _price(snap: dict[str, Any]) -> str:
    price = snap.get("price_now")
    return f" ({_n(price)} сум/кВт·ч)" if price else ""


def _rule_text(ev: dict[str, Any]) -> str:
    z = ev.get("z")
    base = {"two_days": "второй день подряд заметно больше, чем обычно при такой погоде",
            "record": "в полтора раза больше любого дня за 4 недели"}.get(ev.get("rule"), "выше обычного")
    expected = ev.get("expected")
    tail = f", ожидалось ≈ {_n(expected, 1)}" if expected is not None else ""
    return f"{base}{tail} (z = {z:.1f})" if z is not None else base + tail


def _gas_norm(snap: dict[str, Any], s: dict[str, Any], today: date, month: str) -> list[Condition]:
    norm = snap.get("norm")  # верхняя граница первой ступени текущего сезона, м³
    used = snap.get("month_used")
    if not norm or used is None:
        return []
    out = []
    if used > norm:
        out.append(Condition("gas", "norm", f"{month}-over", IMPORTANT, "Газ: соцнорма превышена",
                             f"В {month_name(today)} уже {_n(used, 1)} м³ при норме {_n(norm)} м³ — "
                             "дальше по цене сверх нормы.", {"used": used, "norm": norm}))
        return out
    if used >= norm * s["norm_pct"] / 100:
        out.append(Condition("gas", "norm", f"{month}-{int(s['norm_pct'])}", INFO,
                             f"Газ: {int(s['norm_pct'])} % нормы",
                             f"В {month_name(today)} израсходовано {_n(used, 1)} из {_n(norm)} м³ соцнормы.",
                             {"used": used, "norm": norm}))
    per_day = snap.get("per_day")
    if per_day and per_day > 0:
        days = (norm - used) / per_day
        end = today.replace(day=days_in_month(today.year, today.month))
        when = today + timedelta(days=int(days))
        if days <= s["norm_soon_days"] and when <= end:
            out.append(Condition("gas", "norm", f"{month}-soon", IMPORTANT, "Газ: норма скоро кончится",
                                 f"При {_n(per_day, 1)} м³ в сутки соцнорма {_n(norm)} м³ кончится "
                                 f"≈ {_d(when)}.", {"used": used, "norm": norm, "when": when.isoformat()}))
    return out


def _report(u: str, r: dict[str, Any], unit: str) -> Condition:
    start = date.fromisoformat(r["period"] + "-01")
    parts = [f"{month_name(start).capitalize()}: {_n(r.get('units'), 1)} {unit}"]
    if r.get("cost") is not None:
        parts.append(f"начислено {_n(r['cost'])} сум")
    if r.get("units_year_ago"):
        delta = 100 * (r["units"] - r["units_year_ago"]) / r["units_year_ago"]
        parts.append(f"год назад {_n(r['units_year_ago'], 1)} {unit} ({delta:+.0f} %)")
    if r.get("paid") is not None:
        parts.append(f"оплачено {_n(r['paid'])} сум")
    return Condition(u, "report", r["period"], INFO, f"{NAMES[u]}: итоги месяца", "; ".join(parts) + ".", r)


# ---------------- доставка ----------------

def voice_window(now: datetime, settings: dict[str, Any]) -> bool:
    s = {**DEFAULTS, **(settings or {})}
    return int(s["voice_from"]) <= now.hour < int(s["voice_to"])


def plan(cond: dict[str, Any], record: dict[str, Any] | None, now: datetime,
         settings: dict[str, Any]) -> dict[str, Any]:
    """Что сделать с активным условием сейчас.

    record — сохранённое состояние ключа (или None, если условие новое):
    {first, last_sent (ISO), voiced (bool), acked (bool)}.
    Ответ: {"notify": bool, "push": bool, "voice": bool, "new": bool}.
    """
    level = cond["level"]
    out = {"notify": False, "push": False, "voice": False, "new": record is None}
    can_voice = level == CRITICAL and voice_window(now, settings)
    if record is None:
        out["notify"] = True
        out["push"] = level in (IMPORTANT, CRITICAL)
        out["voice"] = can_voice
        return out
    if record.get("acked") or level != CRITICAL:
        return out
    # критичное без «Понял»: Алиса, если ночью не успела; повтор раз в сутки
    if not record.get("voiced") and can_voice:
        out["voice"] = True
    last = record.get("last_sent")
    if last and datetime.fromisoformat(last).date() < now.date() and voice_window(now, settings):
        out.update(push=True, voice=True, notify=True)
    return out
