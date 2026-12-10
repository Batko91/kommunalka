"""Вход и запросы газа «как мобильное приложение». python -I tests/test_gas_mobile.py

10.12.2026 разобран APK «HGT Abonent» 1.0.22 (re/hgt_customer_api.md): тот же бэкенд, но приложение шлёт
свои заголовки (os, version, user_id, UA OkHttp), в форме входа нет person_type/lang, remember=false,
и токен НЕ продлевает. Веб-профиль (сайт) должен остаться как был — им живёт текущий токен до перевхода.
"""
import asyncio
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas.api import CabinetApi  # noqa: E402
from kommunalka.gas.const import CLIENT_MOBILE, CLIENT_WEB  # noqa: E402
from kommunalka.gas.token_crypto import TOKEN_HEADER, encrypt_token  # noqa: E402

TOKEN = "T" * 40
LOGIN_REPLY = json.dumps({"id": 77, "token": TOKEN, "login": "x"})


class Resp:
    def __init__(self, status: int, body: str = "[]", headers: dict | None = None) -> None:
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
    def __init__(self) -> None:
        self.gets: list[dict] = []
        self.posts: list[tuple[dict, dict]] = []
        self.renew_to: str | None = None
        self.cookie_jar = Jar()

    def get(self, url, params=None, headers=None, timeout=None):
        self.gets.append(dict(headers))
        extra = {}
        if self.renew_to:
            extra[TOKEN_HEADER] = encrypt_token(self.renew_to)
            self.renew_to = None
        return Resp(200, "[]", extra)

    def post(self, url, data=None, headers=None, timeout=None):
        self.posts.append((dict(data), dict(headers)))
        return Resp(200, LOGIN_REPLY)


async def login(api: CabinetApi) -> str:
    return await api.login(username="abonent", phone="", password="пароль1",
                           captcha_token="cap-uuid", captcha_result="42")


async def main() -> None:
    # 1. Вход как приложение: поля формы и заголовки
    server = Server()
    api = CabinetApi(server, client=CLIENT_MOBILE)
    token = await login(api)
    form, headers = server.posts[0]
    check("мобильный вход: токен из ответа", token, TOKEN)
    check("мобильный вход: id пользователя запомнен (для заголовка user_id)", api.user_id, 77)
    check("мобильный вход: поля формы как у приложения", sorted(form),
          ["captcha_result", "captcha_token", "password", "remember", "username"])
    check("мобильный вход: remember=false", form["remember"], "false")
    check("мобильный вход: пароль base64(UTF-8)", base64.b64decode(form["password"]).decode("utf-8"), "пароль1")
    check("мобильный вход: заголовки приложения",
          {k: headers.get(k) for k in ("User-Agent", "os", "version", "user_id", "Authorization")},
          {"User-Agent": "okhttp/4.12.0", "os": "android", "version": "1.0.22", "user_id": "-1",
           "Authorization": "Bearer"})
    check("мобильный вход: Content-Type формы ставит aiohttp, не мы", "Content-Type" in headers, False)

    # 2. Запросы данных после входа: заголовки приложения с user_id и токеном
    await api.get_customers()
    got = server.gets[0]
    check("мобильный GET: заголовки приложения",
          {k: got.get(k) for k in ("User-Agent", "os", "version", "user_id", "Authorization", "Content-Type")},
          {"User-Agent": "okhttp/4.12.0", "os": "android", "version": "1.0.22", "user_id": "77",
           "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    check("мобильный GET: Accept приложение не шлёт", "Accept" in got, False)

    # 3. Запись после перезапуска HA: клиент собран из сохранённых token/client/user_id
    server = Server()
    api = CabinetApi(server, token=TOKEN, client=CLIENT_MOBILE, user_id=77)
    await api.get_customers()
    check("из записи: user_id и токен в заголовках",
          (server.gets[0]["user_id"], server.gets[0]["Authorization"]), ("77", f"Bearer {TOKEN}"))

    # 4. Если сервер всё же пришлёт новый токен мобильному клиенту — берём его (как веб), счётчик растёт
    server.renew_to = "N" * 40
    await api.get_customers()
    check("мобильный: продление от сервера не теряем", (api.token, api.renewals), ("N" * 40, 1))

    # 5. Веб-профиль не изменился: им живёт нынешний токен до перевхода владельца
    server = Server()
    api = CabinetApi(server, token=TOKEN)
    check("по умолчанию — веб", api.client, CLIENT_WEB)
    await api.get_customers()
    got = server.gets[0]
    check("веб GET: прежний UA и Accept, без заголовков приложения",
          (got.get("User-Agent"), "Accept" in got, "os" in got, "user_id" in got),
          ("Mozilla/5.0", True, False, False))
    server = Server()
    api = CabinetApi(server)
    await login(api)
    form, _headers = server.posts[0]
    check("веб вход: прежняя форма (person_type, lang, remember=true, phone пустой)",
          (form.get("person_type"), form.get("lang"), form.get("remember"), form.get("phone")),
          ("0", "ru", "true", ""))

    # 6. Неизвестный профиль из записи → веб (не ломать старые записи)
    check("неизвестный профиль → веб", CabinetApi(Server(), client="???").client, CLIENT_WEB)


asyncio.run(main())
finish()
