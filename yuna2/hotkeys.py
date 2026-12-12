"""Глобальные горячие клавиши Windows (`RegisterHotKey`).

Сочетание задаётся строкой вида `ctrl+alt+y` (см. `[[hotkey]]` в
`config/tools.toml`). Регистрация — через `user32.RegisterHotKey`; сообщения
`WM_HOTKEY` принимает отдельный поток с циклом `GetMessage`, поэтому клавиши
работают в любой программе, а не только в окне Юны.

Ничего не печатает: сбои (клавиша занята, нет прав) уходят в лог, а Юна
продолжает работать без них.
"""

from __future__ import annotations

import ctypes
import logging
import re
import threading
from typing import Callable

log = logging.getLogger("yuna2")

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# Имена модификаторов (латиницей и по-русски).
_MOD_NAMES = {
    "ctrl": MOD_CONTROL, "control": MOD_CONTROL, "ctl": MOD_CONTROL,
    "alt": MOD_ALT, "shift": MOD_SHIFT,
    "win": MOD_WIN, "super": MOD_WIN, "cmd": MOD_WIN,
}

# Именованные клавиши → виртуальные коды.
_NAMED = {
    "space": 0x20, "пробел": 0x20,
    "enter": 0x0D, "return": 0x0D, "ввод": 0x0D,
    "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "minus": 0xBD, "equals": 0xBB, "comma": 0xBC, "period": 0xBE,
    "slash": 0xBF, "backslash": 0xDC, "semicolon": 0xBA, "quote": 0xDE,
}

_FKEY = re.compile(r"f([1-9]|1[0-9]|2[0-4])$")


def _vk(key: str) -> int | None:
    """Виртуальный код клавиши по её имени (буква, цифра, F1…F24, название)."""
    if len(key) == 1:
        ch = key.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
    match = _FKEY.match(key)
    if match:
        return 0x70 + int(match.group(1)) - 1
    return _NAMED.get(key)


def parse_combo(combo: str) -> tuple[int, int]:
    """Разобрать сочетание в (модификаторы, виртуальный код клавиши).

    Глобальный хоткей без модификатора перехватывал бы обычный ввод, поэтому
    разрешаем его только для функциональных клавиш (F1…F24).
    """
    parts = [p.strip().lower() for p in str(combo or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("пустое сочетание")
    mods = 0
    key: str | None = None
    for part in parts:
        if part in _MOD_NAMES:
            mods |= _MOD_NAMES[part]
        elif key is None:
            key = part
        else:
            raise ValueError(f"лишняя клавиша «{part}» в «{combo}»")
    if key is None:
        raise ValueError(f"в «{combo}» нет самой клавиши")
    code = _vk(key)
    if code is None:
        raise ValueError(f"неизвестная клавиша «{key}»")
    if mods == 0 and not (0x70 <= code <= 0x87):
        raise ValueError(f"«{combo}»: нужен модификатор ctrl/alt/shift/win")
    return mods, code


def _user32():
    """user32 или None, если платформа не Windows."""
    try:
        return ctypes.windll.user32
    except Exception:  # noqa: BLE001
        return None


class HotkeyManager:
    """Регистрирует сочетания и вызывает callback при нажатии.

    Живёт в отдельном потоке с циклом сообщений. `start` принимает список пар
    (сочетание, callback) и никогда не бросает исключений наружу.
    """

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self.failed: list[str] = []

    def available(self) -> bool:
        return _user32() is not None

    @property
    def active(self) -> bool:
        """True, если цикл горячих клавиш сейчас работает."""
        return self._thread is not None and self._thread.is_alive()

    def start(self, bindings: list[tuple[str, Callable[[], None]]]) -> "HotkeyManager":
        """Зарегистрировать сочетания. Плохие/занятые просто пропускаются."""
        user32 = _user32()
        if user32 is None or not bindings:
            return self
        self.failed = []
        self._stop.clear()
        self._ready.clear()
        prepared: list[tuple[int, int, Callable[[], None]]] = []
        for combo, callback in bindings:
            try:
                mods, code = parse_combo(combo)
            except ValueError as exc:
                log.warning("хоткей %r: %s", combo, exc)
                self.failed.append(combo)
                continue
            prepared.append((mods, code, callback))
        if not prepared:
            return self
        self._thread = threading.Thread(target=self._run, args=(prepared,),
                                        daemon=True, name="yuna-hotkeys")
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return self

    def _run(self, prepared: list[tuple[int, int, Callable[[], None]]]) -> None:
        from ctypes import wintypes

        user32 = _user32()
        callbacks: dict[int, Callable[[], None]] = {}
        for index, (mods, code, callback) in enumerate(prepared, start=1):
            if user32.RegisterHotKey(None, index, mods | MOD_NOREPEAT, code):
                callbacks[index] = callback
            else:
                log.warning("хоткей занят: vk=0x%02X", code)
                self.failed.append(hex(code))
        self._ready.set()
        if not callbacks:
            return
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.pointer(msg), None, 0, 0)
                if result in (0, -1):  # WM_QUIT или ошибка
                    break
                if msg.message == WM_HOTKEY:
                    callback = callbacks.get(int(msg.wParam))
                    if callback is not None:
                        try:
                            callback()
                        except Exception:  # noqa: BLE001
                            log.exception("хоткей")
        finally:
            for index in callbacks:
                user32.UnregisterHotKey(None, index)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread.ident,
                                                        WM_QUIT, 0, 0)
            except Exception:  # noqa: BLE001
                pass
            self._thread.join(timeout=2.0)
            self._thread = None
