"""Жизнь токена веб-кабинета газа. Чистый stdlib.

Проверено 05.12.2026 в браузере: токен кабинета живёт ~10 минут, а сайт его не теряет, потому что
сервер раз в ~3 минуты присылает НОВЫЙ токен в заголовке ответа (сайт опрашивает свой чат каждые 5 с,
расшифровка — token_crypto.py). Интеграция делает так же: «пульс» раз в минуту (опрос чата) и берёт
новый токен из ответа. При 401 в журнал пишем простой и возраст токена.
"""
from __future__ import annotations

from datetime import datetime, timedelta

KEEPALIVE = timedelta(minutes=1)
_SLACK = timedelta(seconds=10)  # таймер HA может сработать чуть раньше интервала


def keepalive_due(last_ok: datetime | None, now: datetime, interval: timedelta = KEEPALIVE) -> bool:
    """Нужен ли пульс: токеном пользовались успешно, но не меньше интервала назад."""
    return last_ok is not None and now - last_ok >= interval - _SLACK


def _minutes(delta: timedelta) -> str:
    return f"{delta.total_seconds() / 60:.1f}"


def token_report(since: datetime, last_ok: datetime | None, now: datetime) -> str:
    """Строка для журнала при 401: сколько простаивал токен и сколько он у интеграции."""
    age = f"токен у интеграции {_minutes(now - since)} мин"
    if last_ok is None:
        return f"успешных запросов этим токеном не было, {age}"
    return f"простой {_minutes(now - last_ok)} мин после последнего успешного запроса, {age}"


def cookie_report(sent: "tuple[str, ...] | list[str]", received: "set[str]", headers: "set[str]") -> str:
    """Строка для журнала: имена кук, ушедших с последним запросом, и что ставил сервер. Без значений."""
    out = f"куки отправлены: {', '.join(sorted(sent)) or 'нет'}; сервер ставил: {', '.join(sorted(received)) or 'нет'}"
    if headers:
        out += f"; заголовки ответа: {', '.join(sorted(headers))}"
    return out
