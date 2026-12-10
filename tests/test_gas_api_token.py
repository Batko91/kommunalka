"""Новый токен из заголовка не принят сервером — клиент пробует прежний. python -I tests/test_gas_api_token.py

07.12.2026 22:09:43 сервер прислал новый токен, а в 22:10:43 тот же токен на первом же запросе получил 401.
Здесь сервер — заглушка с набором действующих токенов; запросы идут через настоящий CabinetApi._get.
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas.api import CabinetApi, CabinetAuthError  # noqa: E402
from kommunalka.gas.token_crypto import TOKEN_HEADER, encrypt_token  # noqa: E402

OLD = "A" * 40
NEW = "B" * 40
ERR_401 = '{"ERROR":{"status":401,"message":"session"}}'


class Resp:
    def __init__(self, status: int, body: str = "{}", headers: dict | None = None) -> None:
        self.status, self.body, self.headers, self.cookies = status, body, headers or {}, {}

    async def text(self) -> str:
        return self.body

    async def json(self, content_type=None):
        return json.loads(self.body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Jar:
    def filter_cookies(self, url):
        return {}


class Server:
    """Принимает токены из valid; renew_to — какой токен прислать в заголовке следующего успешного ответа."""

    def __init__(self, valid: set[str]) -> None:
        self.valid, self.renew_to, self.sent, self.cookie_jar = valid, None, [], Jar()

    def get(self, url, params=None, headers=None, timeout=None):
        token = headers["Authorization"].removeprefix("Bearer ")
        self.sent.append(token)
        if token not in self.valid:
            return Resp(401, ERR_401)
        extra = {}
        if self.renew_to:
            extra[TOKEN_HEADER] = encrypt_token(self.renew_to)
            self.renew_to = None
        return Resp(200, "[]", extra)


async def renewed(server: Server) -> CabinetApi:
    """Клиент со старым токеном, сервер в первом ответе присылает новый."""
    api = CabinetApi(server, token=OLD)
    server.renew_to = NEW
    await api.ping_chat(1)
    return api


async def main() -> None:
    # 1. Новый токен не принят на первом запросе, прежний ещё действует → запрос проходит прежним
    server = Server({OLD})
    api = await renewed(server)
    check("после продления клиент работает новым токеном", api.token, NEW)
    await api.ping_chat(1)
    check("новый отклонён → повтор прежним", server.sent, [OLD, NEW, OLD])
    check("дальше работаем прежним", api.token, OLD)

    # 2. Новый токен уже прошёл хотя бы раз → его 401 не лечим прежним (тот уже не нужен)
    server = Server({OLD, NEW})
    api = await renewed(server)
    await api.ping_chat(1)  # новый подтверждён
    server.valid = set()
    server.sent.clear()
    try:
        await api.ping_chat(1)
        check("подтверждённый токен: 401 поднимается", "нет ошибки", "CabinetAuthError")
    except CabinetAuthError as err:
        check("подтверждённый токен: один запрос, без повтора", server.sent, [NEW])
        check("в ошибке — что ответил сервер", "ERROR status=401" in str(err), True)

    # 3. Отклонены оба → ошибка; остаёмся на новом токене (его сервер выдал последним)
    server = Server({OLD})
    api = await renewed(server)
    server.valid = set()
    server.sent.clear()
    try:
        await api.ping_chat(1)
        check("оба отклонены: 401 поднимается", "нет ошибки", "CabinetAuthError")
    except CabinetAuthError:
        check("оба отклонены: новый, потом прежний", server.sent, [NEW, OLD])
        check("оба отклонены: токен — новый", api.token, NEW)

    # 4. Без продления повторов нет: 401 при единственном токене — один запрос
    server = Server(set())
    api = CabinetApi(server, token=OLD)
    try:
        await api.ping_chat(1)
    except CabinetAuthError:
        pass
    check("без продления — один запрос", server.sent, [OLD])

    # 5. Пока запрос шёл старым токеном, интеграция вошла заново: продление старой сессии не затирает новый токен
    FRESH = "C" * 40

    class Racing(Server):
        def get(self, url, params=None, headers=None, timeout=None):
            resp = super().get(url, params, headers, timeout)
            api._token, api._token_confirmed = FRESH, True  # вход закончился, пока ответ был в пути
            api._logins += 1
            return resp

    server = Racing({OLD})
    api = CabinetApi(server, token=OLD)
    server.renew_to = NEW
    await api.ping_chat(1)
    check("продление устаревшего запроса не берём — работаем токеном нового входа", (api.token, api.renewals), (FRESH, 0))

    # 6. Два запроса одной сессии в пути: первый ответ уже сменил токен — продление второго берём (как в 1.5.x)
    T2, T3 = "D" * 40, "E" * 40

    class Overlap(Server):
        def get(self, url, params=None, headers=None, timeout=None):
            resp = super().get(url, params, headers, timeout)
            api._token, api._token_confirmed = T2, False  # продление из ответа на параллельный запрос
            return resp

    server = Overlap({OLD})
    api = CabinetApi(server, token=OLD)
    server.renew_to = T3
    await api.ping_chat(1)
    check("в одной сессии продление параллельного запроса берётся", api.token, T3)


asyncio.run(main())
finish()
