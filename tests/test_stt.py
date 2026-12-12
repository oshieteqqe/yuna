"""Тесты выбора движка распознавания (без загрузки тяжёлых моделей)."""

from __future__ import annotations

import pytest

from yuna2.config import Settings
from yuna2.stt import SherpaStt, Stt, VoskStt


def test_pick_prefers_sherpa(monkeypatch):
    monkeypatch.setattr(SherpaStt, "available", lambda self: True)
    monkeypatch.setattr(VoskStt, "available", lambda self: True)
    assert isinstance(Stt(Settings()).engine, SherpaStt)


def test_pick_falls_back_to_vosk(monkeypatch):
    monkeypatch.setattr(SherpaStt, "available", lambda self: False)
    monkeypatch.setattr(VoskStt, "available", lambda self: True)
    assert isinstance(Stt(Settings()).engine, VoskStt)


def test_pick_vosk_only_setting(monkeypatch):
    settings = Settings()
    settings.stt.engine = "vosk"
    monkeypatch.setattr(SherpaStt, "available", lambda self: True)
    monkeypatch.setattr(VoskStt, "available", lambda self: True)
    assert isinstance(Stt(settings).engine, VoskStt)


def test_pick_sherpa_only_setting(monkeypatch):
    settings = Settings()
    settings.stt.engine = "sherpa"
    monkeypatch.setattr(SherpaStt, "available", lambda self: True)
    monkeypatch.setattr(VoskStt, "available", lambda self: True)
    assert isinstance(Stt(settings).engine, SherpaStt)


def test_pick_none_raises_on_transcribe(monkeypatch):
    monkeypatch.setattr(SherpaStt, "available", lambda self: False)
    monkeypatch.setattr(VoskStt, "available", lambda self: False)
    stt = Stt(Settings())
    assert stt.engine is None
    with pytest.raises(RuntimeError):
        stt.transcribe(None)


def test_describe_mentions_engine(monkeypatch):
    monkeypatch.setattr(SherpaStt, "available", lambda self: True)
    assert "движок" in Stt(Settings()).describe()


def test_engine_is_cached(monkeypatch):
    monkeypatch.setattr(SherpaStt, "available", lambda self: True)
    stt = Stt(Settings())
    assert stt.engine is stt.engine
