"""Тесты системных примитивов Windows."""

from __future__ import annotations

from yuna2 import sysops


def test_run_echo():
    assert "hi" in sysops.run(["cmd", "/c", "echo", "hi"])


def test_run_bad_command_returns_empty():
    assert sysops.run(["definitely-not-a-real-cmd-xyz"]) == ""


def test_run_powershell_arithmetic():
    assert sysops.run_powershell("(2+3)") == "5"


def test_memory_status():
    status = sysops.memory_status()
    assert status is not None
    used, total = status
    assert total > 0 and 0 <= used <= total


def test_battery_status_type():
    value = sysops.battery_status()
    assert value is None or isinstance(value, str)


def test_time_text():
    assert "Сейчас" in sysops.time_text()


def test_date_text():
    assert "года" in sysops.date_text()


def test_vk_constants():
    assert sysops.VK_VOLUME_UP == 0xAF
    assert sysops.VK_VOLUME_MUTE == 0xAD
    assert sysops.CREATE_NO_WINDOW == 0x08000000
