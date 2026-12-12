"""Точка входа для сборки в .exe (PyInstaller, см. yuna2.spec).

Из исходников запускай через `python -m yuna2`.
"""

from __future__ import annotations

from yuna2.cli import _guard_console, main

_guard_console()

if __name__ == "__main__":
    raise SystemExit(main())
