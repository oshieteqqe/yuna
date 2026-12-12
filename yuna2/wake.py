"""Слово-активатор «Юна» через Vosk.

Vosk дёшев по CPU, поэтому может постоянно висеть в фоне и слушать только одно
слово. Как только услышали «юна» (в любом падеже) — будим ассистента.
"""

from __future__ import annotations

import json
import logging
import re
import threading

from .config import Settings, device_arg
from .stt import HAS_VOSK, load_vosk_model

log = logging.getLogger("yuna2")

_TOKEN = re.compile(r"[а-яёa-z]+")

# Все формы, которые Vosk/GigaAM могут выдать вместо «юна».
_EXTRA_FORMS = {"юна", "юнна", "юн", "юне", "юну", "юной", "юно", "юны", "юную"}

# Подсказка распознавателю: он должен слышать только эти слова.
_GRAMMAR = ["юна", "юнна", "юной", "юну", "юн", "юна?", "[unk]"]

# Слова, которыми человек перебивает Юну во время её речи (barge-in).
DEFAULT_STOP_WORDS = ["стоп", "хватит", "тише", "замолчи", "остановись", "помолчи"]


def _token_hit(text: str, accepted: set[str]) -> bool:
    return any(token in accepted for token in _TOKEN.findall((text or "").lower()))


def wake_hit(text: str, wake_words: list[str]) -> bool:
    """Совпадение по целому слову: «юность» и «юнкер» не будят."""
    return _token_hit(text, {w.lower() for w in wake_words} | _EXTRA_FORMS)


def stop_hit(text: str, stop_words: list[str]) -> bool:
    """Совпадение по целому слову со словами-остановками (без форм «юны»)."""
    return _token_hit(text, {w.lower() for w in stop_words})


class WakeWord:
    """Блокирующее ожидание слова-активатора."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def available(self) -> bool:
        return HAS_VOSK and self.settings.vosk_path.is_dir()

    def wait(self, stop=None, trigger=None) -> None:
        """Вернуться, когда в микрофоне прозвучало «Юна».

        `stop` — необязательная функция-предикат; если она вернёт True, ожидание
        прерывается (используется для корректной остановки `--stop`). `trigger`
        — ещё один предикат: True тоже прерывает ожидание (глобальная горячая
        клавиша будит Юну, как слово «Юна»).
        """
        if not self.available():
            raise RuntimeError("Слово-активатор требует Vosk и его модель "
                               "(models/vosk-model-small-ru-0.22).")
        import sounddevice as sd
        import vosk

        model = load_vosk_model(self.settings.vosk_path)
        grammar = list(dict.fromkeys([*self.settings.assistant.wake_words,
                                      *_GRAMMAR]))
        recognizer = vosk.KaldiRecognizer(
            model, int(self.settings.stt.sample_rate),
            json.dumps(grammar, ensure_ascii=False))

        kwargs = dict(samplerate=int(self.settings.stt.sample_rate), blocksize=4000,
                      dtype="int16", channels=1)
        device = self._device()
        if device is not None:
            kwargs["device"] = device
        with sd.RawInputStream(**kwargs) as stream:
            while True:
                if stop is not None and stop():
                    return
                if trigger is not None and trigger():
                    return
                data, _ = stream.read(4000)
                if not data:
                    continue
                try:
                    if recognizer.AcceptWaveform(bytes(data)):
                        text = (json.loads(recognizer.Result()).get("text") or "").lower()
                    else:
                        text = (json.loads(recognizer.PartialResult())
                                .get("partial") or "").lower()
                except Exception:  # noqa: BLE001
                    log.exception("wake: ошибка распознавания")
                    continue
                if wake_hit(text, self.settings.assistant.wake_words):
                    log.info("слово-активатор: %r", text)
                    return

    def _device(self):
        return device_arg(self.settings.audio.mic_device)


class StopListener:
    """Фоновый слушатель слов-остановок во время речи Юны (barge-in).

    Устроен как слово-активатор, но с грамматикой из стоп-слов («хватит»,
    «стоп», «тише»). Работает в отдельном потоке; завершается через `cancel()`
    или как только услышал стоп-слово (`hit`). Любые сбои глушатся — это
    необязательная функция.
    """

    def __init__(self, settings: Settings, words: list[str] | None = None) -> None:
        self.settings = settings
        self.words = [w.lower() for w in (words or DEFAULT_STOP_WORDS)]
        self.hit: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def available(self) -> bool:
        return HAS_VOSK and self.settings.vosk_path.is_dir()

    def start(self) -> "StopListener":
        if not self.available():
            return self
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        try:
            import sounddevice as sd
            import vosk

            model = load_vosk_model(self.settings.vosk_path)
            grammar = list(dict.fromkeys([*self.words, "[unk]"]))
            recognizer = vosk.KaldiRecognizer(
                model, int(self.settings.stt.sample_rate),
                json.dumps(grammar, ensure_ascii=False))
            kwargs = dict(samplerate=int(self.settings.stt.sample_rate),
                          blocksize=2000, dtype="int16", channels=1)
            device = self._device()
            if device is not None:
                kwargs["device"] = device
            with sd.RawInputStream(**kwargs) as stream:
                while not self._stop.is_set():
                    data, _ = stream.read(2000)
                    if not data:
                        continue
                    try:
                        if recognizer.AcceptWaveform(bytes(data)):
                            text = (json.loads(recognizer.Result()).get("text") or "").lower()
                        else:
                            text = (json.loads(recognizer.PartialResult())
                                    .get("partial") or "").lower()
                    except Exception:  # noqa: BLE001
                        continue
                    if stop_hit(text, self.words):
                        self.hit = text
                        return
        except Exception:  # noqa: BLE001
            log.exception("barge-in: слушатель остановлен")

    def cancel(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _device(self):
        return device_arg(self.settings.audio.mic_device)
