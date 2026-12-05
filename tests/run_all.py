"""Все офлайн-тесты: python -I tests/run_all.py"""
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
bad = []
for test in sorted(here.glob("test_*.py")):
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(test)], capture_output=True, text=True, encoding="utf-8")
    last = (r.stdout.strip().splitlines() or ["(пусто)"])[-1]
    print(f"{test.name}: {last}")
    if r.returncode:
        bad.append(test.name)
        print(r.stdout[-2000:], r.stderr[-2000:])
print("ВСЕ ТЕСТЫ ПРОШЛИ" if not bad else f"УПАЛИ: {', '.join(bad)}")
sys.exit(1 if bad else 0)
