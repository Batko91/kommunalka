"""Капча для владельца: картинка из ответа кабинета, пуш с полем ввода, разбор ответа. Без Home Assistant."""
from __future__ import annotations

import base64


def decode_image(image: str) -> bytes:
    """Ответ кабинета {"image": …} → байты PNG (префикс data:… снимается)."""
    if image.startswith("data:"):
        image = image.split(",", 1)[1]
    png = base64.b64decode(image)
    if not png.startswith(b"\x89PNG"):
        raise ValueError("капча кабинета — не PNG")
    return png


ACTION_PREFIX = "KOMMUNALKA_GAS_CAPTCHA|"
TAG = "kommunalka_gas_captcha"
TITLE = "Газ: введите капчу"
MESSAGE = "Сама не смогла войти в газовый кабинет. Нажмите и подержите уведомление → «Ввести 6 знаков»."
# русская раскладка на телефоне: буквы-двойники → латинские (А→A, В→B, …); цифры и прочее — как есть.
# Строчные переводятся после upper(), поэтому хватает заглавных.
_CYRILLIC = str.maketrans("АВСЕНКМОРТХУ", "ABCEHKMOPTXY")


def payload(image_url: str, nonce: str) -> dict:
    """Данные notify.mobile_app_*: картинка и действие с полем ввода (iOS и Android: behavior textInput)."""
    return {
        "title": TITLE,
        "message": MESSAGE,
        "data": {
            "image": image_url,
            "tag": TAG,
            "push": {"interruption-level": "time-sensitive"},
            "actions": [
                {
                    "action": ACTION_PREFIX + nonce,
                    "title": "Ввести 6 знаков",
                    "behavior": "textInput",
                    "textInputButtonTitle": "Войти",
                    "textInputPlaceholder": "6 знаков с картинки",
                }
            ],
        },
    }


def nonce_of(action: str) -> str | None:
    return action[len(ACTION_PREFIX):] if action.startswith(ACTION_PREFIX) else None


def normalize_answer(text: object) -> str:
    """Ответ владельца → как ждёт сервер: без пробелов, заглавные, русские двойники → латиница."""
    return "".join(str(text or "").split()).upper().translate(_CYRILLIC)
