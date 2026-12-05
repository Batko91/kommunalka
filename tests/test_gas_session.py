"""Пульс газового токена. python -I tests/test_gas_session.py"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas import session  # noqa: E402

T0 = datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)
M = timedelta(minutes=1)
check("интервал пульса — 1 минута", session.KEEPALIVE, M)
check("токеном ещё не пользовались — пульс не нужен (ждём первый опрос)", session.keepalive_due(None, T0), False)
check("40 с назад был запрос — рано", session.keepalive_due(T0, T0 + timedelta(seconds=40)), False)
check("через 52 с — уже пора (допуск 10 с)", session.keepalive_due(T0, T0 + timedelta(seconds=52)), True)
check("через 10 мин — пора", session.keepalive_due(T0, T0 + 10 * M), True)
check("отчёт при 401", session.token_report(T0, T0 + 20 * M, T0 + 29 * M + timedelta(seconds=40)),
      "простой 9.7 мин после последнего успешного запроса, токен у интеграции 29.7 мин")
check("отчёт без успешных запросов", session.token_report(T0, None, T0 + 5 * M),
      "успешных запросов этим токеном не было, токен у интеграции 5.0 мин")
check("куки: что ушло и что ставил сервер",
      session.cookie_report(("token", "JSESSIONID"), {"JSESSIONID"}, set()),
      "куки отправлены: JSESSIONID, token; сервер ставил: JSESSIONID")
check("куки: пусто и заголовки", session.cookie_report((), set(), {"X-Auth-Token"}),
      "куки отправлены: нет; сервер ставил: нет; заголовки ответа: X-Auth-Token")
finish()
