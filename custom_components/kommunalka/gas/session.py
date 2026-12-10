"""Жизнь токена веб-кабинета газа. Чистый stdlib.

Проверено 05.12.2026 в браузере: токен кабинета живёт ~10 минут, а сайт его не теряет, потому что
сервер раз в ~3 минуты присылает НОВЫЙ токен в заголовке ответа (сайт опрашивает свой чат каждые 5 с,
расшифровка — token_crypto.py). Интеграция делает так же: «пульс» раз в минуту (опрос чата) и берёт
новый токен из ответа. При 401 в журнал пишем простой и возраст токена.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

# 10.12.2026: мобильный вход (приложение HGT Abonent) — токен без продлений живёт ~20 мин даже при пульсе
# раз в минуту (17:47→после 18:03; 19:17→19:37). Живёт только токен сайта, которому сервер шлёт продления;
# опрос «2 раза в день» невозможен: каждый раз нужен был бы вход с капчей.
KEEPALIVE = timedelta(minutes=1)
_SLACK = timedelta(seconds=10)  # таймер HA может сработать чуть раньше интервала
# 07.12.2026: сервер бывает отвечает 401 при живом токене (10:48 — chats 401, customers сразу 200).
# Сайт на такое не выходит (выход только при ERROR.status=401 в теле, ошибки опроса чата глотает),
# поэтому и мы просим вход заново, только если 401 идут подряд столько времени.
AUTH_GRACE = timedelta(minutes=5)
_NOTE_MAX = 100


def keepalive_due(last_ok: datetime | None, now: datetime, interval: timedelta = KEEPALIVE) -> bool:
    """Нужен ли пульс: токеном пользовались успешно, но не меньше интервала назад."""
    return last_ok is not None and now - last_ok >= interval - _SLACK


def give_up(fail_since: datetime | None, now: datetime, grace: timedelta = AUTH_GRACE) -> bool:
    """Пора просить вход заново: 401 идут подряд не меньше grace (с первого 401 не было успеха)."""
    return fail_since is not None and now - fail_since >= grace - _SLACK


def auth_note(body: str | None, new_token: bool) -> str:
    """Что сервер ответил на 401 — для журнала. Только ERROR.status/code/message или имена ключей:
    сырое тело и токен в журнал не идут."""
    tail = f"новый токен в ответе: {'да' if new_token else 'нет'}"
    if body is None:
        return f"тело не прочитано; {tail}"
    if not body.strip():
        return f"тело пустое; {tail}"
    try:
        data = json.loads(body)
    except ValueError:
        return f"тело не JSON ({len(body.encode('utf-8'))} байт); {tail}"
    err = data.get("ERROR") if isinstance(data, dict) else None
    if isinstance(err, dict):
        parts = [f"{key}={err[key]}" for key in ("status", "code") if err.get(key) is not None]
        if isinstance(err.get("message"), str):
            parts.append(f"message=«{err['message'][:_NOTE_MAX]}»")
        return f"тело: ERROR {', '.join(parts) or 'без полей'}; {tail}"
    keys = ", ".join(sorted(data)[:8]) if isinstance(data, dict) else type(data).__name__
    return f"тело: JSON без ERROR, ключи: {keys}; {tail}"


def minutes(delta: timedelta) -> str:
    return f"{delta.total_seconds() / 60:.1f}"


def token_report(since: datetime, last_ok: datetime | None, now: datetime) -> str:
    """Строка для журнала при 401: сколько простаивал токен и сколько он у интеграции."""
    age = f"токен у интеграции {minutes(now - since)} мин"
    if last_ok is None:
        return f"успешных запросов этим токеном не было, {age}"
    return f"простой {minutes(now - last_ok)} мин после последнего успешного запроса, {age}"


def cookie_report(sent: "tuple[str, ...] | list[str]", received: "set[str]", headers: "set[str]") -> str:
    """Строка для журнала: имена кук, ушедших с последним запросом, и что ставил сервер. Без значений."""
    out = f"куки отправлены: {', '.join(sorted(sent)) or 'нет'}; сервер ставил: {', '.join(sorted(received)) or 'нет'}"
    if headers:
        out += f"; заголовки ответа: {', '.join(sorted(headers))}"
    return out
