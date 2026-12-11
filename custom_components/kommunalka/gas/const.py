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

# Профиль входа. 10.12.2026 разобран APK «HGT Abonent» 1.0.22 (re/hgt_customer_api.md): тот же бэкенд,
# но приложение токен НЕ продлевает (заголовок продления сайта не читает) и живёт на одном токене.
# Сессия сайта умирала на продлении (07.12 22:10, 10.12 14:40: новый токен сервер тут же «не находит»).
# Новые входы — как приложение; старая запись без CONF_CLIENT остаётся «web» до перевхода.
CLIENT_WEB = "web"
CLIENT_MOBILE = "mobile"
MOBILE_USER_AGENT = "okhttp/4.12.0"  # ставит сам OkHttp приложения
MOBILE_APP_VERSION = "1.0.22"  # заголовок version (BuildConfig.APP_VERSION)
MOBILE_OS = "android"

# значения по умолчанию из формы кабинета
DEFAULT_PERSON_TYPE = 0
DEFAULT_LANG = "ru"

# config entry
CONF_PHONE = "phone"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"  # хранится в записи газа с 1.6.0: газ входит сама, когда сессия умирает (решение владельца 10.12.2026)
CONF_AUTOLOGIN = "autologin"  # {"deaths": [ISO UTC смертей сессии за сутки], "last": последний самостоятельный вход}
CONF_TOKEN = "token"
CONF_CUSTOMERS_ID = "customers_id"
CONF_ACCOUNT_NUMBER = "account_number"
CONF_CLIENT = "client"  # профиль входа: CLIENT_WEB / CLIENT_MOBILE
CONF_USER_ID = "user_id"  # id пользователя из ответа входа — заголовок user_id мобильного профиля
CONF_TOKEN_AT = "token_at"  # когда получен текущий токен (вход или продление), ISO UTC — для журнала
# Способ входа, как вкладки на сайте (1.7.0). Нет в записи (до 1.7.0) — по логину.
CONF_LOGIN_MODE = "login_mode"
LOGIN_MODE_LOGIN = "login"  # логин в username, phone пустой; запись хранит логин и в phone (как мастер до 1.7.0)
LOGIN_MODE_PHONE = "phone"  # 9 цифр после +998 в phone, username пустой

# Наблюдение за сроком жизни токена: опрос раз в час (05.12.2026).
# Когда узнаем реальный TTL — выставить по нему (владелец хочет ~раз в день).
DEFAULT_SCAN_INTERVAL = timedelta(hours=1)

UNIT_CURRENCY = "UZS"
