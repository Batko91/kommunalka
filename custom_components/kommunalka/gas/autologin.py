"""Газ входит сама: решения самостоятельного входа (spec 2026-12-10 §3). Без Home Assistant и без сети.

AutoLogin решает, что делать дальше, по тому, что уже случилось; run_autologin исполняет решения через LoginIO
(настоящий — autologin_io.CabinetLoginIO, в тестах — поддельный). Лимиты — слова владельца 10.12.2026:
5 попыток входа, капча пушем, если сама не смогла.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

_LOGGER = logging.getLogger(__name__)

# ответ сервера на вход (autologin_io переводит исключения api.py в эти слова)
OK = "ok"
WRONG_CAPTCHA = "wrong_captcha"
WRONG_PASSWORD = "wrong_password"  # и всё непонятное: больше не пробовать (не заблокировать кабинет)
SERVER_ERROR = "server_error"

# действия
FETCH = "fetch_captcha"
LOGIN = "login"
PUSH = "push_captcha"
REAUTH = "ask_reauth"
DONE = "done"

# почему зовём владельца
R_DEATHS = "too_many_deaths"
R_NO_SOLVER = "no_solver"
R_ATTEMPTS = "attempts"
R_CAPTCHAS = "captchas"
R_WRONG_PASSWORD = "wrong_password"
R_NO_ANSWER = "no_answer"
R_PUSH_FAILED = "push_failed"


@dataclass(frozen=True)
class Limits:
    attempts: int = 5  # попыток входа с ответом распознавателя на одну смерть сессии
    captchas: int = 15  # капч для распознавателя на одну смерть (всех скачанных, включая отправленные)
    captcha_pause: float = 3.0  # между капчами, с — бережём сервер
    wrong_captcha_pause: float = 30.0
    server_pause: float = 300.0  # сбой сервера: ждать 5 мин
    server_window: timedelta = timedelta(hours=1)  # … и так первый час
    server_long_pause: float = 900.0  # дольше часа — раз в 15 мин, пока сервер не оживёт
    deaths_per_day: int = 3  # больше смертей за 24 ч — сама не входит, сразу пуш
    push_wait: float = 1800.0  # ответа из пуша ждём 30 мин
    push_retries: int = 1  # капча из пуша не подошла (устарела) — ещё одна


@dataclass(frozen=True)
class Action:
    kind: str
    delay: float = 0.0  # подождать перед действием, с
    reason: str = ""


class AutoLogin:
    """Решения одного самостоятельного входа (одна смерть сессии)."""

    def __init__(self, *, deaths_24h: int, solver_ready: bool, limits: Limits = Limits()) -> None:
        self.limits = limits
        self.attempts = 0  # неверных капч от распознавателя
        self.captchas = 0  # капч, скачанных для распознавателя
        self.pushes = 0
        self.via = ""
        self.server_since: datetime | None = None  # с какого времени сервер подряд не работает
        self.long_outage = False  # … и это уже дольше server_window
        self._push_phase = False
        self._push_reason = ""
        self._counted_from = 0  # лимит капч считать отсюда (после сбоя сервера на входе — заново)
        if deaths_24h > limits.deaths_per_day:
            self._next = self._push(R_DEATHS)
        elif not solver_ready:
            self._next = self._push(R_NO_SOLVER)
        else:
            self._next = Action(FETCH)

    def next(self) -> Action:
        return self._next

    def _push(self, reason: str) -> Action:
        self._push_phase = True
        self._push_reason = reason
        self.pushes += 1
        return Action(PUSH, reason=reason)

    def _another_captcha(self, delay: float) -> Action:
        if self.captchas - self._counted_from >= self.limits.captchas:
            return self._push(R_CAPTCHAS)
        return Action(FETCH, delay=delay)

    def _server_wait(self, now: datetime) -> float:
        """Сбой сервера: сколько ждать до следующей пробы. Срока нет: 27.12.2026 база кабинета лежала больше
        4 часов, и войти не мог никто — звать владельца бесполезно, он получил бы ту же ошибку."""
        self.server_since = self.server_since or now
        self.long_outage = now - self.server_since >= self.limits.server_window
        return self.limits.server_long_pause if self.long_outage else self.limits.server_pause

    # ---- события ----

    def captcha_failed(self, now: datetime) -> None:
        """Капчу не скачать (сбой сервера): ни попытка, ни капча не тратятся."""
        self._next = Action(FETCH, delay=self._server_wait(now))

    def solved(self, confident: bool) -> None:
        self.captchas += 1
        self._next = Action(LOGIN) if confident else self._another_captcha(self.limits.captcha_pause)

    def logged_in(self, now: datetime, result: str) -> None:
        if self._push_phase:
            self._after_push_login(result)
        elif result == OK:
            self.via = "solver"
            self._next = Action(DONE)
        elif result == WRONG_CAPTCHA:
            self.server_since, self.long_outage = None, False  # сервер ответил по делу: новый сбой — с начала
            self.attempts += 1
            if self.attempts >= self.limits.attempts:
                self._next = self._push(R_ATTEMPTS)
            else:
                self._next = self._another_captcha(self.limits.wrong_captcha_pause)
        elif result == SERVER_ERROR:
            self._counted_from = self.captchas  # капчи, ушедшие на сбой сервера, лимит не тратят
            self._next = Action(FETCH, delay=self._server_wait(now))
        else:
            self._next = Action(REAUTH, reason=R_WRONG_PASSWORD)

    def owner_answered(self, answer: str | None) -> None:
        """Ответ владельца из пуша; None — не ответил за 30 мин или некому слать."""
        self._next = Action(LOGIN) if answer else Action(REAUTH, reason=R_NO_ANSWER)

    def push_captcha_failed(self, now: datetime) -> None:
        """Капчу для пуша не скачать: сбой сервера — ждать, как при входе. Тот же пуш (не новый): pushes не растёт."""
        self._next = Action(PUSH, delay=self._server_wait(now), reason=self._push_reason)

    def _after_push_login(self, result: str) -> None:
        if result == OK:
            self.via = "push"
            self._next = Action(DONE)
        elif result == WRONG_PASSWORD:
            self._next = Action(REAUTH, reason=R_WRONG_PASSWORD)
        elif self.pushes <= self.limits.push_retries:
            self._next = self._push(R_PUSH_FAILED)
        else:
            self._next = Action(REAUTH, reason=R_PUSH_FAILED)


class LoginIO(Protocol):
    def now(self) -> datetime: ...

    async def sleep(self, seconds: float) -> None: ...

    async def before_push(self) -> None: ...

    async def fetch_captcha(self) -> tuple[str, bytes] | None: ...

    async def solve(self, png: bytes) -> tuple[str, bool]: ...

    async def login(self, captcha_token: str, answer: str) -> str: ...

    async def ask_owner(self, png: bytes, reason: str) -> str | None: ...

    async def server_down(self, since: datetime) -> None: ...


@dataclass(frozen=True)
class Outcome:
    ok: bool
    reason: str
    attempts: int
    captchas: int
    pushes: int
    via: str


async def run_autologin(io: LoginIO, machine: AutoLogin) -> Outcome:
    """Исполнить решения автомата до входа (DONE) или до «нужен вход владельца» (REAUTH)."""
    token, answer = "", ""
    told = False  # о долгом сбое сервера сказали
    while True:
        act = machine.next()
        if machine.long_outage and not told:
            await io.server_down(machine.server_since)
        told = machine.long_outage
        if act.delay:
            await io.sleep(act.delay)
        if act.kind == FETCH:
            got = await io.fetch_captcha()
            if got is None:
                machine.captcha_failed(io.now())
                continue
            token, png = got
            try:
                answer, confident = await io.solve(png)
            except Exception:  # noqa: BLE001 — сбой распознавателя = «не уверен»: другая капча, потом пуш
                _LOGGER.exception("Газ: распознаватель капчи упал — беру другую капчу")
                answer, confident = "", False
            machine.solved(confident)
        elif act.kind == LOGIN:
            machine.logged_in(io.now(), await io.login(token, answer))
        elif act.kind == PUSH:
            await io.before_push()  # запуск HA: телефоны (notify) появляются поздно — капчу качать после
            got = await io.fetch_captcha()
            if got is None:
                machine.push_captcha_failed(io.now())
                continue
            token, png = got
            answer = await io.ask_owner(png, act.reason) or ""
            machine.owner_answered(answer or None)
        else:
            return Outcome(act.kind == DONE, act.reason, machine.attempts, machine.captchas, machine.pushes, machine.via)


@dataclass
class SessionFlags:
    """Что координатор газа знает о сессии вокруг самостоятельного входа (без HA — проверяется тестом).

    Вход сам (сессия умерла) и вход кнопкой «Войти заново» (сессия могла быть жива) различаются:
    неудача кнопки живую сессию не хоронит; удачный вход любым путём возвращает всё как было.
    """

    dead: bool = False  # сама не вошла при мёртвой сессии: токеном не пользуемся, ждём вход владельца
    gave_up: bool = False  # сама больше не пробует (до удачного входа или перезагрузки записи)
    password_rejected: bool = False  # кабинет не принял сохранённый пароль: и кнопка его не пробует
    manual: bool = False  # идущий вход начат кнопкой
    logging_in: bool = False  # вход идёт (до succeeded/failed)

    def can_auto(self) -> bool:
        return not self.gave_up

    @property
    def hold_data(self) -> bool:
        """Входит сама при мёртвой сессии: опрос держит прежние данные, мёртвым токеном в кабинет не ходит."""
        return self.logging_in and not self.manual

    def pulse_allowed(self, login_running: bool) -> bool:
        """Пульс: не мёртвым токеном и не во время самостоятельного входа (вход кнопкой пульсу не мешает)."""
        return not self.dead and (not login_running or self.manual)

    def press_refusal(self) -> str | None:
        """Почему кнопке нельзя входить (None — можно)."""
        if self.password_rejected:
            return "Кабинет газа не принял сохранённый пароль — войдите заново: «Коммуналка» → Газ → «Перенастроить»."
        return None

    def started(self, *, manual: bool) -> None:
        self.manual, self.logging_in = manual, True

    def succeeded(self) -> None:
        self.dead = self.gave_up = self.password_rejected = self.logging_in = False

    def failed(self, reason: str) -> bool:
        """Вход не удался. True — звать владельца в настройки (reauth)."""
        self.logging_in = False
        if reason == R_WRONG_PASSWORD:
            self.password_rejected = self.gave_up = True
            if self.manual:
                return True  # сессия, может, и жива, но пароль надо обновить
        if self.manual:
            return False  # кнопка: прежний токен мог остаться живым — опрос и пульс идут как шли
        self.dead = self.gave_up = True
        return True


def recent_deaths(stamps: list[str], now: datetime, window: timedelta = timedelta(hours=24)) -> list[str]:
    """Смерти сессии (ISO UTC) за последние сутки; испорченные и без часового пояса — прочь."""
    out = []
    for stamp in stamps:
        try:
            when = datetime.fromisoformat(str(stamp))
        except ValueError:
            continue
        if when.tzinfo is not None and timedelta(0) <= now - when < window:
            out.append(stamp)
    return out


def is_new_death(deaths: list[str], alive_at: datetime) -> bool:
    """Новая ли это смерть: после последней записанной был вход или продление (alive_at — время токена).

    Нет — та же мёртвая сессия, а HA просто перезапустился (27.12.2026: 18:51 и 20:43 — одна смерть, не две).
    """
    return not deaths or alive_at > max(datetime.fromisoformat(d) for d in deaths)
