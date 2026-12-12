"""Тесты встроенных навыков (без реальных побочных эффектов)."""

from __future__ import annotations

import pytest

from yuna2 import sysops
from yuna2.config import load_settings
from yuna2.domain import Danger
from yuna2.skills import SkillRegistry


@pytest.fixture()
def reg() -> SkillRegistry:
    settings = load_settings()
    settings.behavior.confirm_ttl_sec = 60
    return SkillRegistry(settings)


def test_registry_has_expected(reg: SkillRegistry):
    names = set(reg.names())
    assert {"screenshot", "lock", "mute", "brightness_set", "shutdown",
            "time", "date", "sys_info"} <= names


def test_has_and_danger(reg: SkillRegistry):
    assert reg.has("screenshot")
    assert not reg.has("не-навык")
    assert reg.danger_of("shutdown") is Danger.CONFIRM
    assert reg.danger_of("screenshot") is Danger.SAFE
    assert reg.danger_of("нет-такого") is Danger.SAFE


def test_run_unknown(reg: SkillRegistry):
    assert "Неизвестный навык" in reg.run("не-навык", {})


def test_run_wraps_exception(reg: SkillRegistry):
    def boom(args):
        raise RuntimeError("сломалось")

    reg._skills["boom"] = (boom, Danger.SAFE)
    assert "Не получилось (boom)" in reg.run("boom", {})


def test_run_time(reg: SkillRegistry):
    assert "Сейчас" in reg.run("time", {})


def test_run_date(reg: SkillRegistry):
    assert "года" in reg.run("date", {})


# ---------------------------------------------------------------- громкость

def test_volume_up_clamped(reg: SkillRegistry, monkeypatch):
    sent = []
    monkeypatch.setattr(sysops, "send_key", lambda vk, times=1: sent.append((vk, times)))
    assert "50" in reg.run("volume_up", {"value": 999})
    assert sent[0][1] == 50


def test_volume_down_min_one(reg: SkillRegistry, monkeypatch):
    sent = []
    monkeypatch.setattr(sysops, "send_key", lambda vk, times=1: sent.append((vk, times)))
    reg.run("volume_down", {"value": 0})
    assert sent[0][1] == 1


def test_mute_falls_back_to_key(reg: SkillRegistry, monkeypatch):
    pressed = []
    monkeypatch.setattr(reg, "_set_mute", lambda muted: False)
    monkeypatch.setattr(sysops, "send_key", lambda vk, times=1: pressed.append(vk))
    assert reg.run("mute", {}) == "Выключила звук."
    assert pressed == [sysops.VK_VOLUME_MUTE]


# -------------------------------------------------------------------- яркость

def test_brightness_set_clamped_high(reg: SkillRegistry, monkeypatch):
    applied = []
    monkeypatch.setattr(reg, "_brightness_set", lambda target: applied.append(target))
    assert reg.run("brightness_set", {"value": 150}) == "Яркость 100%."
    assert applied == [100]


def test_brightness_set_clamped_low(reg: SkillRegistry, monkeypatch):
    applied = []
    monkeypatch.setattr(reg, "_brightness_set", lambda target: applied.append(target))
    assert reg.run("brightness_set", {"value": -5}) == "Яркость 0%."
    assert applied == [0]


def test_brightness_up_from_90(reg: SkillRegistry, monkeypatch):
    applied = []
    monkeypatch.setattr(reg, "_brightness_get", lambda: 90)
    monkeypatch.setattr(reg, "_brightness_set", lambda target: applied.append(target))
    assert reg.run("brightness_up", {"value": 30}) == "Яркость 100%."
    assert applied == [100]


def test_brightness_down_from_5(reg: SkillRegistry, monkeypatch):
    applied = []
    monkeypatch.setattr(reg, "_brightness_get", lambda: 5)
    monkeypatch.setattr(reg, "_brightness_set", lambda target: applied.append(target))
    assert reg.run("brightness_down", {"value": 30}) == "Яркость 0%."
    assert applied == [0]


def test_brightness_get_unavailable(reg: SkillRegistry, monkeypatch):
    monkeypatch.setattr(reg, "_brightness_get", lambda: None)
    assert "Не вижу" in reg.run("brightness_get", {})


def test_brightness_set_uses_invoke_cim(reg: SkillRegistry, monkeypatch):
    """Регрессия: ставить яркость нужно через Invoke-CimMethod."""
    captured = {}
    monkeypatch.setattr(sysops, "run_powershell",
                        lambda script, **kw: captured.setdefault("s", script) or "")
    reg._brightness_set(42)
    assert "Invoke-CimMethod" in captured["s"]
    assert "[byte]42" in captured["s"]
    assert ".WmiSetBrightness(1," not in captured["s"]


def test_brightness_get_parses_number(reg: SkillRegistry, monkeypatch):
    monkeypatch.setattr(sysops, "run_powershell", lambda *a, **kw: "100\n100")
    assert SkillRegistry._brightness_get() == 100


def test_brightness_get_parses_none(reg: SkillRegistry, monkeypatch):
    monkeypatch.setattr(sysops, "run_powershell", lambda *a, **kw: "")
    assert SkillRegistry._brightness_get() is None
    monkeypatch.setattr(sysops, "run_powershell", lambda *a, **kw: "нет данных")
    assert SkillRegistry._brightness_get() is None


def test_window_minimize_dispatch(reg: SkillRegistry, monkeypatch):
    monkeypatch.setattr(reg, "_window", lambda action: f"w:{action}")
    assert reg.run("window_minimize", {}) == "w:minimize"
    assert reg.run("window_maximize", {}) == "w:maximize"
    assert reg.run("window_close", {}) == "w:close"


def test_restart_uses_delay(reg: SkillRegistry, monkeypatch):
    calls = []
    monkeypatch.setattr(sysops, "run", lambda cmd, **kw: calls.append(cmd) or "")
    reply = reg.run("restart", {})
    assert "Перезагружаю через 7 секунд" in reply
    assert calls[0] == ["shutdown", "/r", "/t", "7"]


def test_window_close_is_confirm(reg: SkillRegistry):
    assert reg.danger_of("window_close") is Danger.CONFIRM


# -------------------------------------------------------------------- питание

def test_cancel_shutdown(reg: SkillRegistry, monkeypatch):
    calls = []
    monkeypatch.setattr(sysops, "run", lambda cmd, **kw: calls.append(cmd) or "")
    assert "Отменила" in reg.run("cancel_shutdown", {})
    assert calls[0][:2] == ["shutdown", "/a"]


def test_shutdown_uses_delay(reg: SkillRegistry, monkeypatch):
    calls = []
    monkeypatch.setattr(sysops, "run", lambda cmd, **kw: calls.append(cmd) or "")
    reply = reg.run("shutdown", {})
    assert "Выключаю через 7 секунд" in reply
    assert calls[0] == ["shutdown", "/s", "/t", "7"]


def test_delay_default(reg: SkillRegistry):
    assert reg._delay({}) == 7


def test_delay_explicit(reg: SkillRegistry):
    assert reg._delay({"delay": 0}) == 0


# --------------------------------------------------------------------- прочее

def test_sys_info(reg: SkillRegistry, monkeypatch):
    monkeypatch.setattr(sysops, "memory_status", lambda: (4.0, 16.0))
    monkeypatch.setattr(sysops, "battery_status", lambda: None)
    assert "ОЗУ 4.0 из 16.0" in reg.run("sys_info", {})


def test_clipboard_empty(reg: SkillRegistry, monkeypatch):
    monkeypatch.setattr(sysops, "run_powershell", lambda *a, **kw: "")
    assert reg.run("clipboard_get", {}) == "Буфер обмена пуст."


# ------------------------------------------------------------------- скриншот

def test_screenshot_via_pil(reg: SkillRegistry, monkeypatch, tmp_path):
    from PIL import ImageGrab

    saved = {}

    class FakeImage:
        def save(self, path):
            saved["path"] = path
            with open(path, "wb") as handle:
                handle.write(b"png")

    monkeypatch.setattr(ImageGrab, "grab", lambda all_screens=False: FakeImage())
    monkeypatch.setattr(reg, "workdir", tmp_path)
    reply = reg.run("screenshot", {})
    assert "охранён" in reply
    assert saved.get("path")


def test_screenshot_fallback_failure(reg: SkillRegistry, monkeypatch, tmp_path):
    from PIL import ImageGrab

    def boom(**kwargs):
        raise OSError("нет захвата")

    monkeypatch.setattr(ImageGrab, "grab", boom)
    monkeypatch.setattr(sysops, "run_powershell", lambda *a, **kw: "")
    monkeypatch.setattr(reg, "workdir", tmp_path)
    assert "Не получилось" in reg.run("screenshot", {})
