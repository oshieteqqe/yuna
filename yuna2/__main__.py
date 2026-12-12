"""Точка входа: `python -m yuna2 ...`."""

from __future__ import annotations

from .cli import _guard_console, main

_guard_console()

if __name__ == "__main__":
    raise SystemExit(main())
