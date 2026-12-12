"""Системные примитивы Windows: запуск процессов, PowerShell, клавиши, датчики.

Ничего не печатают — возвращают результат или пустую строку и пишут в лог.
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import time

log = logging.getLogger("yuna2")

CREATE_NO_WINDOW = 0x08000000

# Виртуальные клавиши медиа/громкости.
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT = 0xB0
VK_MEDIA_PREV = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY = 0xB3

_WEEKDAYS = ["понедельник", "вторник", "среда", "четверг",
             "пятница", "суббота", "воскресенье"]
_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
           "августа", "сентября", "октября", "ноября", "декабря"]


def run(cmd, timeout: int = 30, **kwargs) -> str:
    """Запустить команду, вернуть stdout+stderr."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              creationflags=CREATE_NO_WINDOW, encoding="utf-8",
                              errors="replace", **kwargs)
        return ((proc.stdout or "") + (proc.stderr or "")).strip()
    except Exception as exc:  # noqa: BLE001
        log.warning("run %s: %s", cmd, exc)
        return ""


def run_powershell(script: str, timeout: int = 30, stdin_text: str | None = None) -> str:
    """Выполнить PowerShell-скрипт, вернуть stdout в UTF-8."""
    prefixed = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
                "$OutputEncoding=[System.Text.Encoding]::UTF8;" + script)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", prefixed],
            input=stdin_text, capture_output=True, text=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
        return (proc.stdout or "").strip()
    except Exception as exc:  # noqa: BLE001
        log.warning("powershell: %s", exc)
        return ""


def send_key(vk: int, times: int = 1) -> None:
    """Нажать виртуальную клавишу (громкость, медиа) нужное число раз."""
    user32 = ctypes.windll.user32
    for _ in range(max(1, times)):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.03)


def memory_status() -> tuple[float, float] | None:
    """Занятая и общая оперативная память в гигабайтах."""
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        total = status.ullTotalPhys / 2**30
        used = (status.ullTotalPhys - status.ullAvailPhys) / 2**30
        return used, total
    return None


def battery_status() -> str | None:
    """Строка про батарею или None, если её нет."""
    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = SYSTEM_POWER_STATUS()
    if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        if status.BatteryLifePercent != 255:
            parts = [f"батарея {status.BatteryLifePercent}%"]
            if status.ACLineStatus == 1:
                parts.append("от сети")
            elif status.BatteryFlag & 8:
                parts.append("заряжается")
            return ", ".join(parts)
        if status.ACLineStatus == 1:
            return "питание от сети"
    return None


def time_text() -> str:
    from datetime import datetime
    now = datetime.now()
    return f"Сейчас {now:%H:%M}, {_WEEKDAYS[now.weekday()]}."


def date_text() -> str:
    from datetime import datetime
    now = datetime.now()
    return f"Сегодня {now.day} {_MONTHS[now.month - 1]} {now.year} года."
