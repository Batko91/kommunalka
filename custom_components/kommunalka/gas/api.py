"""Клиент веб-кабинета Hududgaz (cabinetaskug.hududgaz.uz, бэкенд whale).

Только чтение данных счёта. Вход: телефон/логин + пароль + капча (решает распознаватель или человек).
Контракт — re/dyn/cabinet_contract.md.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp
from yarl import URL

from .session import auth_note, cookie_report
from .token_crypto import TOKEN_HEADER, decrypt_token
from .const import (
    ACCEPT_LANGUAGE,
    API_BASE,
    CLIENT_MOBILE,
    CLIENT_WEB,
    DEFAULT_LANG,
    DEFAULT_PERSON_TYPE,
    EP_CAPTCHA,
    EP_CHATS,
    EP_USER_CHAT,
    EP_CUSTOMER_HISTORY,
    EP_CUSTOMERS,
    EP_GAS_RATE,
    EP_GAS_RATE_TARIFF,
    EP_LOGIN,
    EP_M_ACCOUNTS,
    EP_METERS,
    EP_READINGS,
    MOBILE_APP_VERSION,
    MOBILE_OS,
    MOBILE_USER_AGENT,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)


class CabinetApiError(Exception):
    """Ошибка запроса к кабинету."""


class CabinetAuthError(CabinetApiError):
    """Неверные учётные данные / капча, либо токен протух."""


class CabinetCaptchaError(CabinetApiError):
    """Не удалось получить капчу."""


class CabinetWrongCaptcha(CabinetAuthError):
    """Сервер: капча неверна. Поправимо новой капчей."""


class CabinetWrongPassword(CabinetAuthError):
    """Сервер не пустил не из-за капчи (логин/пароль) или ответил непонятно: больше не пробовать."""


CAPTCHA_WORDS = ("aptcha", "kapcha", "kaptcha", "капч")
PASSWORD_WORDS = ("парол", "parol", "password")
# сбой сервера, а не отказ: 10.12.2026 18:03 HTTP 555 {"ERROR":{"code":-7,"message":"Не удалось подключиться к базе данных…"}}
SERVER_FAILURE_CODES = {-7}
SERVER_FAILURE_TEXTS = ("не удалось подключиться к базе данных",)
SERVER_FAILURE_STATUSES = {502, 503, 504}


def _encode_password(password: str) -> str:
    """base64(UTF-8(пароль)) — как btoa(TextEncoder().encode(pw)) в кабинете."""
    return base64.b64encode(password.encode("utf-8")).decode("ascii")


def _unwrap(data: Any) -> Any:
    """Снять обёртку {data: ...}, если она есть."""
    if isinstance(data, dict) and "data" in data and len(data) <= 2:
        return data["data"]
    return data


def _find_token(payload: Any, depth: int = 0) -> str | None:
    """Найти JWT в ответе логина (рекурсивно, token / access_token / access)."""
    if depth > 4 or not isinstance(payload, dict):
        return None
    for key in ("token", "access_token", "access"):
        val = payload.get(key)
        if isinstance(val, str) and len(val) > 20:
            return val
    for val in payload.values():
        if isinstance(val, dict):
            found = _find_token(val, depth + 1)
            if found:
                return found
    return None


def _describe(err: BaseException) -> str:
    """Тайм-аут aiohttp — это TimeoutError без текста: назвать его явно."""
    if isinstance(err, asyncio.TimeoutError):
        return "кабинет не ответил за 30 с"
    return str(err) or type(err).__name__


def _slow(what: str, started: float, cookies: tuple[str, ...] = ()) -> None:
    """Медленный запрос (> 5 с) — в журнал: так видно, на каком шаге кабинет тянет."""
    took = time.monotonic() - started
    if took > 5:
        _LOGGER.warning("Кабинет: %s отвечал %.1f с (куки: %s)", what, took, ", ".join(cookies) or "нет")


class CabinetApi:
    """Read-only клиент веб-кабинета."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        token: str | None = None,
        *,
        client: str = CLIENT_WEB,
        user_id: Any = None,
    ) -> None:
        self._session = session
        self._token = token
        # профиль: «web» — как сайт (прежние записи), «mobile» — как приложение HGT Abonent
        self.client = client if client in (CLIENT_WEB, CLIENT_MOBILE) else CLIENT_WEB
        self.user_id = user_id  # id пользователя из ответа входа (заголовок user_id приложения)
        # сервер продлил сессию новым токеном (заголовок опроса чата): когда и сколько раз
        self.token_renewed_at: datetime | None = None
        self.renewals = 0
        # прежний токен держим, пока новый не прошёл хотя бы один запрос: 07.12.2026 новый токен
        # из заголовка получил 401 на первом же использовании (см. _get)
        self._previous_token: str | None = None
        self._logins = 0  # удачных входов: продление ответа, отправленного до нового входа, — от прежней сессии
        self._token_confirmed = True
        # время последнего успешного запроса с токеном (UTC) — для пульса, см. session.py
        self.last_ok_at: datetime | None = None
        # диагностика сессии, только ИМЕНА: какие куки ушли с последним запросом, какие ставил сервер,
        # какие заголовки ответа похожи на продление сессии (session.cookie_report)
        self.cookies_sent: tuple[str, ...] = ()
        self.cookies_set: set[str] = set()
        self.headers_seen: set[str] = set()

    @property
    def token(self) -> str | None:
        return self._token

    def _headers(self, auth: bool = True, json_body: bool = False, form: bool = False) -> dict[str, str]:
        if self.client == CLIENT_MOBILE:
            return self._mobile_headers(form=form)
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": ACCEPT_LANGUAGE,
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _mobile_headers(self, *, form: bool) -> dict[str, str]:
        """Заголовки приложения (OkhttpProvider): на каждом запросе, и на входе тоже.

        Accept приложение не шлёт. Content-Type: application/json стоит на всех запросах, а у формы входа
        OkHttp заменяет его на form-urlencoded — у нас его ставит aiohttp. До входа user_id = -1 и
        «Bearer» без токена (OkHttp обрезает пробел в конце значения).
        """
        headers = {
            "User-Agent": MOBILE_USER_AGENT,
            "os": MOBILE_OS,
            "version": MOBILE_APP_VERSION,
            "Accept-Language": ACCEPT_LANGUAGE,
            "user_id": str(self.user_id if self.user_id is not None else -1),
            "Authorization": f"Bearer {self._token}" if self._token else "Bearer",
        }
        if not form:
            headers["Content-Type"] = "application/json"
        return headers

    def _note_response(self, resp: aiohttp.ClientResponse) -> None:
        """Запомнить имена кук из Set-Cookie и подозрительных заголовков ответа (значения не храним)."""
        self.cookies_set.update(resp.cookies.keys())
        for name in resp.headers:
            if any(k in name.lower() for k in ("token", "auth", "session", "expire")):
                self.headers_seen.add(name)

    def _take_renewed_token(self, resp: aiohttp.ClientResponse, logins: int) -> None:
        """Сервер прислал новый токен (как сайту) — дальше работаем им.

        Если пока запрос был в пути, прошёл новый вход, продление относится к прежней сессии — не берём.
        Продления внутри одной сессии (параллельные запросы) берём, как в 1.5.x.
        """
        if logins != self._logins:
            return
        new = decrypt_token(resp.headers.get(TOKEN_HEADER))
        if new and new != self._token:
            if self._token_confirmed:
                self._previous_token = self._token
            self._token = new
            self._token_confirmed = False
            self.token_renewed_at = datetime.now(timezone.utc)
            self.renewals += 1

    def cookie_note(self) -> str:
        return cookie_report(self.cookies_sent, self.cookies_set, self.headers_seen)

    # ---- капча и вход ----

    async def get_captcha(self) -> dict[str, str]:
        """GET /captcha → {'token': <uuid>, 'image': <base64 png>}."""
        url = f"{API_BASE}{EP_CAPTCHA}"
        try:
            async with self._session.get(
                url, headers=self._headers(auth=False), timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status != 200:
                    try:
                        said = _error_message(await resp.json(content_type=None))
                    except Exception:  # noqa: BLE001 — тело только для журнала
                        said = None
                    raise CabinetCaptchaError(f"captcha HTTP {resp.status}" + (f": {said[:160]}" if said else ""))
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CabinetCaptchaError(f"captcha: {_describe(err)}") from err
        if not isinstance(data, dict) or "image" not in data or "token" not in data:
            raise CabinetCaptchaError("captcha: неожиданный формат ответа")
        return {"token": str(data["token"]), "image": str(data["image"])}

    async def login(
        self,
        *,
        password: str,
        captcha_token: str,
        captcha_result: str,
        username: str = "",
        phone: str = "",
        person_type: int = DEFAULT_PERSON_TYPE,
        lang: str = DEFAULT_LANG,
    ) -> str:
        """POST /population/login-population → JWT.

        Бросает CabinetWrongCaptcha (капча неверна), CabinetWrongPassword (логин/пароль и всё непонятное),
        CabinetApiError (сбой сервера: сеть, 502–504 без тела, «нет связи с базой»).

        Тело — application/x-www-form-urlencoded (как в кабинете: функция H),
        значения строками (remember='true', person_type='0'). JSON сервер не принимает (415).
        """
        if self.client == CLIENT_MOBILE:
            # как UserService.login приложения: пустое поле Retrofit не шлёт, person_type/lang нет
            body = {key: val for key, val in (("username", username), ("phone", phone)) if val}
            body.update(
                password=_encode_password(password),
                remember="false",
                captcha_token=captcha_token,
                captcha_result=captcha_result,
            )
        else:
            body = {
                "username": username,
                "phone": phone,
                "password": _encode_password(password),
                "captcha_token": captcha_token,
                "captcha_result": captcha_result,
                "person_type": str(person_type),
                "lang": lang,
                "remember": "true",
            }
        url = f"{API_BASE}{EP_LOGIN}"
        started = time.monotonic()
        try:
            async with self._session.post(
                url,
                data=body,
                headers=self._headers(auth=False, form=True),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                self._note_response(resp)
                text = await resp.text()
                try:
                    data = await resp.json(content_type=None)
                except Exception:  # noqa: BLE001
                    data = None
                if resp.status != 200:
                    # сервер отдаёт свои коды (напр. 555) + {"ERROR":{"message":...}} — вид ошибки по тексту
                    raise login_failure(resp.status, data, text)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CabinetApiError(f"login: {_describe(err)}") from err
        finally:
            _slow("login", started)

        token = _find_token(data)
        if not token:
            if _error_message(data):
                raise login_failure(200, data, text)
            # возможно, требуется 2FA-шаг — непонятное = стоп (не долбить кабинет)
            raise CabinetWrongPassword(
                "вход принят, но токен не найден в ответе "
                f"(ключи: {list(data.keys()) if isinstance(data, dict) else type(data)})"
            )
        self._token = token
        self._logins += 1
        # новая сессия: прежний токен и его продления забыть, пульс считает от входа
        self._previous_token = None
        self._token_confirmed = True
        self.last_ok_at = datetime.now(timezone.utc)
        user_id = data.get("id") if isinstance(data, dict) else None
        if isinstance(user_id, int) and not isinstance(user_id, bool):
            self.user_id = user_id
        return token

    # ---- данные (Bearer) ----

    async def _get(
        self, path: str, params: dict[str, Any] | None = None, *, raw: str | None = None
    ) -> Any:
        """GET с Bearer. Новый токен от сервера получил 401, ни разу не пройдя, — один повтор прежним."""
        backup = None if self._token_confirmed else self._previous_token
        try:
            return await self._get_once(path, params, raw=raw)
        except CabinetAuthError as err:
            if not backup or backup == self._token:
                raise
            rejected = self._token
            _LOGGER.warning("Кабинет: новый токен от сервера не принят на первом же запросе (%s) — пробую прежний", err)
        self._token = backup
        try:
            data = await self._get_once(path, params, raw=raw)
        except CabinetAuthError:
            self._token = rejected  # не прошёл и прежний — остаёмся на том, что сервер выдал последним
            raise
        _LOGGER.warning("Кабинет: прежний токен принят — работаю им")
        return data

    async def _get_once(
        self, path: str, params: dict[str, Any] | None = None, *, raw: str | None = None
    ) -> Any:
        """Один GET с Bearer. raw — готовый закодированный хвост URL (как encodeURI на сайте)."""
        url: Any = URL(f"{API_BASE}{raw}", encoded=True) if raw is not None else f"{API_BASE}{path}"
        sent, logins = self._token, self._logins
        # JSESSIONID хранит и возвращает сам банк кук сессии HA; имена — для журнала при 401
        jar = self._session.cookie_jar.filter_cookies(url if isinstance(url, URL) else URL(url))
        self.cookies_sent = tuple(sorted(jar.keys()))
        started = time.monotonic()
        try:
            async with self._session.get(
                url,
                params=None if raw is not None else params,
                headers=self._headers(auth=True),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                self._note_response(resp)
                self._take_renewed_token(resp, logins)
                if resp.status in (401, 403):
                    try:
                        body: str | None = await resp.text()
                    except Exception:  # noqa: BLE001 — тело только для журнала
                        body = None
                    note = auth_note(body, TOKEN_HEADER in resp.headers)
                    raise CabinetAuthError(f"{path} HTTP {resp.status} (токен протух?); {note}")
                if resp.status != 200:
                    text = await resp.text()
                    raise CabinetApiError(f"{path} HTTP {resp.status}: {text[:160]}")
                data = await resp.json(content_type=None)
                self.last_ok_at = datetime.now(timezone.utc)
                if sent == self._token:  # этим токеном запрос прошёл — прежний больше не нужен
                    self._token_confirmed = True
                    self._previous_token = None
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CabinetApiError(f"{path}: {_describe(err)}") from err
        finally:
            _slow(path, started, self.cookies_sent)

    async def get_user_chat_id(self) -> Any:
        """id чата поддержки владельца (как сайт после входа). Нет чата — None; создавать НЕ будем."""
        data = await self._get(EP_USER_CHAT)
        rows = data if isinstance(data, list) else _unwrap(data)
        if isinstance(rows, dict):
            rows = rows.get("rows") or rows.get("data") or []
        first = rows[0] if isinstance(rows, list) and rows else None
        return first.get("id") if isinstance(first, dict) else None

    async def ping_chat(self, chat_id: Any) -> None:
        """Опрос чата, как сайт раз в 5 с: в ответе сервер продлевает сессию новым токеном."""
        await self._get(EP_CHATS, {"id": chat_id})

    async def get_customers(self) -> list[dict[str, Any]]:
        data = _unwrap(await self._get(EP_CUSTOMERS, {"lang": DEFAULT_LANG}))
        rows = data.get("rows") if isinstance(data, dict) else data
        return rows or []

    async def get_m_accounts(
        self, customers_id: int | str, month: int, year: int
    ) -> list[dict[str, Any]]:
        data = _unwrap(
            await self._get(
                EP_M_ACCOUNTS,
                {"customers_id": customers_id, "ac_month": month, "ac_year": year},
            )
        )
        rows = data.get("rows") if isinstance(data, dict) else data
        return rows or []

    async def get_gas_rate(self, m_accounts_id: int | str) -> Any:
        return _unwrap(await self._get(EP_GAS_RATE, {"m_accounts_id": m_accounts_id}))

    async def get_gas_rate_tariff(self, m_accounts_id: int | str) -> Any:
        return _unwrap(await self._get(EP_GAS_RATE_TARIFF, {"m_accounts_id": m_accounts_id}))

    async def get_meters(self, customers_id: int | str) -> list[dict[str, Any]]:
        data = await self._get(EP_METERS, {"customers_id": customers_id})
        data = _unwrap(data)
        rows = data.get("rows") if isinstance(data, dict) else data
        return rows or []

    async def get_customer_history(self, customers_id: int | str) -> Any:
        return _unwrap(await self._get(f"{EP_CUSTOMER_HISTORY}/{customers_id}"))

    async def get_payments(self, path: str, customers_id: int | str) -> list[dict[str, Any]]:
        """Все платежи одного канала (payment-rp/munis/ticket/transfer) за всю историю."""
        data = _unwrap(await self._get(path, {"customers_id": customers_id}))
        rows = data.get("rows") if isinstance(data, dict) else data
        return rows or []

    async def get_readings_month(
        self, customers_id: int | str, meters_id: int | str, month: int, year: int, per_page: int = 100
    ) -> Any:
        """Показания счётчика за месяц — тем же запросом, что страница «Счётчик» сайта:
        пагинация матричными параметрами в пути (;sortBy=;descending=;page=;perPage=),
        фильтр — в query (customers_id, meters_id, ac_month, ac_year, orderby_)."""
        matrix = f";sortBy=id;descending=true;page=1;perPage={per_page}"
        query = urlencode(
            {
                "customers_id": customers_id,
                "meters_id": meters_id,
                "ac_month": month,
                "ac_year": year,
                "orderby_": "a.READING_DATE desc",
            },
            quote_via=quote,
        )
        return _unwrap(await self._get(EP_READINGS, raw=f"{EP_READINGS}{matrix}?{query}"))


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def login_failure(status: int, data: Any, text: str) -> CabinetApiError:
    """Неудачный вход → вид ошибки (spec 2026-12-10 §3.6–3.7): капча / пароль и всё непонятное / сбой сервера."""
    msg = _error_message(data) or ""
    low = msg.lower()
    err = data.get("ERROR") if isinstance(data, dict) else None
    code = _int_or_none(err.get("code")) if isinstance(err, dict) else None
    if code in SERVER_FAILURE_CODES or any(t in low for t in SERVER_FAILURE_TEXTS):
        return CabinetApiError(f"login HTTP {status}: сбой сервера: {msg[:160]}")
    # точных текстов сервера ещё нет: где упомянут пароль — стоп, даже если и капча (не заблокировать кабинет)
    if msg and any(w in low for w in CAPTCHA_WORDS) and not any(w in low for w in PASSWORD_WORDS):
        return CabinetWrongCaptcha(msg)
    if not msg and status in SERVER_FAILURE_STATUSES:
        return CabinetApiError(f"login HTTP {status}: {text[:200]}")
    if msg:
        return CabinetWrongPassword(msg)
    return CabinetWrongPassword(f"login HTTP {status}: непонятный ответ ({len(text)} байт)")


def _error_message(data: Any) -> str | None:
    if isinstance(data, dict):
        err = data.get("ERROR") or data.get("error")
        if isinstance(err, dict):
            for key in ("message", "description", "msg"):
                val = err.get(key)
                if isinstance(val, str) and val:
                    return val
        for key in ("message", "error", "detail", "msg"):
            val = data.get(key)
            if isinstance(val, str) and val:
                return val
    return None
