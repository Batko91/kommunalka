"""Кем входить в кабинет газа: по логину или по телефону (вкладки «Через логин» / «По телефону» сайта).

Сайт шлёт оба поля всегда, ненужное — пустым (form-urlencoded, re/dyn/http-*.js). Телефон — 9 цифр:
поле с префиксом (+998) и маской ## ### ## ##, в запрос уходит номер без префикса.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .const import CONF_LOGIN_MODE, CONF_PHONE, CONF_USERNAME, LOGIN_MODE_PHONE

COUNTRY_CODE = "998"
PHONE_DIGITS = 9


def normalize_phone(text: str) -> str | None:
    """Номер, как его ввёл человек (+998 90 123-45-67, 998901234567, 901234567) → 9 цифр; иначе None."""
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) == len(COUNTRY_CODE) + PHONE_DIGITS and digits.startswith(COUNTRY_CODE):
        digits = digits[len(COUNTRY_CODE):]
    return digits if len(digits) == PHONE_DIGITS else None


def login_fields(data: Mapping[str, Any]) -> dict[str, str]:
    """Поля username/phone для входа по данным записи (или мастера)."""
    if data.get(CONF_LOGIN_MODE) == LOGIN_MODE_PHONE:
        return {"username": "", "phone": data.get(CONF_PHONE, "")}
    # по логину; мастер до 1.7.0 клал логин и в phone, и в username
    return {"username": data.get(CONF_USERNAME) or data.get(CONF_PHONE, ""), "phone": ""}
