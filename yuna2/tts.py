"""Озвучка ответов: Silero TTS (torch). С фолбэком на голос Windows.

Важный нюанс: `torch.hub.load` печатает прогресс в `sys.stderr`. Когда процесс
запущен без консоли (pythonw, перенаправленный вывод), `sys.stderr` равен None
и Silero падает с `AttributeError: 'NoneType' object has no attribute 'write'`.
Поэтому перед загрузкой мы гарантируем непустой stderr.
"""

from __future__ import annotations

import ctypes
import logging
import os
import queue
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from .config import Settings

log = logging.getLogger("yuna2")

_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
           "августа", "сентября", "октября", "ноября", "декабря"]
_TRANSLIT = {
    "a": "а", "b": "б", "c": "ц", "d": "д", "e": "е", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "й", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "й", "z": "з",
}


# ---------------------------------------------------------------------------
# Подготовка текста к озвучке
# ---------------------------------------------------------------------------

def clean_text(text: str) -> str:
    """Убрать разметку (markdown, код), чтобы не читать её вслух."""
    value = text or ""
    value = re.sub(r"```.*?```", " [код пропущен] ", value, flags=re.S)
    value = re.sub(r"`([^`]*)`", r"\1", value)
    value = re.sub(r"[*_#>\[\]()]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _translit(word: str) -> str:
    out = []
    for char in word.lower():
        if char in _TRANSLIT:
            out.append(_TRANSLIT[char])
        elif char == ".":
            out.append(" точка ")
        elif char in "_-/":
            out.append(" ")
        else:
            out.append(char)
    return "".join(out)


def _say_number(match: re.Match) -> str:
    from num2words import num2words

    raw = match[0].strip().strip(" .,")
    if not raw:
        return ""
    try:
        if "." in raw or "," in raw:
            return num2words(float(raw.replace(" ", "").replace(",", ".")), lang="ru")
        return num2words(int(raw.replace(" ", "")), lang="ru")
    except Exception:  # noqa: BLE001
        return raw


def _say_clock(match: re.Match) -> str:
    from num2words import num2words

    return (f"{num2words(int(match[1]), lang='ru')} часов "
            f"{num2words(int(match[2]), lang='ru')} минут")


def _say_datetime(match: re.Match) -> str:
    from num2words import num2words

    year, month, day = int(match[1]), int(match[2]), int(match[3])
    hour, minute = int(match[4]), int(match[5])
    return (f"{day} {_MONTHS[month - 1]} {num2words(year, lang='ru')} года, "
            f"{num2words(hour, lang='ru')} часов {num2words(minute, lang='ru')} минут")


def normalize_speech(text: str) -> str:
    """Числа, время и латиницу превратить в произносимые слова."""
    text = re.sub(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::\d{2})?",
                  _say_datetime, text)
    text = re.sub(r"(\d{1,2}):(\d{2})(?![\d:])", _say_clock, text)
    # Число целиком: разряды («1 000 000») или дробь («2,5»). Разделитель НЕ
    # проглатывает следующее слово — иначе «3 файла» → «трифайла».
    text = re.sub(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*",
                  _say_number, text)
    return re.sub(r"[A-Za-z][A-Za-z0-9_.-]*", lambda m: _translit(m[0]), text)


def prosody(text: str) -> str:
    text = text.replace(";", ",")
    text = re.sub(r"\s+", " ", text).strip()
    if text and text[-1] not in ".!?…":
        text += "."
    return text


def split_to_chunks(text: str, limit: int = 500) -> list[str]:
    """Резать по предложениям — так синтез начинается раньше и звучит ровнее."""
    parts = re.split(r"(?<=[.!?…])\s+", text)
    chunks, buffer = [], ""
    for part in parts:
        candidate = (buffer + " " + part).strip() if buffer else part
        if len(candidate) > limit and buffer:
            chunks.append(buffer.strip())
            buffer = part
        else:
            buffer = candidate
    if buffer.strip():
        chunks.append(buffer.strip())
    return chunks or [text]


def prepare(text: str) -> str:
    return prosody(normalize_speech(clean_text(text)))


_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def split_ready(buffer: str) -> tuple[list[str], str]:
    """Отделить готовые предложения от незаконченного хвоста.

    Используется при потоковой озвучке: как только в буфере появилось
    законченное предложение — его можно синтезировать, не дожидаясь конца
    ответа модели.
    """
    parts = _SENTENCE_END.split(buffer)
    if len(parts) <= 1:
        return [], buffer
    ready = [part.strip() for part in parts[:-1] if part.strip()]
    return ready, parts[-1]


# ---------------------------------------------------------------------------
# Фоновое озвучивание (для потокового ответа)
# ---------------------------------------------------------------------------

class Speaker:
    """Очередь предложений, которые озвучиваются в отдельном потоке.

    Позволяет начинать речь, пока модель ещё дописывает ответ: генератор
    кладёт готовые предложения в очередь, а поток синтезирует их подряд.
    """

    _END = object()

    def __init__(self, tts: "Tts") -> None:
        self.tts = tts
        self.error: Exception | None = None
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._speaking = threading.Event()
        self._stopped = False

    def start(self) -> "Speaker":
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is self._END:
                return
            if self._stopped:
                continue
            self._speaking.set()
            try:
                self.tts.speak(item)
            except Exception as exc:  # noqa: BLE001
                self.error = exc
            finally:
                self._speaking.clear()

    def say(self, text: str) -> None:
        if text and text.strip() and not self._stopped:
            self._queue.put(text)

    @property
    def busy(self) -> bool:
        """Ещё есть что говорить (очередь не пуста или идёт воспроизведение)."""
        return self._speaking.is_set() or not self._queue.empty()

    def wait(self) -> None:
        """Дождаться конца речи (для контроля barge-in)."""
        while self.busy:
            time.sleep(0.05)

    def stop(self) -> None:
        """Резко прекратить речь: остановить плеер и очистить очередь."""
        self._stopped = True
        try:
            self.tts.stop()
        except Exception as exc:  # noqa: BLE001
            log.warning("speaker.stop: %s", exc)
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def close(self) -> None:
        self._queue.put(self._END)
        if self._thread is not None:
            self._thread.join()


# ---------------------------------------------------------------------------
# Гарантия непустого stderr (фикс падения torch.hub без консоли)
# ---------------------------------------------------------------------------

class _StderrGuard:
    """Временно подставить заглушку, если sys.stderr/sys.stdout отсутствуют."""

    def __enter__(self):
        self._saved = (sys.stderr, sys.stdout)
        self._opened = []
        if sys.stderr is None:
            devnull = open(os.devnull, "w", encoding="utf-8")
            self._opened.append(devnull)
            sys.stderr = devnull
        if sys.stdout is None:
            devnull = open(os.devnull, "w", encoding="utf-8")
            self._opened.append(devnull)
            sys.stdout = devnull
        return self

    def __exit__(self, *exc):
        sys.stderr, sys.stdout = self._saved
        for handle in self._opened:
            try:
                handle.close()
            except OSError:
                pass
        return False


# ---------------------------------------------------------------------------
# Озвучка
# ---------------------------------------------------------------------------

class Tts:
    """Silero TTS (или системный голос Windows как запасной вариант)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.voice_on = True
        self._model = None
        self._system = None
        self._lock = threading.Lock()
        self._speak_lock = threading.Lock()
        self._alias: str | None = None
        self._alias_lock = threading.Lock()
        self._tmp = Path(tempfile.gettempdir()) / "yuna2_tts"
        self._tmp.mkdir(exist_ok=True)

    # ------------------------------------------------------------- загрузка

    def _load_silero(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                import torch

                log.info("загружаю Silero TTS (голос %s)", self.settings.tts.voice)
                with _StderrGuard():
                    model, _ = torch.hub.load(
                        repo_or_dir="snakers4/silero-models", model="silero_tts",
                        language="ru", speaker="v4_ru", trust_repo=True)
                model.to(torch.device("cpu"))
                self._model = model
        return self._model

    def warmup(self) -> None:
        if str(self.settings.tts.engine).lower() != "silero":
            return
        try:
            self._load_silero()
        except Exception as exc:  # noqa: BLE001
            log.warning("прогрев TTS: %s", exc)

    # --------------------------------------------------------------- озвучка

    def speak(self, text: str) -> None:
        if not self.voice_on or not (text or "").strip():
            return
        with self._speak_lock:
            value = prepare(text)
            if not value:
                return
            if str(self.settings.tts.engine).lower() == "system":
                self._speak_system(value)
                return
            try:
                self._speak_silero(value)
            except Exception as exc:  # noqa: BLE001
                log.warning("Silero не смогла озвучить (%s) — пробую системный голос", exc)
                self._speak_system(value)

    def _speak_silero(self, value: str) -> None:
        model = self._load_silero()
        for stale in self._tmp.glob("tts_*.wav"):
            try:
                stale.unlink()
            except OSError:
                pass
        chunks = split_to_chunks(value)
        for index, chunk in enumerate(chunks):
            path = self._tmp / f"tts_{time.time_ns()}_{index}.wav"
            try:
                self._synth(model, chunk, path)
                self._play(str(path))
            finally:
                try:
                    path.unlink()
                except OSError:
                    pass
            if index < len(chunks) - 1:
                time.sleep(0.25)

    def _synth(self, model, text: str, path: Path) -> None:
        import soundfile as sf

        rate = int(self.settings.tts.sample_rate)
        audio = model.apply_tts(text=text, speaker=self.settings.tts.voice,
                                sample_rate=rate, put_accent=True, put_yo=True)
        sf.write(str(path), audio.cpu().numpy(),
                 samplerate=int(rate * float(self.settings.tts.rate)))

    def _speak_system(self, value: str) -> None:
        """Запасной вариант: голос Windows через System.Speech (PowerShell)."""
        from .sysops import run_powershell

        safe = value.replace("'", "''")
        run_powershell(
            "Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.Rate=-1;"
            f"$s.Speak('{safe}');", timeout=120)

    # ------------------------------------------------------------ MCI-плейер

    def _play(self, path: str) -> None:
        winmm = ctypes.windll.winmm
        alias = f"yuna2_tts_{time.time_ns()}"
        with self._alias_lock:
            self._alias = alias
        try:
            winmm.mciSendStringW(f'open "{path}" type waveaudio alias {alias}',
                                 None, 0, None)
            winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
        finally:
            winmm.mciSendStringW(f"close {alias}", None, 0, None)
            with self._alias_lock:
                if self._alias == alias:
                    self._alias = None

    def stop(self) -> None:
        """Прервать текущее воспроизведение (barge-in: «Юна, хватит»)."""
        with self._alias_lock:
            alias = self._alias
        if not alias:
            return
        try:
            ctypes.windll.winmm.mciSendStringW(f"stop {alias}", None, 0, None)
        except Exception as exc:  # noqa: BLE001
            log.warning("stop: %s", exc)
