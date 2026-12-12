"""Жизненный цикл процесса: один экземпляр и остановка извне.

Юна в фоне невидима (pythonw), поэтому нужен способ её корректно остановить
второй командой `python -m yuna2 --stop`. Здесь — простые файлы-маркеры в
`data/run/`:

* `yuna2.pid`  — PID работающего процесса;
* `yuna2.stop` — просьба остановиться (голосовой цикл её видит и выходит).

Ничего не печатает — возвращает значения и пишет в лог.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from .config import PROGRAM_DIR
from .sysops import run

log = logging.getLogger("yuna2")

RUN_DIR = PROGRAM_DIR / "data" / "run"
PID_FILE = RUN_DIR / "yuna2.pid"
STOP_FILE = RUN_DIR / "yuna2.stop"


def _ensure_dir() -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)


def read_pid() -> int | None:
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:  # noqa: BLE001
        return None


def is_alive(pid: int) -> bool:
    """Жив ли процесс с таким PID (через tasklist)."""
    if not pid or pid <= 0:
        return False
    out = run(["tasklist", "/FI", f"PID eq {pid}", "/NH"])
    return str(pid) in out


def running_pid() -> int | None:
    """PID работающей Юны или None, если её нет (или файл устарел)."""
    pid = read_pid()
    return pid if pid and is_alive(pid) else None


def clear_stop() -> None:
    try:
        STOP_FILE.unlink()
    except FileNotFoundError:
        pass


def claim() -> bool:
    """Занять слот единственного экземпляра.

    Возвращает False, если Юна уже запущена (и это не наш процесс).
    """
    _ensure_dir()
    current = running_pid()
    if current is not None and current != os.getpid():
        return False
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    clear_stop()
    return True


def release() -> None:
    if read_pid() == os.getpid():
        try:
            PID_FILE.unlink()
        except FileNotFoundError:
            pass


def request_stop() -> int | None:
    """Попросить работающую Юну остановиться. Вернуть её PID или None."""
    pid = running_pid()
    if pid is None:
        return None
    _ensure_dir()
    STOP_FILE.write_text("stop", encoding="utf-8")
    return pid


def stop_requested() -> bool:
    return STOP_FILE.exists()


def wait_stopped(pid: int, timeout: float = 6.0) -> bool:
    """Дождаться, пока процесс завершится сам."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not is_alive(pid):
            return True
        time.sleep(0.3)
    return not is_alive(pid)


def force_kill(pid: int) -> None:
    run(["taskkill", "/PID", str(pid), "/F"])
