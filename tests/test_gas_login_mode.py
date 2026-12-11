"""Вход в кабинет газа по логину или по телефону (1.7.0). python -I tests/test_gas_login_mode.py

Сайт: вкладки «Через логин» / «По телефону»; поле телефона с префиксом (+998) и маской ## ### ## ##,
в запрос уходят 9 цифр, второе поле пустое (re/dyn/cabinet_index.js, http-*.js).
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas.api import CabinetApi  # noqa: E402
from kommunalka.gas.autologin_io import CabinetLoginIO  # noqa: E402
from kommunalka.gas.const import (  # noqa: E402
    CONF_LOGIN_MODE,
    CONF_PHONE,
    CONF_USERNAME,
    LOGIN_MODE_LOGIN,
    LOGIN_MODE_PHONE,
)
from kommunalka.gas.login_id import login_fields, normalize_phone  # noqa: E402

# ---- номер, как его ввёл человек → 9 цифр для кабинета ----
for text, want in (
    ("901234567", "901234567"),
    ("+998 90 123-45-67", "901234567"),
    ("998901234567", "901234567"),
    ("(90) 123 45 67", "901234567"),
    (" 90 123 45 67 ", "901234567"),
    ("90123456", None),          # 8 цифр
    ("99890123456", None),       # 11 цифр
    ("+7 916 123 45 67", None),  # чужая страна
    ("1998901234567", None),     # лишняя цифра впереди
    ("", None),
    ("abonent", None),
):
    check(f"номер {text!r}", normalize_phone(text), want)

# ---- что слать в кабинет по данным записи ----
check("запись «по телефону»: телефон, логин пустой",
      login_fields({CONF_LOGIN_MODE: LOGIN_MODE_PHONE, CONF_PHONE: "901234567", CONF_USERNAME: ""}),
      {"username": "", "phone": "901234567"})
check("запись «по логину»: логин, телефон пустой",
      login_fields({CONF_LOGIN_MODE: LOGIN_MODE_LOGIN, CONF_PHONE: "abonent", CONF_USERNAME: "abonent"}),
      {"username": "abonent", "phone": ""})
check("старая запись без способа — по логину (мастер до 1.7.0 клал логин в phone и username)",
      login_fields({CONF_PHONE: "abonent", CONF_USERNAME: "abonent"}),
      {"username": "abonent", "phone": ""})
check("старая запись только с phone — логин из него",
      login_fields({CONF_PHONE: "abonent"}),
      {"username": "abonent", "phone": ""})


# ---- автовход по телефону: форма входа как у сайта ----
class Resp:
    def __init__(self, status, body):
        self.status, self.body, self.headers, self.cookies = status, body, {}, {}

    async def text(self):
        return self.body

    async def json(self, content_type=None):
        return json.loads(self.body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Cabinet:
    def __init__(self):
        self.forms = []

    def get(self, url, params=None, headers=None, timeout=None):
        return Resp(200, json.dumps({"image": "iVBORw0KGgo=", "token": "cap1"}))

    def post(self, url, data=None, headers=None, timeout=None):
        self.forms.append(data)
        return Resp(200, json.dumps({"token": "T" * 40, "id": 7}))


async def autologin_by(fields: dict) -> dict:
    server = Cabinet()

    async def never(*_):
        raise AssertionError("не нужен")

    io = CabinetLoginIO(CabinetApi(server), **fields, password="pw", solve=never, ask_owner=never)
    check(f"автовход {fields}: вошёл", await io.login("cap1", "ABC123"), "ok")
    return server.forms[0]


form = asyncio.run(autologin_by(login_fields({CONF_LOGIN_MODE: LOGIN_MODE_PHONE, CONF_PHONE: "901234567"})))
check("автовход по телефону: phone = 9 цифр, username пустой", (form["phone"], form["username"]), ("901234567", ""))
form = asyncio.run(autologin_by(login_fields({CONF_PHONE: "abonent", CONF_USERNAME: "abonent"})))
check("автовход старой записи: username = логин, phone пустой", (form["username"], form["phone"]), ("abonent", ""))

finish()
