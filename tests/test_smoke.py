"""Тесты офлайн smoke-скрипта (без синтеза и без микрофона)."""

from __future__ import annotations

import numpy as np
import soundfile as sf

from scripts.smoke_voice import load_wav


def test_load_wav_resamples_and_mono(tmp_path):
    rate = 22050
    t = np.linspace(0.0, 1.0, rate, dtype=np.float32)
    tone = (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    stereo = np.stack([tone, tone], axis=1)
    path = tmp_path / "tone.wav"
    sf.write(str(path), stereo, rate)

    data, source_rate = load_wav(path, 16000)
    assert source_rate == rate
    assert data.ndim == 1
    assert abs(len(data) - 16000) < 200


def test_load_wav_keeps_rate_when_equal(tmp_path):
    rate = 16000
    tone = np.zeros(rate, dtype=np.float32)
    path = tmp_path / "silence.wav"
    sf.write(str(path), tone, rate)

    data, source_rate = load_wav(path, 16000)
    assert source_rate == 16000
    assert len(data) == rate
