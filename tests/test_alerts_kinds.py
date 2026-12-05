"""Новый вид оповещений включается у старых настроек один раз. python -I -X utf8 tests/test_alerts_kinds.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core import alerts as al  # noqa: E402

check("вид ai есть и включён по умолчанию", ("ai" in al.KINDS, "ai" in al.DEFAULTS["kinds"]), (True, True))
old = {"kinds": ["debt", "login"], "notify": ["mobile_app_x"]}
up = al.upgrade_kinds(old)
check("старые настройки: ai добавлен", (up["kinds"], up["kinds_version"]), (["debt", "login", "ai"], al.KINDS_VERSION))
check("прочее не тронуто", up["notify"], ["mobile_app_x"])
check("исходник не изменён", old["kinds"], ["debt", "login"])
off = {"kinds": ["debt"], "kinds_version": al.KINDS_VERSION}
check("человек выключил ai — так и остаётся", al.upgrade_kinds(off)["kinds"], ["debt"])
check("настроек нет — нечего обновлять", al.upgrade_kinds({}), {})

if __name__ == "__main__":
    finish()
