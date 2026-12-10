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

# 07.12.2026: сервер иногда отвечает 401 при живом токене — вход просим не сразу, а через 5 минут 401 подряд
check("терпим 401 — 5 минут", session.AUTH_GRACE, 5 * M)
check("401 не было — не сдаёмся", session.give_up(None, T0), False)
check("первый 401 только что — не сдаёмся", session.give_up(T0, T0), False)
check("401 уже 4 мин — ещё ждём", session.give_up(T0, T0 + 4 * M), False)
check("401 уже 5 мин — просим вход", session.give_up(T0, T0 + 5 * M), True)
check("таймер сработал на пару секунд раньше — тоже 5 мин", session.give_up(T0, T0 + 5 * M - timedelta(seconds=3)), True)

# что ответил сервер на 401 — в журнал, без токена и без сырого тела
check("401 с ERROR в теле (как ждёт сайт)",
      session.auth_note('{"ERROR":{"status":401,"code":"E1","message":"Сессия истекла"}}', True),
      "тело: ERROR status=401, code=E1, message=«Сессия истекла»; новый токен в ответе: да")
check("401 с пустым телом", session.auth_note("", False), "тело пустое; новый токен в ответе: нет")
check("401 с HTML", session.auth_note("<html>401</html>", False),
      "тело не JSON (16 байт); новый токен в ответе: нет")
check("401 с JSON без ERROR — только имена ключей", session.auth_note('{"timestamp":1,"path":"/x"}', False),
      "тело: JSON без ERROR, ключи: path, timestamp; новый токен в ответе: нет")
check("тело не прочиталось", session.auth_note(None, False), "тело не прочитано; новый токен в ответе: нет")
check("длинное сообщение режется до 100 символов",
      len(session.auth_note('{"ERROR":{"message":"' + "я" * 300 + '"}}', False)) < 160, True)
finish()
