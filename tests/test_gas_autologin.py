"""Газ входит сама: автомат решений (spec 2026-12-10 §3, §7). python -I tests/test_gas_autologin.py

FakeIO — поддельный кабинет: сценарии ответов распознавателя, сервера и владельца; часы идут вперёд на паузах.
"""
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas import autologin as al  # noqa: E402

T0 = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
PNG = b"\x89PNG fake"


class FakeIO:
    def __init__(self, *, confident=(), logins=(), answers=(), fetch_fail=0):
        self.t = T0
        self.confident, self.logins, self.answers = list(confident), list(logins), list(answers)
        self.fetch_fail = fetch_fail
        self.sleeps: list[float] = []
        self.calls: list[str] = []
        self.ready: list[int] = []  # перед капчей для пуша — сколько было скачиваний до этого
        self.n = 0

    def now(self):
        return self.t

    async def sleep(self, s):
        self.sleeps.append(s)
        self.t += timedelta(seconds=s)

    async def before_push(self):
        self.ready.append(self.calls.count("fetch"))

    async def fetch_captcha(self):
        self.calls.append("fetch")
        if self.fetch_fail:
            self.fetch_fail -= 1
            return None
        self.n += 1
        return f"tok{self.n}", PNG

    async def solve(self, png):
        self.calls.append("solve")
        return "ABC123", self.confident.pop(0) if self.confident else True

    async def login(self, token, answer):
        self.calls.append(f"login:{answer}")
        return self.logins.pop(0)

    async def ask_owner(self, png, reason):
        self.calls.append(f"push:{reason}")
        return self.answers.pop(0) if self.answers else None


async def run(io, deaths=1, solver=True):
    return await al.run_autologin(io, al.AutoLogin(deaths_24h=deaths, solver_ready=solver))


async def main() -> None:
    io = FakeIO(logins=[al.OK])
    out = await run(io)
    check("удачный вход с первой капчи", (out.ok, out.via, out.attempts, out.captchas), (True, "solver", 0, 1))
    check("порядок: капча → распознать → вход", io.calls, ["fetch", "solve", "login:ABC123"])

    io = FakeIO(confident=[False, False, True], logins=[al.OK])
    out = await run(io)
    check("неуверен → другая капча, попытка не тратится", (out.ok, out.captchas, out.attempts), (True, 3, 0))
    check("между капчами пауза 3 с", io.sleeps, [3.0, 3.0])

    io = FakeIO(logins=[al.WRONG_CAPTCHA, al.OK])
    out = await run(io)
    check("неверная капча → пауза 30 с и новая", (out.ok, out.attempts, io.sleeps), (True, 1, [30.0]))

    io = FakeIO(logins=[al.WRONG_CAPTCHA] * 5 + [al.OK], answers=["XYZ789"])
    out = await run(io)
    check("5 неверных капч → пуш, ответ владельца → вход", (out.ok, out.via, out.attempts, out.pushes), (True, "push", 5, 1))
    check("пуш — с причиной «попытки», вход — с ответом владельца", io.calls[-2:], ["push:attempts", "login:XYZ789"])

    io = FakeIO(confident=[False] * 15)
    out = await run(io)
    check("15 неуверенных капч → пуш; нет ответа → нужен вход", (out.ok, out.reason, out.captchas, out.pushes),
          (False, al.R_NO_ANSWER, 15, 1))

    io = FakeIO(logins=[al.WRONG_PASSWORD])
    out = await run(io)
    check("неверный пароль (и всё непонятное) → стоп без пуша", (out.ok, out.reason, out.pushes), (False, al.R_WRONG_PASSWORD, 0))

    io = FakeIO(logins=[al.SERVER_ERROR] * 13)
    out = await run(io)
    check("сбой сервера: ждём по 5 мин, попытки не тратятся", (io.sleeps[:3], out.attempts), ([300.0] * 3, 0))
    check("сбой больше часа → пуш с причиной «сервер»", (io.calls[-1], out.reason), ("push:server", al.R_NO_ANSWER))
    check("за час — 13 входов (0, 5, …, 60 мин)", sum(c.startswith("login") for c in io.calls), 13)

    io = FakeIO(fetch_fail=2, logins=[al.OK])
    out = await run(io)
    check("капча не скачалась → 5 мин и снова", (out.ok, io.sleeps, out.captchas), (True, [300.0, 300.0], 1))

    io = FakeIO(answers=["QWE456"], logins=[al.OK])
    out = await run(io, deaths=4)
    check("4-я смерть за сутки → сразу пуш", (out.ok, out.via, io.calls[:2]), (True, "push", ["fetch", "push:too_many_deaths"]))
    out = await run(FakeIO(logins=[al.OK]), deaths=3)
    check("3-я смерть за сутки — ещё сама", out.via, "solver")

    io = FakeIO(answers=["QWE456"], logins=[al.OK])
    out = await run(io, solver=False)
    check("нет распознавателя (открытая версия) → сразу пуш", (out.ok, io.calls[1]), (True, "push:no_solver"))
    check("перед капчей для пуша — ждать готовности HA (до скачивания)", io.ready, [0])

    io = FakeIO(logins=[al.WRONG_CAPTCHA] * 5 + [al.WRONG_CAPTCHA, al.OK], answers=["OLD111", "NEW222"])
    out = await run(io)
    check("капча из пуша не подошла → одна новая пушем", (out.ok, out.pushes, io.calls[-1]), (True, 2, "login:NEW222"))

    io = FakeIO(logins=[al.WRONG_CAPTCHA] * 5 + [al.SERVER_ERROR, al.WRONG_CAPTCHA], answers=["A", "B"])
    out = await run(io)
    check("и вторая не подошла → нужен вход", (out.ok, out.reason, out.pushes), (False, al.R_PUSH_FAILED, 2))

    io = FakeIO(logins=[al.WRONG_CAPTCHA] * 5 + [al.WRONG_PASSWORD], answers=["A"])
    out = await run(io)
    check("после пуша сервер: неверный пароль → стоп", (out.ok, out.reason), (False, al.R_WRONG_PASSWORD))

    io = FakeIO(logins=[al.WRONG_CAPTCHA] * 5, answers=[None])
    out = await run(io)
    check("30 мин без ответа → нужен вход", (out.ok, out.reason), (False, al.R_NO_ANSWER))

    class CrashingSolver(FakeIO):
        async def solve(self, png):
            self.calls.append("solve")
            if self.calls.count("solve") == 1:
                raise ValueError("картинка не того размера")
            return "ABC123", True

    io = CrashingSolver(logins=[al.OK])
    out = await run(io)
    check("распознаватель упал → другая капча, вход не обрывается", (out.ok, out.via, out.captchas), (True, "solver", 2))

    io = FakeIO(fetch_fail=2, answers=["QWE456"], logins=[al.OK])
    out = await run(io, solver=False)
    check("капча для пуша не скачалась → 5 мин и снова, пуш один",
          (out.ok, out.via, out.pushes, io.sleeps), (True, "push", 1, [300.0, 300.0]))

    io = FakeIO(logins=[al.SERVER_ERROR] * 10 + [al.WRONG_CAPTCHA] + [al.SERVER_ERROR] * 3 + [al.OK])
    out = await run(io)
    check("сервер ожил (ответил по делу) → новый сбой ждёт свой час, а не сразу пуш",
          (out.ok, out.via, out.pushes), (True, "solver", 0))

    # флаги координатора вокруг входа (ревью 10.12: C1, I1, I6)
    f = al.SessionFlags()
    check("сначала: сама входит, пульс идёт", (f.can_auto(), f.pulse_allowed(False)), (True, True))
    f.started(manual=False)
    check("идёт самостоятельный вход — пульс молчит (токен мёртв)", f.pulse_allowed(True), False)
    check("сама не вошла → владельца в настройки", f.failed(al.R_NO_ANSWER), True)
    check("после неудачи: сама больше не пробует, пульс молчит", (f.can_auto(), f.pulse_allowed(False)), (False, False))
    check("кнопка после неудачи разрешена", f.press_refusal(), None)
    f.started(manual=True)
    f.succeeded()
    check("вход кнопкой удался → всё снова работает (пульс, сама)", (f.can_auto(), f.pulse_allowed(False)), (True, True))
    f = al.SessionFlags()
    f.started(manual=True)
    check("вход кнопкой при живой сессии — пульс идёт", f.pulse_allowed(True), True)
    check("кнопка не вошла (не пароль) — в настройки не зовём", f.failed(al.R_NO_ANSWER), False)
    check("…и сессию не хороним", (f.pulse_allowed(False), f.can_auto()), (True, True))
    f.started(manual=True)
    check("кнопка: пароль не подошёл → в настройки", f.failed(al.R_WRONG_PASSWORD), True)
    check("…живая сессия работает дальше, сама больше не пробует", (f.pulse_allowed(False), f.can_auto()), (True, False))
    check("…и кнопка не пробует этот пароль снова", f.press_refusal() is not None, True)

    stamps = [(T0 - timedelta(hours=h)).isoformat() for h in (1, 5, 23, 25)] + ["мусор", "2026-12-10T10:00:00"]
    check("смерти за 24 ч: старше суток, мусор и время без пояса — прочь", al.recent_deaths(stamps, T0), stamps[:3])
    check("лимиты владельца", (al.Limits().attempts, al.Limits().captchas, al.Limits().deaths_per_day), (5, 15, 3))


import base64  # noqa: E402
import json  # noqa: E402

from kommunalka.gas.api import CabinetApi  # noqa: E402
from kommunalka.gas.autologin_io import CabinetLoginIO  # noqa: E402

PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\n real").decode()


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
    """Поддельный кабинет: капчи по очереди, ответы на вход по сценарию; запоминает формы входа."""

    def __init__(self, logins, captcha_status=200):
        self.logins, self.forms, self.captcha_status, self.n = list(logins), [], captcha_status, 0

    def get(self, url, params=None, headers=None, timeout=None):
        self.n += 1
        if self.captcha_status != 200:
            return Resp(self.captcha_status, "")
        return Resp(200, json.dumps({"image": "data:image/png;base64," + PNG_B64, "token": f"cap{self.n}"}))

    def post(self, url, data=None, headers=None, timeout=None):
        self.forms.append(data)
        status, body = self.logins.pop(0)
        return Resp(status, body)


def wrong(msg, code=None):
    e = {"message": msg} | ({"code": code} if code is not None else {})
    return json.dumps({"ERROR": e}, ensure_ascii=False)


async def cabinet_run(logins, *, confident=True, answers=(), captcha_status=200, deaths=1):
    server = Cabinet(logins, captcha_status)
    api = CabinetApi(server, client="mobile")
    clock = {"t": T0}
    answers = list(answers)
    seen = []

    async def solve(png):
        seen.append(png)
        return "ABC123", confident

    async def ask_owner(png, reason):
        return answers.pop(0) if answers else None

    async def sleep(s):
        clock["t"] += timedelta(seconds=s)

    io = CabinetLoginIO(api, username="login", password="pw", solve=solve, ask_owner=ask_owner,
                        sleep=sleep, now=lambda: clock["t"])
    out = await al.run_autologin(io, al.AutoLogin(deaths_24h=deaths, solver_ready=True))
    return out, server, api, seen


async def cabinet_main() -> None:
    out, server, api, seen = await cabinet_run([(200, json.dumps({"token": "N" * 40, "id": 5}))])
    check("кабинет: вход, новый токен у клиента", (out.ok, api.token, api.user_id), (True, "N" * 40, 5))
    check("кабинет: вход «как сайт», с токеном капчи и ответом",
          (api.client, server.forms[0]["captcha_token"], server.forms[0]["captcha_result"], server.forms[0]["person_type"]),
          ("web", "cap1", "ABC123", "0"))
    check("кабинет: распознаватель получил PNG без префикса data:", seen[0][:4], b"\x89PNG")
    out, server, api, _ = await cabinet_run([(400, wrong("Капча введена неверно"))] * 2 + [(200, json.dumps({"token": "M" * 40}))])
    check("кабинет: две неверные капчи, третья — вход", (out.ok, out.attempts, out.captchas), (True, 2, 3))
    out, server, api, _ = await cabinet_run([(400, wrong("Неверный логин или пароль"))])
    check("кабинет: неверный пароль — стоп после одной попытки", (out.ok, out.reason, len(server.forms)),
          (False, al.R_WRONG_PASSWORD, 1))
    out, server, api, _ = await cabinet_run([(555, wrong("Не удалось подключиться к базе данных", -7)),
                                             (200, json.dumps({"token": "K" * 40}))])
    check("кабинет: сбой базы — подождать и войти, попытка не потрачена", (out.ok, out.attempts), (True, 0))
    out, server, api, _ = await cabinet_run([(400, wrong("Неверный логин или пароль"))])
    check("кабинет: вход не удался — клиент остаётся прежним (мобильный)", api.client, "mobile")
    out, server, api, _ = await cabinet_run([], captcha_status=503, answers=[])
    check("кабинет: капча недоступна час → пуш (капчи тоже нет) → нужен вход", (out.ok, out.reason), (False, al.R_SERVER))


asyncio.run(main())
asyncio.run(cabinet_main())
finish()
