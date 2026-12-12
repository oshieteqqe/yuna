"""Тесты слова-активатора «Юна»."""

from __future__ import annotations

import pytest

from yuna2 import wake as wake_mod
from yuna2.config import Settings
from yuna2.wake import StopListener, stop_hit, wake_hit

WAKE = ["юна", "юнна", "юне", "юну", "юной", "юно", "юны", "юн"]


@pytest.mark.parametrize("text", ["юна", "Юна!", "эй юна", "юнна", "юной", "юну"])
def test_wake_hit_positive(text: str):
    assert wake_hit(text, WAKE)


@pytest.mark.parametrize("text", ["юность", "юнкер", "юный", "", "привет"])
def test_wake_hit_negative(text: str):
    assert not wake_hit(text, WAKE)


def test_wake_hit_uses_configured_word():
    assert wake_hit("алиса", ["алиса"])
    # Формы «Юны» принимаются всегда — ассистента так зовут по умолчанию.
    assert wake_hit("юна", ["алиса"])


def test_wake_available_true():
    from yuna2.config import Settings
    from yuna2.wake import WakeWord

    assert WakeWord(Settings()).available() is True


def test_wake_unavailable_without_vosk(monkeypatch):
    from yuna2 import wake as wake_mod
    from yuna2.config import Settings
    from yuna2.wake import WakeWord

    monkeypatch.setattr(wake_mod, "HAS_VOSK", False)
    assert WakeWord(Settings()).available() is False


def test_wake_wait_raises_without_vosk(monkeypatch):
    from yuna2.wake import WakeWord

    monkeypatch.setattr(wake_mod, "HAS_VOSK", False)
    with pytest.raises(RuntimeError):
        WakeWord(Settings()).wait()


# ------------------------------------------------------------- слова-остановки


def test_stop_hit_positive():
    assert stop_hit("хватит", ["хватит", "стоп"])
    assert stop_hit("Юна, стоп!", ["хватит", "стоп"])


def test_stop_hit_negative():
    assert not stop_hit("", ["хватит"])
    assert not stop_hit("привет", ["хватит", "стоп"])


def test_stop_listener_default_words():
    assert "хватит" in StopListener(Settings()).words


def test_stop_listener_unavailable_without_vosk(monkeypatch):
    monkeypatch.setattr(wake_mod, "HAS_VOSK", False)
    listener = StopListener(Settings())
    assert listener.available() is False
    assert listener.start() is listener
    assert listener.hit is None
    listener.cancel()  # без потока тоже не должно падать
