"""Пуш с капчей: содержимое и разбор ответа владельца. python -I tests/test_gas_captcha_push.py"""
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas import captcha_push as cp  # noqa: E402

p = cp.payload("/local/kommunalka/captcha_x.png", "n0nce")
check("картинка — по ссылке /local", p["data"]["image"], "/local/kommunalka/captcha_x.png")
check("один пуш на капчу (tag)", p["data"]["tag"], cp.TAG)
act = p["data"]["actions"][0]
check("действие с полем ввода", (act["action"], act["behavior"]), ("KOMMUNALKA_GAS_CAPTCHA|n0nce", "textInput"))
check("срочный пуш", p["data"]["push"]["interruption-level"], "time-sensitive")
check("ответ из своего пуша", cp.nonce_of("KOMMUNALKA_GAS_CAPTCHA|n0nce"), "n0nce")
check("чужое действие — не наше", cp.nonce_of("KOMMUNALKA_ACK|x"), None)
check("пробелы и строчные", cp.normalize_answer(" ab 12cd "), "AB12CD")
check("русская раскладка: двойники → латиница", cp.normalize_answer("АВ12СЕ"), "AB12CE")
check("русские строчные двойники тоже", cp.normalize_answer("ахо"), "AXO")
check("пусто", cp.normalize_answer(None), "")
png = b"\x89PNG\r\n\x1a\nxx"
check("капча кабинета с префиксом data:", cp.decode_image("data:image/png;base64," + base64.b64encode(png).decode()), png)
try:
    cp.decode_image(base64.b64encode(b"GIF89a").decode())
    check("не PNG — ошибка", "нет ошибки", "ValueError")
except ValueError:
    check("не PNG — ошибка", "ValueError", "ValueError")
finish()
