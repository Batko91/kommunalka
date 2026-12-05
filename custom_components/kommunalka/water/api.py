"""Клиент кабинета воды cabinet.uzsuv.uz.

Все вызовы — POST JSON на {API_BASE}<МЕТОД>?lang=ru, пропуск — в заголовке `token`.
Ответы сервера:
- 200 — JSON с данными;
- 400 {"msg", "err"} — понятная ошибка (неверный код, лимит SMS, неверное показание);
- 500 с пустым телом — неверный или протухший пропуск (так же отвечает и на запрос без пропуска).
Чтобы не принять сбой сервера за протухший пропуск, при 500 делаем опознание без пропуска:
если оно отвечает, значит, сервер жив и дело в пропуске.

Пропуск и номер счёта в журнал не пишутся.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from typing import Any

import aiohttp

from .const import (
    API_BASE,
    M_CHARGE,
    M_IDENTIFY,
    M_LOGIN_CODE,
    M_LOGIN_PIN,
    M_METERS,
    M_PAYMENTS,
    M_PROFILE,
    M_READINGS,
    M_SALDO,
    M_SEND_READING,
    M_SEND_SMS,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)
TIMEOUT = aiohttp.ClientTimeout(total=30)
PROBE_ACCOUNT = "0000000000"  # заведомо несуществующий счёт: опознание без последствий


class WaterApiError(Exception):
    """Кабинет недоступен или ответил не так, как ждали."""


class WaterAuthError(WaterApiError):
    """Пропуск не принят — нужен вход."""


class WaterServerError(WaterApiError):
    """Понятный отказ сервера (HTTP 400): текст — в message, код — в code."""

    def __init__(self, message: str, code: Any = None) -> None:
        super().__init__(message)
        self.code = code


def _describe(err: BaseException) -> str:
    if isinstance(err, asyncio.TimeoutError):
        return "кабинет воды не ответил за 30 с"
    return f"нет связи с кабинетом воды: {type(err).__name__}"


class UzsuvApi:
    """Клиент одного лицевого счёта."""

    def __init__(self, session: aiohttp.ClientSession, token: str | None = None) -> None:
        self._session = session
        self.token = token

    async def _post(self, method: str, body: dict[str, Any] | None = None, *, auth: bool = True) -> Any:
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        if auth:
            if not self.token:
                raise WaterAuthError("нет пропуска")
            headers["token"] = self.token
        try:
            async with self._session.post(
                f"{API_BASE}{method}", params={"lang": "ru"}, data=json.dumps(body or {}),
                headers=headers, timeout=TIMEOUT,
            ) as resp:
                status, text = resp.status, await resp.text()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise WaterApiError(_describe(err)) from err
        if status == 200:
            try:
                return json.loads(text) if text.strip() else None
            except ValueError as err:
                raise WaterApiError(f"{method}: ответ не JSON") from err
        if status == 400:
            try:
                data = json.loads(text)
            except ValueError:
                data = {}
            raise WaterServerError(str(data.get("msg") or "кабинет отказал"), data.get("err"))
        if auth and status in (401, 403, 500) and not text.strip():
            if await self.server_alive():
                raise WaterAuthError(f"{method}: пропуск не принят (HTTP {status})")
        raise WaterApiError(f"{method}: HTTP {status}")

    async def server_alive(self) -> bool:
        """Опознание заведомо несуществующего счёта: сервер жив, если ответил JSON."""
        try:
            await self._post(M_IDENTIFY, {"pid": PROBE_ACCOUNT}, auth=False)
        except WaterApiError:
            return False
        return True

    # ---------- вход ----------

    async def identify(self, account: str) -> int:
        """Способ входа: 1 — код из SMS, 2 — PIN, 0 — к счёту не привязан телефон."""
        data = await self._post(M_IDENTIFY, {"pid": account}, auth=False)
        try:
            return int((data or {}).get("acl") or 0)
        except (TypeError, ValueError):
            return 0

    async def send_sms(self, account: str) -> None:
        """Прислать код по SMS на телефон счёта."""
        await self._post(M_SEND_SMS, {"pid": account}, auth=False)

    async def _login(self, method: str, body: dict[str, Any]) -> str:
        data = await self._post(method, body, auth=False)
        token = (data or {}).get("token") if isinstance(data, dict) else None
        if not token:
            raise WaterApiError("кабинет не выдал пропуск")
        self.token = str(token)
        return self.token

    async def login_code(self, account: str, code: str) -> str:
        return await self._login(M_LOGIN_CODE, {"pid": account, "pswd": code})

    async def login_pin(self, account: str, pin: str) -> str:
        return await self._login(M_LOGIN_PIN, {"pid": account, "pin": pin})

    # ---------- данные (только чтение) ----------

    async def profile(self) -> dict[str, Any]:
        return await self._post(M_PROFILE) or {}

    async def saldo(self) -> list[dict[str, Any]]:
        return await self._post(M_SALDO) or []

    async def charge(self, period_id: int) -> dict[str, Any]:
        return await self._post(M_CHARGE, {"prd_id": period_id}) or {}

    async def payments(self, account: str) -> list[dict[str, Any]]:
        data = await self._post(M_PAYMENTS, {"pid": account}) or {}
        return list(data.get("data") or []) + list(data.get("old_data") or [])

    async def meters(self) -> dict[str, Any]:
        return await self._post(M_METERS) or {}

    async def readings(self) -> list[dict[str, Any]]:
        return await self._post(M_READINGS) or []

    # ---------- запись: только по команде владельца ----------

    async def send_readings(self, day: date, readings: list[tuple[Any, int]]) -> Any:
        """Передать показания: [(loc_id счётчика, целые м³)] — как кнопка «Отправить» на сайте."""
        body = {"mdt": day.isoformat(), "mrt": [{"loc": loc, "rt": str(value)} for loc, value in readings]}
        return await self._post(M_SEND_READING, body)
