"""Этап 2: правила и доставка оповещений. python -I tests/test_alerts.py"""
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core import alerts as al  # noqa: E402

T = date(2026, 12, 12)


def keys(snap, settings=None, today=T):
    return sorted(c.key for c in al.rules(snap, settings or {}, today))


gas = {"utility": "gas", "last_data": "2026-12-11", "balance": 500000.0, "month_used": 50.0, "norm": 300.0,
       "per_day": 10.0, "forecast": {"enough_until": "2027-03-01", "current": {"cost": 200000.0}}}
check("газ: всё спокойно", keys(gas), [])
check("газ: устарели данные (> 8 дн.)", keys({**gas, "last_data": "2026-12-01"}), ["gas:stale:2026-12-01"])
check("газ: 8 дней — ещё нет", keys({**gas, "last_data": "2026-12-04"}), [])
check("свет: > 2 дней", keys({"utility": "power", "last_data": "2026-12-09"}), ["power:stale:2026-12-09"])
check("газ: 80 % нормы", keys({**gas, "month_used": 245.0, "per_day": 4.0}), ["gas:norm:2026-12-80"])
check("газ: норма кончится ≤ 7 дн.", keys({**gas, "month_used": 250.0, "per_day": 12.0}),
      ["gas:norm:2026-12-80", "gas:norm:2026-12-soon"])
check("газ: норма превышена", keys({**gas, "month_used": 310.0}), ["gas:norm:2026-12-over"])
check("газ: долг — критично", [c.level for c in al.rules({**gas, "balance": -1000.0}, {}, T)], ["critical"])
check("газ: хватит < 14 дн.", keys({**gas, "forecast": {"enough_until": "2026-12-20"}}), ["gas:runway:2026-12"])
check("газ: 5-го не хватает на месяц", keys({**gas, "balance": 100000.0}), ["gas:short5:2026-12"])
check("до 5-го молчим", keys({**gas, "balance": 100000.0}, today=date(2026, 12, 3)), [])
check("вход", keys({**gas, "login_required": True, "login_since": "2026-12-12"}), ["gas:login:2026-12-12"])
check("вид выключен", keys({**gas, "login_required": True}, {"kinds": ["stale"]}), [])
# газ ждёт входа после запуска HA (счёт неизвестен): хаб берёт только правило входа (ревью 10.12)
waiting = {"utility": "gas", "waiting": True, "login_required": True, "login_since": "2026-12-12", "balance": None}
check("ожидание входа: только «нужен вход»", [c.key for c in al.login_rule(waiting, {}, T)], ["gas:login:2026-12-12"])
check("правило входа = то же, что в общих правилах",
      [c.as_dict() for c in al.login_rule(waiting, {}, T)],
      [c.as_dict() for c in al.rules({**gas, "login_required": True, "login_since": "2026-12-12"}, {}, T) if c.kind == "login"])
check("ожидание без «нужен вход» — пусто", al.login_rule({**waiting, "login_required": False}, {}, T), [])

power = {"utility": "power", "last_data": "2026-12-11", "month_used": 520.0, "price_now": 1000}
check("свет: ступени 200 и 500", keys(power), ["power:step:2026-12-200", "power:step:2026-12-500"])
check("свет: свои ступени", keys(power, {"power_steps": "300;600"}), ["power:step:2026-12-300"])

rep = {"period": "2026-11", "units": 320.0, "cost": 500000.0, "units_year_ago": 400.0, "paid": 300000.0}
c = al.rules({**gas, "closed_month": rep}, {}, T)
check("отчёт за месяц", [x.key for x in c], ["gas:report:2026-11"])
check("отчёт: −20 % к году назад", "(-20 %)" in c[0].message, True)

check("пеня до 10-го — 0", al.penalty(-1000000.0, date(2026, 12, 9)), 0.0)
check("пеня 12-го: 2 дня × 0,1 %", al.penalty(-1000000.0, date(2026, 12, 12)), 2000.0)
check("пени нет при переплате", al.penalty(5000.0, T), 0.0)

anom = {**gas, "anomalies": [{"date": "2026-12-10", "rule": "two_days", "z": 6.2, "value": 30.0, "expected": 12.0}]}
check("аномалия", keys(anom), ["gas:anomaly:2026-12-10"])
msg = [c.message for c in al.rules(anom, {}, T) if c.kind == "anomaly"][0]
check("текст аномалии про погоду и ожидание", "при такой погоде" in msg and "ожидалось" in msg, True)
grow = {"utility": "power", "baseload_growth": {"now_w": 700.0, "before_w": 500.0, "year_ago_w": 480.0, "rising": True}}
check("фон: ключ по месяцу (не каждый день)", keys(grow), ["power:baseload:2026-12"])
rec = {**gas, "reconcile_last": {"period": "2026-11", "expected": 100.0, "billed": 103.0, "percent": 3.0, "ok": False}}
check("сверка не сошлась", keys(rec), ["gas:reconcile:2026-11"])

# ---- доставка ----
S = {"voice_from": 9, "voice_to": 21}
crit = {"level": "critical"}
day = datetime(2026, 12, 12, 14, 0)
night = datetime(2026, 12, 12, 23, 30)
check("новое важное: уведомление + пуш", al.plan({"level": "important"}, None, day, S),
      {"notify": True, "push": True, "voice": False, "new": True})
check("новое инфо: только уведомление", al.plan({"level": "info"}, None, day, S)["push"], False)
check("критичное днём: Алиса", al.plan(crit, None, day, S)["voice"], True)
check("критичное ночью: без Алисы", al.plan(crit, None, night, S)["voice"], False)
rec_night = {"last_sent": night.isoformat(), "voiced": False}
check("утром Алиса договаривает", al.plan(crit, rec_night, datetime(2026, 12, 13, 9, 5), S)["voice"], True)
rec_day = {"last_sent": day.isoformat(), "voiced": True}
check("в тот же день не повторяем", al.plan(crit, rec_day, datetime(2026, 12, 12, 18, 0), S),
      {"notify": False, "push": False, "voice": False, "new": False})
check("на следующий день — повтор", al.plan(crit, rec_day, datetime(2026, 12, 13, 10, 0), S)["push"], True)
check("после «Понял» — тишина", al.plan(crit, {**rec_day, "acked": True}, datetime(2026, 12, 13, 10, 0), S)["push"], False)
check("важное не повторяется", al.plan({"level": "important"}, rec_day, datetime(2026, 12, 14, 10, 0), S)["push"], False)

finish()
