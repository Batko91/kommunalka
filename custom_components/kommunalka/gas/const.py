"""Константы газа (веб-кабинет cabinetaskug.hududgaz.uz)."""
from __future__ import annotations

from datetime import timedelta

from ..const import DOMAIN  # noqa: F401 — единый домен kommunalka

# API веб-кабинета (бэкенд whale). Обычный aiohttp проходит Cloudflare.
API_BASE = "https://cabinetaskug.hududgaz.uz/api"

# Эндпоинты (из реверса бандла, см. re\dyn\cabinet_contract.md)
EP_CAPTCHA = "/captcha"
EP_LOGIN = "/population/login-population"
EP_CHECK_CODE = "/population/check-code"  # возможный 2FA-шаг, если появится
EP_CUSTOMERS = "/whale/customers"
EP_USER_CHAT = "/whale/chats/user-chat"  # id чата поддержки владельца (только чтение; новый чат НЕ создаём)
EP_CHATS = "/whale/chats"  # опрос чата: сервер продлевает сессию новым токеном (token_crypto.py)
EP_M_ACCOUNTS = "/whale/m-accounts"
EP_GAS_RATE = "/whale/m-accounts/gas-consume-rate"
EP_GAS_RATE_TARIFF = "/whale/m-accounts/gas-consume-rate-group-tariff-amount"
EP_METERS = "/whale/meters"
EP_READINGS = "/whale/readings"
EP_CUSTOMER_HISTORY = "/whale/customers/customer-history"
# платежи по типу
EP_PAYMENTS = {
    1: "/whale/payment-transfer",
    2: "/whale/payment-ticket",
    3: "/whale/payment-rp",
    4: "/whale/payment-munis",
}

# СЕРВЕР ПРИВЯЗЫВАЕТ ТОКЕН К User-Agent (проверено 05.12.2026): запрос тем же токеном с другим UA
# перепривязывает его, и прежний UA получает 401. Поэтому UA постоянный и токеном пользуется
# только интеграция; диагностику кабинета вне интеграции этим токеном не делать.
# Значение = UA, к которому привязан токен после проб 05.12.2026 14:13 — менять нельзя.
USER_AGENT = "Mozilla/5.0"
ACCEPT_LANGUAGE = "ru"

# значения по умолчанию из формы кабинета
DEFAULT_PERSON_TYPE = 0
DEFAULT_LANG = "ru"

# config entry
CONF_PHONE = "phone"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"  # не хранится после входа; только для шага
CONF_TOKEN = "token"
CONF_CUSTOMERS_ID = "customers_id"
CONF_ACCOUNT_NUMBER = "account_number"

# Наблюдение за сроком жизни токена: опрос раз в час (05.12.2026).
# Когда узнаем реальный TTL — выставить по нему (владелец хочет ~раз в день).
DEFAULT_SCAN_INTERVAL = timedelta(hours=1)

UNIT_CURRENCY = "UZS"
