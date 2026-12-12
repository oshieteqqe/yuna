"""Тесты подготовки текста к озвучке и защиты stderr."""

from __future__ import annotations

import re
import sys

from yuna2.config import load_settings
from yuna2.tts import (_StderrGuard, Speaker, clean_text, normalize_speech,
                       prepare, prosody, split_ready, split_to_chunks)
from yuna2.tts import Tts


def test_clean_text_strips_markdown():
    assert clean_text("**жирный** `код`") == "жирный код"


def test_clean_text_removes_code_blocks():
    assert "код пропущен" in clean_text("до ```x=1``` после")


def test_normalize_speech_numbers():
    assert "два" in normalize_speech("у меня 2 яблока")


def test_normalize_speech_clock():
    result = normalize_speech("встретимся в 15:30")
    assert "часов" in result and "минут" in result and "15" not in result


def test_normalize_speech_datetime():
    assert "декабря" in normalize_speech("2026-12-12 09:05")


def test_normalize_speech_translit():
    assert not re.search(r"[A-Za-z]", normalize_speech("открой Python"))


def test_prosody_adds_dot():
    assert prosody("привет") == "привет."
    assert prosody("привет!") == "привет!"


def test_split_to_chunks():
    chunks = split_to_chunks("Раз. Два. Три.", limit=10)
    assert len(chunks) == 2


def test_prepare_combines():
    assert prepare("Привет 5") == "Привет пять."


def test_stderr_guard_restores(monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdout", None)
    with _StderrGuard():
        assert sys.stderr is not None
        assert sys.stdout is not None
    assert sys.stderr is None


def test_speak_noop_when_disabled():
    tts = Tts(load_settings())
    tts.voice_on = False
    tts.speak("привет")  # не должно ничего загружать и падать


def test_speak_empty_is_noop():
    Tts(load_settings()).speak("   ")


def test_split_single_sentence():
    assert split_to_chunks("привет мир") == ["привет мир"]


def test_normalize_speech_decimal():
    assert "три" in normalize_speech("значение 3,5")


def test_normalize_speech_number_not_glued_to_word():
    # Раньше число «съедало» пробел: «всего 3 файла» → «всего трифайла».
    out = normalize_speech("всего 3 файла")
    assert "три файла" in out
    assert "трифайла" not in out


def test_normalize_speech_grouped_number():
    out = normalize_speech("это 1 000 000 рублей")
    assert "миллион" in out
    assert "1 000 000" not in out


def test_normalize_speech_decimal_not_glued():
    out = normalize_speech("купи 2,5 кг")
    assert "десятых кг" in out


class _FakeTensor:
    def __init__(self, array):
        self._array = array

    def cpu(self):
        return self

    def numpy(self):
        return self._array


class _FakeSileroModel:
    def apply_tts(self, text, speaker, sample_rate, put_accent, put_yo):
        import numpy as np

        return _FakeTensor(np.zeros(1000, dtype=np.float32))


def test_synth_writes_wav(tmp_path):
    tts = Tts(load_settings())
    out = tmp_path / "synth.wav"
    tts._synth(_FakeSileroModel(), "привет", out)
    assert out.exists() and out.stat().st_size > 0


# --------------------------------------------------- нарезка и потоковая речь


def test_split_ready_without_boundary():
    ready, tail = split_ready("Привет мир")
    assert ready == [] and tail == "Привет мир"


def test_split_ready_extracts_sentences():
    ready, tail = split_ready("Раз. Два. Три")
    assert ready == ["Раз.", "Два."] and tail == "Три"


def test_split_ready_with_trailing_space():
    ready, tail = split_ready("Раз. ")
    assert ready == ["Раз."] and tail == ""


def test_split_ready_question_and_exclamation():
    ready, tail = split_ready("Да? Нет! Хм")
    assert ready == ["Да?", "Нет!"] and tail == "Хм"


class _CollectingTts:
    def __init__(self, fail: bool = False) -> None:
        self.spoken: list[str] = []
        self.fail = fail

    def speak(self, text: str) -> None:
        if self.fail:
            raise RuntimeError("нет звука")
        self.spoken.append(text)


def test_speaker_says_in_order():
    tts = _CollectingTts()
    speaker = Speaker(tts).start()
    speaker.say("раз")
    speaker.say("два")
    speaker.say("   ")  # пустое — игнор
    speaker.close()
    assert tts.spoken == ["раз", "два"]


def test_speaker_captures_error():
    tts = _CollectingTts(fail=True)
    speaker = Speaker(tts).start()
    speaker.say("раз")
    speaker.close()
    assert isinstance(speaker.error, RuntimeError)


def test_speaker_no_items_is_noop():
    tts = _CollectingTts()
    Speaker(tts).start().close()
    assert tts.spoken == []


class _StoppableTts:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.stops = 0

    def speak(self, text: str) -> None:
        self.spoken.append(text)

    def stop(self) -> None:
        self.stops += 1


def test_speaker_stop_clears_queue_and_stops_tts():
    tts = _StoppableTts()
    speaker = Speaker(tts).start()
    speaker.say("раз")
    speaker.stop()
    speaker.say("два")  # после stop() игнорируется
    speaker.close()
    assert tts.stops == 1
    assert "два" not in tts.spoken


def test_speaker_busy_false_after_close():
    speaker = Speaker(_CollectingTts()).start()
    speaker.close()
    assert speaker.busy is False


def test_tts_stop_without_playback_is_noop():
    Tts(load_settings()).stop()  # не должно падать, когда ничего не играет


def test_speak_routes_to_system_engine(monkeypatch):
    from yuna2 import sysops

    seen = []
    monkeypatch.setattr(sysops, "run_powershell",
                        lambda script, **kw: seen.append(script) or "")
    settings = load_settings()
    settings.tts.engine = "system"
    Tts(settings).speak("привет")
    assert seen and "Speak" in seen[0]
