"""Неудачный вход в кабинет газа → вид ошибки (spec 2026-12-10 §3.6–3.7). python -I tests/test_gas_login_errors.py"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas.api import (  # noqa: E402
    CabinetApi,
    CabinetApiError,
    CabinetAuthError,
    CabinetWrongCaptcha,
    CabinetWrongPassword,
)


class Resp:
    def __init__(self, status: int, body: str) -> None:
        self.status, self.body, self.headers, self.cookies = status, body, {}, {}

    async def text(self) -> str:
        return self.body

    async def json(self, content_type=None):
        return json.loads(self.body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Server:
    def __init__(self, status: int = 200, body: str = "{}", exc: BaseException | None = None) -> None:
        self.status, self.body, self.exc, self.form = status, body, exc, None

    def post(self, url, data=None, headers=None, timeout=None):
        if self.exc:
            raise self.exc
        self.form = data
        return Resp(self.status, self.body)


async def attempt(status: int, body: str, exc: BaseException | None = None) -> BaseException | None:
    api = CabinetApi(Server(status, body, exc))
    try:
        await api.login(password="p", captcha_token="t", captcha_result="ABC123", username="u")
    except CabinetApiError as err:
        return err
    return None


def err(msg: str, code=None) -> str:
    e = {"message": msg}
    if code is not None:
        e["code"] = code
    return json.dumps({"ERROR": e}, ensure_ascii=False)


async def main() -> None:
    e = await attempt(400, err("Капча введена неверно"))
    check("неверная капча (рус.)", type(e).__name__, "CabinetWrongCaptcha")
    check("неверная капча — это и отказ входа (мастер входа ловит CabinetAuthError)", isinstance(e, CabinetAuthError), True)
    check("неверная капча (англ.)", type(await attempt(555, err("Invalid captcha"))).__name__, "CabinetWrongCaptcha")
    check("неверная капча (узб.)", type(await attempt(555, err("Kapcha noto'g'ri"))).__name__, "CabinetWrongCaptcha")
    # настоящий ответ сервера на неверную капчу (снят 10.12.2026 22:57 при «Перенастроить», код ответа не записан)
    real = "Капча не совпала, пожалуйста, попробуйте снова"
    for status in (400, 555, 200):
        check(f"настоящий текст сервера, HTTP {status} → капча", type(await attempt(status, err(real))).__name__,
              "CabinetWrongCaptcha")
    check("неверный пароль (рус.)", type(await attempt(400, err("Неверный логин или пароль"))).__name__,
          "CabinetWrongPassword")
    check("неверный пароль (узб.)", type(await attempt(555, err("Login yoki parol noto'g'ri"))).__name__,
          "CabinetWrongPassword")
    # ревью 10.12 (I5): точных текстов сервера ещё нет — где упомянут пароль, там стоп (не заблокировать кабинет)
    check("«логин, пароль или капча» → как неверный пароль", type(await attempt(400, err("Неверный логин, пароль или капча"))).__name__,
          "CabinetWrongPassword")
    check("«parol yoki kapcha» → как неверный пароль", type(await attempt(555, err("Parol yoki kapcha noto'g'ri"))).__name__,
          "CabinetWrongPassword")
    e = await attempt(555, err("Не удалось подключиться к базе данных. Попробуйте позже", -7))
    check("сбой базы (как 10.12 18:03) — сбой сервера, не отказ входа",
          (type(e).__name__, isinstance(e, CabinetAuthError)), ("CabinetApiError", False))
    check("код -7 строкой — тоже сбой", type(await attempt(555, err("x", "-7"))).__name__, "CabinetApiError")
    check("502 без тела-JSON — сбой", type(await attempt(502, "<html>Bad gateway</html>")).__name__, "CabinetApiError")
    check("504 пустой — сбой", type(await attempt(504, "")).__name__, "CabinetApiError")
    check("500 непонятный — стоп (как неверный пароль)", type(await attempt(500, "<html>oops</html>")).__name__,
          "CabinetWrongPassword")
    check("200 без токена и без ошибки — стоп", type(await attempt(200, json.dumps({"ok": True}))).__name__,
          "CabinetWrongPassword")
    check("200 с ошибкой капчи в теле", type(await attempt(200, err("Капча неверна"))).__name__, "CabinetWrongCaptcha")
    check("тайм-аут — сбой", type(await attempt(0, "", exc=asyncio.TimeoutError())).__name__, "CabinetApiError")

    server = Server(200, json.dumps({"token": "T" * 40, "id": 7}))
    api = CabinetApi(server, token="O" * 40)
    api._previous_token, api._token_confirmed = "P" * 40, False
    token = await api.login(password="p", captcha_token="t", captcha_result="ABC123", username="u")
    check("вход: токен", token, "T" * 40)
    check("после входа прежний токен забыт", (api._previous_token, api._token_confirmed), (None, True))
    check("после входа есть время успешного запроса (пульс начнётся)", api.last_ok_at is not None, True)
    check("форма «как сайт»: капча и remember", (server.form["captcha_result"], server.form["remember"]), ("ABC123", "true"))


asyncio.run(main())
finish()
