"""Тесты жизненного цикла процесса: единственный экземпляр и остановка."""

from __future__ import annotations

import os

import pytest

from yuna2 import runtime


@pytest.fixture()
def run_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "RUN_DIR", tmp_path)
    monkeypatch.setattr(runtime, "PID_FILE", tmp_path / "yuna2.pid")
    monkeypatch.setattr(runtime, "STOP_FILE", tmp_path / "yuna2.stop")
    return tmp_path


def test_read_pid_missing_and_bad(run_dir):
    assert runtime.read_pid() is None
    runtime.PID_FILE.write_text("не число", encoding="utf-8")
    assert runtime.read_pid() is None


def test_is_alive(monkeypatch):
    monkeypatch.setattr(runtime, "run",
                        lambda cmd, **kw: "python.exe  1234  Console  1  10 000 K")
    assert runtime.is_alive(1234) is True
    monkeypatch.setattr(runtime, "run", lambda cmd, **kw: "INFO: No tasks run")
    assert runtime.is_alive(1234) is False
    assert runtime.is_alive(0) is False


def test_claim_and_release(run_dir, monkeypatch):
    monkeypatch.setattr(runtime, "running_pid", lambda: None)
    assert runtime.claim() is True
    assert runtime.PID_FILE.read_text(encoding="utf-8") == str(os.getpid())
    runtime.release()
    assert not runtime.PID_FILE.exists()


def test_claim_refuses_when_already_running(run_dir, monkeypatch):
    monkeypatch.setattr(runtime, "running_pid", lambda: 999999)
    assert runtime.claim() is False


def test_claim_clears_stale_stop(run_dir, monkeypatch):
    monkeypatch.setattr(runtime, "running_pid", lambda: None)
    runtime.STOP_FILE.write_text("stop", encoding="utf-8")
    runtime.claim()
    assert not runtime.stop_requested()


def test_request_stop(run_dir, monkeypatch):
    monkeypatch.setattr(runtime, "running_pid", lambda: 4242)
    assert runtime.request_stop() == 4242
    assert runtime.stop_requested() is True


def test_request_stop_not_running(run_dir, monkeypatch):
    monkeypatch.setattr(runtime, "running_pid", lambda: None)
    assert runtime.request_stop() is None
    assert runtime.stop_requested() is False


def test_clear_stop_idempotent(run_dir):
    runtime.clear_stop()  # файла нет — не падает


def test_wait_stopped(run_dir, monkeypatch):
    states = iter([True, True, False])
    monkeypatch.setattr(runtime, "is_alive", lambda pid: next(states, False))
    monkeypatch.setattr(runtime.time, "sleep", lambda seconds: None)
    assert runtime.wait_stopped(4242, timeout=5) is True


def test_force_kill(run_dir, monkeypatch):
    calls = []
    monkeypatch.setattr(runtime, "run", lambda cmd, **kw: calls.append(cmd))
    runtime.force_kill(555)
    assert calls[0][:3] == ["taskkill", "/PID", "555"]
