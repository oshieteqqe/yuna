"""Тесты командной строки и служебных функций запуска."""

from __future__ import annotations

import sys

import pytest

from yuna2 import cli
from yuna2.config import PROGRAM_DIR


def test_guard_console_restores_streams(monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdout", None)
    cli._guard_console()
    assert sys.stderr is not None
    assert sys.stdout is not None


def test_setup_logging_creates_file():
    cli.setup_logging("INFO")
    assert (PROGRAM_DIR / "logs" / "yuna2.log").exists()


def test_stt_flag(capsys):
    assert cli.main(["--stt"]) == 0
    out = capsys.readouterr().out
    assert "движок" in out


def test_text_flag_uses_skill(capsys):
    assert cli.main(["--text", "какой сегодня день"]) == 0
    out = capsys.readouterr().out
    assert "года" in out


def test_version_flag_exits():
    with pytest.raises(SystemExit):
        cli.main(["--version"])


def test_guard_console_fixes_stdin(monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)
    cli._guard_console()
    assert sys.stdin is not None


def test_devices_flag(capsys, monkeypatch):
    from yuna2 import audio

    monkeypatch.setattr(audio.Audio, "list_devices", staticmethod(lambda: "список устройств"))
    assert cli.main(["--devices"]) == 0
    assert "список устройств" in capsys.readouterr().out


def test_no_tts_flag(capsys):
    assert cli.main(["--no-tts", "--text", "какой сегодня день"]) == 0
    assert "года" in capsys.readouterr().out


def test_shortcut_flag_creates_and_removes(monkeypatch, capsys):
    from yuna2 import shortcut

    monkeypatch.setattr(shortcut, "install", lambda: "ярлык готов")
    monkeypatch.setattr(shortcut, "remove", lambda: "ярлык удалён")
    assert cli.main(["--shortcut"]) == 0
    assert "ярлык готов" in capsys.readouterr().out
    assert cli.main(["--shortcut", "remove"]) == 0
    assert "ярлык удалён" in capsys.readouterr().out


def test_autostart_status_flag(monkeypatch, capsys):
    from yuna2 import autostart

    monkeypatch.setattr(autostart, "status", lambda: "состояние автозапуска")
    assert cli.main(["--autostart", "status"]) == 0
    assert "состояние автозапуска" in capsys.readouterr().out


def test_stop_flag_when_not_running(monkeypatch, capsys):
    from yuna2 import runtime

    monkeypatch.setattr(runtime, "running_pid", lambda: None)
    monkeypatch.setattr(runtime, "clear_stop", lambda: None)
    assert cli.main(["--stop"]) == 0
    assert "не запущена" in capsys.readouterr().out.lower()


def test_stop_flag_graceful(monkeypatch, capsys):
    from yuna2 import runtime

    calls: list = []
    monkeypatch.setattr(runtime, "running_pid", lambda: 4321)
    monkeypatch.setattr(runtime, "request_stop", lambda: calls.append("stop"))
    monkeypatch.setattr(runtime, "wait_stopped", lambda pid: True)
    monkeypatch.setattr(runtime, "clear_stop", lambda: calls.append("clear"))
    assert cli.main(["--stop"]) == 0
    assert "остановлена" in capsys.readouterr().out.lower()
    assert calls == ["stop", "clear"]


def test_stop_flag_force_kill(monkeypatch, capsys):
    from yuna2 import runtime

    calls: list = []
    monkeypatch.setattr(runtime, "running_pid", lambda: 999)
    monkeypatch.setattr(runtime, "request_stop", lambda: None)
    monkeypatch.setattr(runtime, "wait_stopped", lambda pid: False)
    monkeypatch.setattr(runtime, "force_kill", lambda pid: calls.append(pid))
    monkeypatch.setattr(runtime, "clear_stop", lambda: None)
    assert cli.main(["--stop"]) == 0
    assert calls == [999]
    assert "принудительно" in capsys.readouterr().out.lower()


def test_setup_flag_delegates(monkeypatch):
    from yuna2 import setup_check

    monkeypatch.setattr(setup_check, "run_setup", lambda download=False: 7)
    assert cli.main(["--setup"]) == 7


def test_prune_flag(monkeypatch, capsys):
    from yuna2 import memory

    class FakeMem:
        def __init__(self, path, max_items=None):
            pass

        def prune(self):
            return 3

        def count(self):
            return 5

    monkeypatch.setattr(memory, "Memory", FakeMem)
    assert cli.main(["--prune"]) == 0
    out = capsys.readouterr().out
    assert "3" in out and "5" in out
