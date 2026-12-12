"""Распознавание речи: sherpa-onnx (GigaAM v2) с откатом на Vosk.

Оба движка имеют одинаковый интерфейс `transcribe(samples) -> str`, где
`samples` — numpy float32 mono 16 кГц. Модель Vosk грузится лениво и одна на
процесс: её же переиспользует слово-активатор (`wake.py`).
"""

from __future__ import annotations

import importlib.util
import json
import logging
import threading
from abc import ABC, abstractmethod

from .config import Settings

log = logging.getLogger("yuna2")

HAS_SHERPA = importlib.util.find_spec("sherpa_onnx") is not None
HAS_VOSK = importlib.util.find_spec("vosk") is not None

# ---------------------------------------------------------------------------
# Vosk: одна модель на процесс (нужна и STT, и слову-активатору)
# ---------------------------------------------------------------------------

_vosk_lock = threading.Lock()
_vosk_module = None
_vosk_models: dict[str, object] = {}


def load_vosk_model(model_dir) -> object:
    """Ленивая загрузка модели Vosk (кэшируется по пути)."""
    global _vosk_module
    key = str(model_dir)
    with _vosk_lock:
        if _vosk_module is None:
            import vosk

            vosk.SetLogLevel(-1)
            _vosk_module = vosk
        if key not in _vosk_models:
            _vosk_models[key] = _vosk_module.Model(key)
        return _vosk_models[key]


# ---------------------------------------------------------------------------
# Движки
# ---------------------------------------------------------------------------

class SttEngine(ABC):
    name = "base"
    label = "base"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def transcribe(self, samples) -> str: ...


class SherpaStt(SttEngine):
    """GigaAM v2 CTC через sherpa-onnx. Быстро и точно для русского."""

    name = "sherpa-gigaam"
    label = "GigaAM v2 (sherpa-onnx)"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self._recognizer = None

    def available(self) -> bool:
        model = self.settings.sherpa_path
        return (HAS_SHERPA and (model / "model.int8.onnx").is_file()
                and (model / "tokens.txt").is_file())

    def _get_recognizer(self):
        if self._recognizer is None:
            with self._lock:
                if self._recognizer is None:
                    import sherpa_onnx

                    model = self.settings.sherpa_path
                    self._recognizer = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
                        model=str(model / "model.int8.onnx"),
                        tokens=str(model / "tokens.txt"),
                        num_threads=int(self.settings.stt.threads),
                        sample_rate=int(self.settings.stt.sample_rate),
                        feature_dim=80,
                        decoding_method="greedy_search",
                        provider="cpu",
                        debug=False,
                    )
        return self._recognizer

    def transcribe(self, samples) -> str:
        recognizer = self._get_recognizer()
        stream = recognizer.create_stream()
        stream.accept_waveform(int(self.settings.stt.sample_rate), samples.tolist())
        recognizer.decode_stream(stream)
        return (getattr(stream.result, "text", "") or "").strip()


class VoskStt(SttEngine):
    """Vosk small ru. Слабее GigaAM, но лёгкий — запасной вариант."""

    name = "vosk"
    label = "Vosk (small ru)"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self._vosk = None

    def available(self) -> bool:
        return HAS_VOSK and self.settings.vosk_path.is_dir()

    def model(self):
        model = load_vosk_model(self.settings.vosk_path)
        if self._vosk is None:
            import vosk

            self._vosk = vosk
        return model

    def transcribe(self, samples) -> str:
        import numpy as np

        pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
        recognizer = self._vosk.KaldiRecognizer(self.model(),
                                                int(self.settings.stt.sample_rate))
        recognizer.AcceptWaveform(pcm)
        return (json.loads(recognizer.FinalResult()).get("text") or "").strip()


# ---------------------------------------------------------------------------
# Фасад
# ---------------------------------------------------------------------------

class Stt:
    """Выбирает движок по настройке stt.engine: auto | sherpa | vosk."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._engine: SttEngine | None = None
        self._lock = threading.Lock()

    def _pick(self) -> SttEngine | None:
        with self._lock:
            if self._engine is not None:
                return self._engine
            choice = str(self.settings.stt.engine).strip().lower()
            order = {"vosk": [VoskStt], "sherpa": [SherpaStt]}.get(
                choice, [SherpaStt, VoskStt])
            for cls in order:
                engine = cls(self.settings)
                if engine.available():
                    self._engine = engine
                    log.info("движок STT: %s", engine.label)
                    return engine
            return None

    @property
    def engine(self) -> SttEngine | None:
        return self._pick()

    def transcribe(self, samples) -> str:
        engine = self._pick()
        if engine is None:
            raise RuntimeError(
                "Нет движка распознавания: нужны sherpa-onnx и модель GigaAM "
                "или Vosk с моделью (см. models/).")
        return engine.transcribe(samples)

    def warmup(self) -> None:
        """Прогреть recognizer/VAD, чтобы первый ответ не ждал загрузки."""
        try:
            engine = self._pick()
            if isinstance(engine, SherpaStt):
                engine._get_recognizer()
        except Exception:  # noqa: BLE001
            log.exception("прогрев STT")

    def describe(self) -> str:
        engine = self._pick()
        parts = [f"движок: {engine.label}" if engine else "движок: НЕ найден"]
        parts.append("GigaAM: да" if (self.settings.sherpa_path / "model.int8.onnx").is_file()
                     else "GigaAM: нет")
        parts.append("Vosk: да" if (HAS_VOSK and self.settings.vosk_path.is_dir())
                     else "Vosk: нет")
        return ", ".join(parts)
