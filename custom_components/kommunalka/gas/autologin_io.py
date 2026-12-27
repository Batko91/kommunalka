"""LoginIO поверх CabinetApi: капча и вход «как сайт»; распознаватель и пуш владельцу — снаружи.

Исключения api.py → ответы autologin: неверная капча / неверный пароль (и всё непонятное) / сбой сервера.
Текст сервера пишется в журнал (без пароля и ответа капчи): так видно, что сервер отвечает на неверную капчу.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from . import autologin
from .api import CabinetApi, CabinetApiError, CabinetAuthError, CabinetWrongCaptcha
from .captcha_push import decode_image
from .const import CLIENT_WEB

_LOGGER = logging.getLogger(__name__)


class CabinetLoginIO:
    def __init__(
        self,
        api: CabinetApi,
        *,
        username: str = "",
        phone: str = "",
        password: str,
        solve: Callable[[bytes], Awaitable[tuple[str, bool]]],
        ask_owner: Callable[[bytes, str], Awaitable[str | None]],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        before_push: Callable[[], Awaitable[None]] | None = None,
        now: Callable[[], datetime] | None = None,
        server_down: Callable[[datetime], None] | None = None,
    ) -> None:
        self._api = api
        self._username = username  # вход по логину: логин здесь, phone пустой (login_id.login_fields)
        self._phone = phone  # вход по телефону: 9 цифр здесь, username пустой
        self._password = password
        self._solve = solve
        self._ask_owner = ask_owner
        self._sleep = sleep
        self._before_push = before_push
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._server_down = server_down  # сервер не работает больше часа — сказать владельцу

    def now(self) -> datetime:
        return self._now()

    async def sleep(self, seconds: float) -> None:
        await self._sleep(seconds)

    async def before_push(self) -> None:
        if self._before_push is not None:
            await self._before_push()

    async def fetch_captcha(self) -> tuple[str, bytes] | None:
        try:
            captcha = await self._api.get_captcha()
            return captcha["token"], decode_image(captcha["image"])
        except (CabinetApiError, ValueError, KeyError, TypeError) as err:
            _LOGGER.warning("Газ: капча не скачалась: %s", err)
            return None

    async def solve(self, png: bytes) -> tuple[str, bool]:
        return await self._solve(png)

    async def login(self, captcha_token: str, answer: str) -> str:
        # входим «как сайт» (продления сервер шлёт только ему); не вошли — прежний клиент для опроса и пульса
        before, self._api.client = self._api.client, CLIENT_WEB
        result = autologin.WRONG_PASSWORD
        try:
            await self._api.login(
                username=self._username,
                phone=self._phone,
                password=self._password,
                captcha_token=captcha_token,
                captcha_result=answer,
            )
            result = autologin.OK
        except CabinetWrongCaptcha as err:
            _LOGGER.info("Газ: сервер — капча неверна: «%s»", err)
            result = autologin.WRONG_CAPTCHA
        except CabinetAuthError as err:
            _LOGGER.warning("Газ: сервер не пустил (%s): «%s»", type(err).__name__, err)
        except CabinetApiError as err:
            _LOGGER.warning("Газ: вход — сбой сервера: %s", err)
            result = autologin.SERVER_ERROR
        finally:
            if result != autologin.OK:
                self._api.client = before
        return result

    async def ask_owner(self, png: bytes, reason: str) -> str | None:
        return await self._ask_owner(png, reason)

    async def server_down(self, since: datetime) -> None:
        if self._server_down is not None:
            self._server_down(since)
