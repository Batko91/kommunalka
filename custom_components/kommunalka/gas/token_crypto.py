"""Продление сессии веб-кабинета газа — так же, как это делает сам сайт.

Сайт раз в 5 с опрашивает свой чат поддержки (GET /whale/chats?id=<chats_id>). В ответе сервер иногда
присылает НОВЫЙ токен в заголовке TOKEN_HEADER: base64 от AES-128-ECB (PKCS7) с ключом из бандла
сайта (re/dyn/cabinet_view.js, функция `se`, константа `hw`). Сайт расшифровывает его и подменяет
токен — поэтому браузер не «вылетает», а интеграция без этого теряла токен через ~10 минут.
"""
from __future__ import annotations

import base64

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

TOKEN_HEADER = "pxyk4n47-hlgu2j9d1qz"
_KEY = base64.b64decode("QUJDREVGR0hJSktMTU5PUA==")  # константа `hw` сайта


def decrypt_token(value: str | None) -> str | None:
    """Заголовок → новый токен; None, если заголовка нет, он «null» или не расшифровывается."""
    if not value or value.strip().lower() == "null":
        return None
    try:
        raw = base64.b64decode(value.strip(), validate=True)
        if not raw or len(raw) % 16:
            return None
        decryptor = Cipher(algorithms.AES(_KEY), modes.ECB()).decryptor()  # noqa: S305 — так шифрует сайт
        padded = decryptor.update(raw) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        text = (unpadder.update(padded) + unpadder.finalize()).decode("utf-8").strip()
    except (ValueError, UnicodeDecodeError):
        return None
    # токен кабинета — 40 печатных символов без пробелов; другой мусор не принимаем
    if len(text) < 20 or not text.isprintable() or " " in text:
        return None
    return text


def encrypt_token(token: str) -> str:
    """Обратное преобразование — только для тестов."""
    padder = padding.PKCS7(128).padder()
    data = padder.update(token.encode("utf-8")) + padder.finalize()
    encryptor = Cipher(algorithms.AES(_KEY), modes.ECB()).encryptor()  # noqa: S305
    return base64.b64encode(encryptor.update(data) + encryptor.finalize()).decode("ascii")
