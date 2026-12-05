"""Импорт модулей kommunalka без Home Assistant: пакеты-заглушки с __path__.

В тесте: sys.path.insert(0, str(Path(__file__).parent)); import _load; затем
from kommunalka.core import forecast (python -I не кладёт папку теста в sys.path)."""
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "kommunalka"


def _stub(name: str, path: Path) -> None:
    mod = types.ModuleType(name)
    mod.__path__ = [str(path)]
    sys.modules[name] = mod


_stub("kommunalka", ROOT)
for _sub in ("core", "gas", "power", "water"):
    _stub(f"kommunalka.{_sub}", ROOT / _sub)

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    if not ok:
        fails += 1
    print(f"{'OK ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f"  (ждали {want!r})"))


def finish() -> None:
    print(f"\nИтого: {'ВСЁ OK' if fails == 0 else f'ОШИБОК: {fails}'}")
    sys.exit(1 if fails else 0)
