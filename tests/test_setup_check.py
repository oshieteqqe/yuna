"""Тесты диагностики и подготовки окружения (--setup)."""

from __future__ import annotations

import sys
import tarfile
import zipfile

import pytest

from yuna2 import setup_check as sc
from yuna2.config import Settings


def _good_settings(tmp_path) -> Settings:
    settings = Settings()
    giga = tmp_path / "giga"
    giga.mkdir()
    (giga / "model.int8.onnx").write_bytes(b"x")
    vosk = tmp_path / "vosk"
    vosk.mkdir()
    vad = tmp_path / "silero_vad.onnx"
    vad.write_bytes(b"x")
    settings.stt.sherpa_model = str(giga)
    settings.stt.vosk_model = str(vosk)
    settings.stt.vad_model = str(vad)
    return settings


def test_has_module():
    assert sc._has_module("numpy") is True
    assert sc._has_module("точно_нет_такого_модуля_xyz") is False


def test_ok_and_present():
    assert sc._ok(True).startswith("OK")
    assert sc._ok(False).startswith("--")
    assert sc._present(["qwen2.5"], "qwen2.5:3b") is True
    assert sc._present([], "qwen2.5:3b") is False


def test_collect_all_good(tmp_path, monkeypatch):
    settings = _good_settings(tmp_path)
    monkeypatch.setattr(sc, "_has_module", lambda name: True)
    monkeypatch.setattr(sc.LLM, "available", lambda self: True)
    monkeypatch.setattr(sc, "_ollama_names",
                        lambda llm: ["qwen2.5", "qwen3.5", "nomic-embed-text"])
    report, problems = sc._collect(settings)
    assert problems == []
    assert any("Ollama" in line for line in report)


def test_collect_reports_missing(tmp_path, monkeypatch):
    settings = _good_settings(tmp_path)
    settings.stt.sherpa_model = str(tmp_path / "нет")
    monkeypatch.setattr(sc, "_has_module", lambda name: name != "vosk")
    monkeypatch.setattr(sc.LLM, "available", lambda self: True)
    monkeypatch.setattr(sc, "_ollama_names", lambda llm: [])
    _, problems = sc._collect(settings)
    kinds = {p.kind for p in problems}
    assert {"gigaam", "pip", "ollama"} <= kinds


def test_collect_no_ollama(tmp_path, monkeypatch):
    settings = _good_settings(tmp_path)
    monkeypatch.setattr(sc, "_has_module", lambda name: True)
    monkeypatch.setattr(sc.LLM, "available", lambda self: False)
    _, problems = sc._collect(settings)
    assert any(p.kind == "ollama_server" for p in problems)


def test_ollama_names_pydantic_object():
    class Model:
        def __init__(self, name):
            self.name = name
            self.model = name

    class Resp:
        def __init__(self):
            self.models = [Model("qwen2.5:3b"), Model("nomic-embed-text:latest")]

    class FakeLLM:
        def client(self):
            class C:
                def list(self):
                    return Resp()
            return C()

    assert sc._ollama_names(FakeLLM()) == ["qwen2.5", "nomic-embed-text"]


def test_ollama_names_dict():
    class FakeLLM:
        def client(self):
            class C:
                def list(self):
                    return {"models": [{"name": "a:1"}, {"model": "b:2"}]}
            return C()

    assert sc._ollama_names(FakeLLM()) == ["a", "b"]


def test_ollama_names_on_error():
    class FakeLLM:
        def client(self):
            raise RuntimeError("нет сервера")

    assert sc._ollama_names(FakeLLM()) == []


def test_run_setup_all_good(monkeypatch, capsys):
    monkeypatch.setattr(sc, "load_settings", lambda: Settings())
    monkeypatch.setattr(sc, "_collect", lambda settings: (["отчёт"], []))
    assert sc.run_setup(download=False) == 0
    assert "Всё на месте" in capsys.readouterr().out


def test_run_setup_problems_without_download(monkeypatch, capsys):
    monkeypatch.setattr(sc, "load_settings", lambda: Settings())
    monkeypatch.setattr(
        sc, "_collect",
        lambda settings: (["отчёт"], [sc.Problem("pip", "x", "пакет X")]))
    assert sc.run_setup(download=False) == 1
    assert "--download" in capsys.readouterr().out


def test_run_setup_download_fixes(monkeypatch, capsys):
    calls = {"n": 0}

    def fake_collect(settings):
        calls["n"] += 1
        if calls["n"] == 1:
            return ([], [sc.Problem("pip", "x", "пакет X")])
        return (["отчёт"], [])

    monkeypatch.setattr(sc, "load_settings", lambda: Settings())
    monkeypatch.setattr(sc, "_collect", fake_collect)
    monkeypatch.setattr(sc, "_fix", lambda settings, problem: True)
    assert sc.run_setup(download=True) == 0
    assert "исправлено 1 из 1" in capsys.readouterr().out


def test_run_setup_download_remaining(monkeypatch, capsys):
    monkeypatch.setattr(sc, "load_settings", lambda: Settings())
    monkeypatch.setattr(
        sc, "_collect",
        lambda settings: ([], [sc.Problem("ollama_server", "", "Сервер")]))
    monkeypatch.setattr(sc, "_fix", lambda settings, problem: True)
    assert sc.run_setup(download=True) == 1


def test_fix_pip(monkeypatch):
    calls = []
    monkeypatch.setattr(sc.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(sc, "_has_module", lambda name: True)
    assert sc._fix(Settings(), sc.Problem("pip", "numpy", "numpy")) is True
    assert calls and calls[0][:3] == [sys.executable, "-m", "pip"]


def test_fix_unknown_kind():
    assert sc._fix(Settings(), sc.Problem("что-то", "x", "x")) is False


def test_extract_zip(tmp_path):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("folder/file.txt", "hi")
    dest = tmp_path / "out"
    sc._extract(archive, dest, "zip")
    assert (dest / "folder" / "file.txt").read_text() == "hi"


def test_extract_tar(tmp_path):
    source = tmp_path / "src.txt"
    source.write_text("hi")
    archive = tmp_path / "a.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tf:
        tf.add(source, arcname="folder/src.txt")
    dest = tmp_path / "out"
    sc._extract(archive, dest, "tar")
    assert (dest / "folder" / "src.txt").exists()


def test_extract_zip_rejects_traversal(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../evil.txt", "x")
    with pytest.raises(ValueError):
        sc._extract(archive, tmp_path / "out", "zip")


def test_extract_tar_rejects_traversal(tmp_path):
    source = tmp_path / "src.txt"
    source.write_text("hi")
    archive = tmp_path / "bad.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tf:
        tf.add(source, arcname="../evil.txt")
    with pytest.raises(ValueError):
        sc._extract(archive, tmp_path / "out", "tar")
