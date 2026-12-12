"""Тесты глобальных горячих клавиш (разбор сочетаний и менеджер)."""

from __future__ import annotations

import ctypes
from ctypes import POINTER, wintypes

import pytest

from yuna2 import hotkeys
from yuna2.hotkeys import (MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN,
                           HotkeyManager, parse_combo)


def test_parse_simple():
    assert parse_combo("ctrl+alt+y") == (MOD_CONTROL | MOD_ALT, ord("Y"))


def test_parse_case_insensitive():
    assert parse_combo("Ctrl+Shift+A") == (MOD_CONTROL | MOD_SHIFT, ord("A"))


def test_parse_win_and_function_key():
    assert parse_combo("win+f12") == (MOD_WIN, 0x7B)


def test_parse_digit_and_named():
    assert parse_combo("ctrl+1") == (MOD_CONTROL, ord("1"))
    assert parse_combo("ctrl+space") == (MOD_CONTROL, 0x20)
    assert parse_combo("alt+пробел") == (MOD_ALT, 0x20)


def test_parse_function_key_without_modifier_ok():
    assert parse_combo("f5") == (0, 0x74)


def test_parse_rejects_bad_combos():
    for combo in ["", "ctrl", "ctrl+alt+zz", "y", "ctrl+a+b", "ctrl+unknown"]:
        with pytest.raises(ValueError):
            parse_combo(combo)


def test_available_false_without_user32(monkeypatch):
    monkeypatch.setattr(hotkeys, "_user32", lambda: None)
    assert hotkeys.HotkeyManager().available() is False


def test_start_no_bindings(monkeypatch):
    manager = HotkeyManager()
    assert manager.start([]) is manager
    assert manager._thread is None


def test_start_records_invalid_combo(monkeypatch):
    fake = _FakeUser32()
    monkeypatch.setattr(hotkeys, "_user32", lambda: fake)
    manager = HotkeyManager()
    manager.start([("нет+такой", lambda: None)])
    assert manager.failed == ["нет+такой"]
    assert fake.registered == []


def test_start_dispatches_callback(monkeypatch):
    fake = _FakeUser32()
    monkeypatch.setattr(hotkeys, "_user32", lambda: fake)
    manager = HotkeyManager()
    hits: list[int] = []
    manager.start([("ctrl+alt+y", lambda: hits.append(1))])
    assert manager._thread is not None
    manager._thread.join(timeout=2.0)
    assert hits == [1]
    assert fake.registered and fake.unregistered == [1]


def test_start_reports_busy_hotkey(monkeypatch):
    fake = _FakeUser32(ok_ids=set())  # все регистрации неудачны
    monkeypatch.setattr(hotkeys, "_user32", lambda: fake)
    manager = HotkeyManager()
    manager.start([("ctrl+alt+y", lambda: None)])
    assert manager.failed  # занятая клавиша отмечена
    assert fake.unregistered == []  # ничего не регистрировали


def test_stop_without_thread_is_safe():
    HotkeyManager().stop()


class _FakeUser32:
    """Мини-замена user32: одно сообщение WM_HOTKEY, затем WM_QUIT."""

    def __init__(self, ok_ids: set[int] | None = None) -> None:
        self.ok_ids = ok_ids if ok_ids is not None else {1}
        self.registered: list[tuple[int, int, int]] = []
        self.unregistered: list[int] = []
        self.posted: list[tuple] = []
        self._calls = 0

    def RegisterHotKey(self, hwnd, hid, mods, vk):  # noqa: N802
        self.registered.append((hid, mods, vk))
        return 1 if hid in self.ok_ids else 0

    def GetMessageW(self, ptr, hwnd, lo, hi):  # noqa: N802
        self._calls += 1
        if self._calls == 1:
            message = ctypes.cast(ptr, POINTER(wintypes.MSG)).contents
            message.message = hotkeys.WM_HOTKEY
            message.wParam = 1
            return 1
        return 0

    def UnregisterHotKey(self, hwnd, hid):  # noqa: N802
        self.unregistered.append(hid)

    def PostThreadMessageW(self, tid, msg, a, b):  # noqa: N802
        self.posted.append((tid, msg))
