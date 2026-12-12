"""Тесты автозапуска через Планировщик задач (всё мокается)."""

from __future__ import annotations

from pathlib import Path

import pytest

from yuna2 import autostart, runtime


@pytest.fixture()
def ast(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "RUN_DIR", tmp_path)
    monkeypatch.setattr(autostart, "stray_startup_entries", lambda: [])
    return autostart


def test_make_launcher(ast):
    path = ast.make_launcher()
    text = path.read_text(encoding="utf-16")
    assert "--bg" in text
    assert "CurrentDirectory" in text
    assert "pythonw" in text.lower() or "-m yuna2" in text


def test_pythonw_returns_string(ast):
    assert isinstance(ast.pythonw(), str) and ast.pythonw()


def test_is_enabled_true(ast, monkeypatch):
    monkeypatch.setattr(ast, "run", lambda cmd, **kw: "TaskName: Yuna2")
    assert ast.is_enabled() is True


def test_is_enabled_false(ast, monkeypatch):
    monkeypatch.setattr(ast, "run", lambda cmd, **kw: "ERROR: cannot find the file")
    assert ast.is_enabled() is False


def test_enable_success(ast, monkeypatch):
    state = {"enabled": False}

    def fake_run(cmd, **kw):
        if "/Create" in cmd:
            state["enabled"] = True
        return ""

    monkeypatch.setattr(ast, "run", fake_run)
    monkeypatch.setattr(ast, "is_enabled", lambda: state["enabled"])
    message = ast.enable()
    assert "включён" in message.lower()
    assert ast.launcher_path().exists()


def test_enable_failure_tries_elevation(ast, monkeypatch):
    elevated = []
    monkeypatch.setattr(ast, "run", lambda cmd, **kw: "")
    monkeypatch.setattr(ast, "is_enabled", lambda: False)
    monkeypatch.setattr(ast, "_elevated", lambda args: elevated.append(args))
    assert "Не получилось" in ast.enable()
    assert elevated  # пробуем поднять права


def test_disable(ast, monkeypatch):
    monkeypatch.setattr(ast, "run", lambda cmd, **kw: "")
    monkeypatch.setattr(ast, "is_enabled", lambda: False)
    assert "выключен" in ast.disable().lower()


def test_disable_failure_tries_elevation(ast, monkeypatch):
    elevated = []
    monkeypatch.setattr(ast, "run", lambda cmd, **kw: "")
    monkeypatch.setattr(ast, "is_enabled", lambda: True)
    monkeypatch.setattr(ast, "_elevated", lambda args: elevated.append(args))
    assert "Не получилось" in ast.disable()
    assert elevated


def test_status_on(ast, monkeypatch):
    monkeypatch.setattr(ast, "is_enabled", lambda: True)
    monkeypatch.setattr(ast.runtime, "running_pid", lambda: 111)
    assert "включён" in ast.status().lower()


def test_status_off(ast, monkeypatch):
    monkeypatch.setattr(ast, "is_enabled", lambda: False)
    assert "выключен" in ast.status().lower()


def test_stray_startup_detection(tmp_path, monkeypatch):
    startup = tmp_path / "Startup"
    startup.mkdir()
    culprit = startup / "yuna_voice.bat"
    culprit.write_text("python yuna_voice.py --bg", encoding="utf-8")
    (startup / "desktop.ini").write_text("служебный", encoding="utf-8")
    (startup / "Other.lnk").write_bytes(b"no match here")
    monkeypatch.setattr(autostart, "_startup_dirs", lambda: [startup])
    assert autostart.stray_startup_entries() == [str(culprit)]


def test_stray_detected_in_utf16(tmp_path, monkeypatch):
    startup = tmp_path / "Startup"
    startup.mkdir()
    (startup / "launcher.vbs").write_text("Run yuna --bg", encoding="utf-16")
    monkeypatch.setattr(autostart, "_startup_dirs", lambda: [startup])
    assert autostart.stray_startup_entries() == [str(startup / "launcher.vbs")]


def test_status_warns_about_stray(ast, monkeypatch):
    monkeypatch.setattr(ast, "is_enabled", lambda: False)
    monkeypatch.setattr(ast, "stray_startup_entries",
                        lambda: ["C:/x/yuna_voice.bat"])
    message = ast.status()
    assert "выключен" in message.lower()
    assert "yuna_voice.bat" in message


def test_disable_reports_stray(ast, monkeypatch):
    monkeypatch.setattr(ast, "run", lambda cmd, **kw: "")
    monkeypatch.setattr(ast, "is_enabled", lambda: False)
    monkeypatch.setattr(ast, "stray_startup_entries",
                        lambda: ["C:/x/yuna_voice.bat"])
    assert "yuna_voice.bat" in ast.disable()


def test_startup_dirs_from_env(monkeypatch):
    monkeypatch.setenv("APPDATA", r"C:\Users\x\AppData\Roaming")
    monkeypatch.setenv("PROGRAMDATA", r"C:\ProgramData")
    dirs = autostart._startup_dirs()
    assert len(dirs) == 2
    assert all(d.name == "Startup" for d in dirs)
    assert "AppData" in str(dirs[0])
    assert "ProgramData" in str(dirs[1])


def test_startup_dirs_without_env(monkeypatch):
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.delenv("PROGRAMDATA", raising=False)
    assert autostart._startup_dirs() == []


def test_wscript_and_launcher_paths(ast):
    assert isinstance(autostart._wscript(), str)
    assert ast.launcher_path().name == "yuna_hidden.vbs"


def test_stray_skips_unreadable_file(tmp_path, monkeypatch):
    startup = tmp_path / "Startup"
    startup.mkdir()
    locked = startup / "yuna_locked.bat"
    locked.write_text("yuna", encoding="utf-8")
    real_read = Path.read_bytes

    def fake_read(self):
        if self == locked:
            raise OSError("заблокирован")
        return real_read(self)

    monkeypatch.setattr(type(locked), "read_bytes", fake_read)
    monkeypatch.setattr(autostart, "_startup_dirs", lambda: [startup])
    # Содержимое прочитать нельзя, но имя выдаёт Юну — запись всё равно найдена.
    assert autostart.stray_startup_entries() == [str(locked)]
