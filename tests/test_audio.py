"""Тесты аудио-утилит (без реального микрофона)."""

from __future__ import annotations

import numpy as np

from yuna2.audio import Audio, _compose, rms, temp_dir, tone
from yuna2.config import Settings


def test_rms_zero():
    assert rms(np.zeros(100, dtype=np.float32)) == 0.0


def test_rms_ones():
    assert abs(rms(np.ones(100, dtype=np.float32)) - 1.0) < 1e-6


def test_rms_empty():
    assert rms(np.zeros(0, dtype=np.float32)) == 0.0


def test_trim_removes_silence():
    silence = np.zeros(16000, dtype=np.float32)
    speech = np.full(16000, 0.5, dtype=np.float32)
    signal = np.concatenate([silence, speech, silence])
    trimmed = Audio._trim(signal, 0.012)
    assert 0 < trimmed.size < signal.size


def test_trim_all_silence_returns_same():
    signal = np.zeros(4000, dtype=np.float32)
    assert Audio._trim(signal, 0.012).size == signal.size


def test_temp_dir_creates():
    path = temp_dir("yuna2_test_tmp")
    assert path.is_dir()


def test_device_default_is_none():
    audio = Audio(Settings())
    assert audio._device() is None


def test_device_explicit_value():
    settings = Settings()
    settings.audio.mic_device = "Микрофон (USB)"
    assert Audio(settings)._device() == "Микрофон (USB)"


# ------------------------------------------------------------------- сигналы


def test_tone_length_and_bounds():
    wave = tone(440, 0.1, 44100)
    assert wave.size == 4410
    assert float(abs(wave).max()) <= 0.23


def test_tone_fades_to_zero_at_edges():
    wave = tone(440, 0.1, 44100)
    assert abs(float(wave[0])) < 1e-4
    assert abs(float(wave[-1])) < 1e-4


def test_compose_known_and_unknown():
    assert _compose("wake") is not None
    assert _compose("off") is not None
    assert _compose("нет-такого") is None


def test_chime_plays_when_enabled(monkeypatch):
    captured = {}
    monkeypatch.setattr(Audio, "play",
                        staticmethod(lambda path: captured.setdefault("p", path)))
    settings = Settings()
    settings.audio.chime = True
    Audio(settings).chime("wake")
    assert captured["p"].endswith(".wav")


def test_chime_disabled_is_silent(monkeypatch):
    called = []
    monkeypatch.setattr(Audio, "play", staticmethod(lambda path: called.append(path)))
    settings = Settings()
    settings.audio.chime = False
    Audio(settings).chime("wake")
    assert called == []
