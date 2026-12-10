"""Веса распознавателя капчи (только в приватной версии): загружаются кодом интеграции и отвечают 6 знаками.

python -I tests/test_captcha_weights.py. В открытой версии весов нет — тест ничего не проверяет.
"""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas import captcha_solver as cs  # noqa: E402

if not cs.WEIGHTS.exists():
    print("весов нет (открытая версия) — проверять нечего")
    finish()
    sys.exit(0)

from PIL import Image  # noqa: E402

solver = cs.CaptchaSolver()
check("порог уверенности 0,95 (выбран по проверочным до приёмки)", round(solver.threshold, 2), 0.95)
check("версия весов — real1 (приёмка 197/198)", solver.version, "real1")
check("веса не больше 2 МБ", cs.WEIGHTS.stat().st_size <= 2 * 1024 * 1024, True)

img = Image.new("RGB", (280, 100), "white")
buf = io.BytesIO(); img.save(buf, "PNG")
sol = solver.solve(buf.getvalue())
check("алфавит: A–Z и 0–9", sorted(solver.alphabet), sorted("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"))
check("пустая картинка: 6 знаков из алфавита", (len(sol.text), all(c in solver.alphabet for c in sol.text)), (6, True))
check("пустая картинка: не уверен (не отправлять)", sol.confident, False)
finish()
