"""Константы света (кабинет HET.uz)."""

from datetime import timedelta

from ..const import DOMAIN  # noqa: F401 — единый домен kommunalka

# + = переплата (как у газа); уточнено по сайту HET.uz — см. power/forecast.py
BALANCE_SIGN = 1

API_BASE_URL = "https://cabinet-api.het.uz/household-consumer/v1/mobile-cabinet"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_10_3) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/44.0.2403.89 Safari/537.36"
)

CONF_LOGIN = "login"
CONF_PASSWORD = "password"

DEFAULT_SCAN_INTERVAL = timedelta(minutes=30)

# History (bills, payments, readings): the meter reading arrives once a day, bills once a month.
HISTORY_SCAN_INTERVAL = timedelta(hours=3)
READINGS_PAGE_SIZE = 200
RECENT_READINGS = 40
PAYMENTS_PAGE_SIZE = 100
PAYMENTS_IN_ATTRIBUTES = 10

STORAGE_AUTH = "auth"

UNIT_CURRENCY = "UZS"
