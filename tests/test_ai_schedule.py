"""Когда делать ИИ-разбор. python -I -X utf8 tests/test_ai_schedule.py"""
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core.ai_schedule import due, period_key  # noqa: E402

MON = datetime(2026, 12, 7, 9, 0)  # понедельник, ISO-неделя 50
check("день: до 08:30 — нет", due("day", datetime(2026, 12, 5, 8, 0), None), None)
check("день: после 08:30 — да", due("day", datetime(2026, 12, 5, 8, 31), None), "2026-12-05")
check("день: сегодня уже был", due("day", datetime(2026, 12, 5, 20, 0), "2026-12-05"), None)
check("неделя: понедельник", due("week", MON, "2026-W49"), "2026-W50")
check("неделя: в ту же неделю — нет", due("week", datetime(2026, 12, 9, 9, 0), "2026-W50"), None)
check("неделя: пропущенный понедельник — в среду", due("week", datetime(2026, 12, 9, 9, 0), "2026-W49"), "2026-W50")
check("неделя: впервые — сразу", due("week", datetime(2026, 12, 10, 12, 0), None), "2026-W50")
check("месяц: 2-го — нет", due("month", datetime(2026, 12, 2, 12, 0), "2026-11"), None)
check("месяц: 3-го в 08:30", due("month", datetime(2026, 12, 3, 8, 30), "2026-11"), "2026-12")
check("месяц: уже был", due("month", datetime(2026, 12, 20, 9, 0), "2026-12"), None)
check("только по кнопке", due("manual", MON, None), None)
check("непонятная частота", due("hourly", MON, None), None)
check("неделя на стыке лет", period_key("week", date(2027, 1, 1)), "2026-W53")

if __name__ == "__main__":
    finish()
