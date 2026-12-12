"""Тесты ярлыка «Юна — панель» на рабочем столе (сервер/COM мокаются)."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from yuna2 import runtime, shortcut


@pytest.fixture()
def tmp_desktop(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "RUN_DIR", tmp_path / "run")
    monkeypatch.setattr(shortcut, "desktop_dir", lambda: tmp_path)
    return tmp_path


def test_desktop_dir_returns_path():
    assert isinstance(shortcut.desktop_dir(), Path)
    assert str(shortcut.desktop_dir())


def test_make_launcher_contains_panel_logic(tmp_desktop):
    path = shortcut.make_launcher()
    text = path.read_text(encoding="utf-16")
    assert "yuna2 --hub" in text
    assert "api/status" in text
    assert "MSXML2.XMLHTTP" in text
    assert "CurrentDirectory" in text


def test_install_creates_shortcut(tmp_desktop, monkeypatch):
    def fake_ps(script: str) -> bool:
        assert "CreateShortcut" in script
        shortcut.shortcut_path().write_bytes(b"lnk")
        return True

    monkeypatch.setattr(shortcut, "_run_powershell", fake_ps)
    message = shortcut.install()
    assert "Ярлык готов" in message
    assert shortcut.shortcut_path().exists()
    assert shortcut.launcher_path().exists()


def test_install_reports_failure(tmp_desktop, monkeypatch):
    monkeypatch.setattr(shortcut, "_run_powershell", lambda script: False)
    assert "Не получилось" in shortcut.install()


def test_remove_deletes_files(tmp_desktop, monkeypatch):
    monkeypatch.setattr(shortcut, "_run_powershell", lambda script: True)
    shortcut.shortcut_path().write_bytes(b"lnk")
    shortcut.launcher_path().parent.mkdir(parents=True, exist_ok=True)
    shortcut.launcher_path().write_text("x", encoding="utf-8")
    assert "удалён" in shortcut.remove().lower()
    assert not shortcut.shortcut_path().exists()
    assert not shortcut.launcher_path().exists()


def test_remove_when_absent(tmp_desktop):
    assert "не было" in shortcut.remove().lower()


def test_ps_escapes_quotes():
    assert shortcut._ps("a'b") == "a''b"


# ---------------------------------------------------------------- PowerShell

class _Proc:
    def __init__(self, code: int, err: str = "") -> None:
        self.returncode = code
        self.stderr = err


def test_run_powershell_success(monkeypatch):
    monkeypatch.setattr(shortcut, "subprocess",
                        types.SimpleNamespace(run=lambda *a, **k: _Proc(0)))
    assert shortcut._run_powershell("exit 0") is True


def test_run_powershell_nonzero(monkeypatch):
    monkeypatch.setattr(shortcut, "subprocess",
                        types.SimpleNamespace(run=lambda *a, **k: _Proc(1, "boom")))
    assert shortcut._run_powershell("exit 1") is False


def test_run_powershell_swallows_errors(monkeypatch):
    def boom(*a, **k):
        raise OSError("нет powershell")

    monkeypatch.setattr(shortcut, "subprocess",
                        types.SimpleNamespace(run=boom))
    assert shortcut._run_powershell("exit 0") is False


def test_desktop_dir_falls_back(monkeypatch):
    # Если ctypes недоступен — возвращаем запасной путь, а не падаем.
    monkeypatch.setitem(sys.modules, "ctypes", types.SimpleNamespace())
    assert shortcut.desktop_dir() == Path.home() / "Desktop"


def test_launcher_written_utf16(tmp_desktop):
    path = shortcut.make_launcher()
    raw = path.read_bytes()
    assert raw[:2] in (b"\xff\xfe", b"\xfe\xff")  # BOM UTF-16
    assert path.parent == runtime.RUN_DIR
