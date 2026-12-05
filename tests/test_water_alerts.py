"""Вода в оповещениях: напоминание о показаниях, вход, долг, итоги месяца. Данные выдуманные."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import _load  # noqa: E402
from _load import check, finish  # noqa: E402
from kommunalka.core import alerts  # noqa: E402

base = {"utility": "water", "login_required": False, "balance": 10000.0, "forecast": {},
        "reading_due": False, "last_reading": {"date": "2026-11-04", "value": 12.0}}
today = date(2026, 12, 21)

kinds = [c.kind for c in alerts.rules(base, {}, today)]
check("всё в порядке — оповещений нет", kinds, [])

due = alerts.rules({**base, "reading_due": True}, {}, today)
check("пора передать показания — одно оповещение", [(c.kind, c.period, c.level) for c in due],
      [("stale", "2026-12", alerts.IMPORTANT)])
check("в тексте прошлое показание", "12 м³" in due[0].message and "04.11.2026" in due[0].message, True)
check("заголовок", due[0].title, "Вода: передайте показания")
off = alerts.rules({**base, "reading_due": True}, {"kinds": ["login", "debt"]}, today)
check("напоминание выключено вместе со «stale»", [c.kind for c in off], [])

login = alerts.rules({**base, "login_required": True, "login_since": "2026-12-20"}, {}, today)
check("нужен вход — про код из SMS", "код из SMS" in login[0].message, True)

debt = alerts.rules({**base, "balance": -5000.0}, {}, today)
check("долг — критичное", [(c.kind, c.level) for c in debt], [("debt", alerts.CRITICAL)])

rep = alerts.rules({**base, "closed_month": {"period": "2026-11", "units": 7.0, "cost": 14896.0, "paid": 20000.0,
                                             "units_year_ago": 6.0}}, {}, today)
check("итоги месяца в м³", ("report", "7 м³" in rep[0].message or "7,0 м³" in rep[0].message), ("report", True))
check("имя ресурса", alerts.NAMES["water"], "Вода")
finish()
