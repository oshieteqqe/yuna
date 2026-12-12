"""Аудио: запись с микрофона с обрезкой по тишине (VAD) и воспроизведение WAV.

VAD — Silero через sherpa-onnx (если модель на месте), иначе простой порог
энергии. Воспроизведение — Windows MCI (winmm), без лишних зависимостей.
"""

from __future__ import annotations

import ctypes
import logging
import time
from pathlib import Path

import numpy as np

from .config import Settings, device_arg

log = logging.getLogger("yuna2")


def rms(array) -> float:
    if array.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(array))))


# ---------------------------------------------------------------------------
# Звуковые сигналы (chime)
# ---------------------------------------------------------------------------

# Небольшие мелодии: (частота Гц, длительность с). «вверх» — слушаю, «вниз» — всё.
_CHIMES: dict[str, list[tuple[int, float]]] = {
    "wake": [(660, 0.08), (990, 0.11)],
    "listen": [(880, 0.07)],
    "off": [(560, 0.09), (392, 0.13)],
}


def tone(freq: float, duration: float, rate: int = 44100,
         amplitude: float = 0.22) -> np.ndarray:
    """Короткая синусоида с плавным входом/выходом (без щелчков)."""
    samples = int(rate * duration)
    grid = np.arange(samples, dtype=np.float32)
    wave = amplitude * np.sin(2.0 * np.pi * freq * grid / rate)
    fade = min(int(rate * 0.008), samples // 2)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        wave[:fade] *= ramp
        wave[-fade:] *= ramp[::-1]
    return wave.astype(np.float32)


def _compose(kind: str, rate: int = 44100) -> np.ndarray | None:
    tones = _CHIMES.get(kind)
    if not tones:
        return None
    return np.concatenate([tone(freq, dur, rate) for freq, dur in tones])


class Audio:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.rate = int(settings.stt.sample_rate)
        self._vad = None
        self._vad_failed = False

    # ----------------------------------------------------------------- VAD

    def _get_vad(self):
        if self._vad_failed:
            return None
        if self._vad is not None:
            return self._vad
        try:
            import sherpa_onnx

            path = self.settings.vad_path
            if not path.is_file():
                self._vad_failed = True
                return None
            config = sherpa_onnx.VadModelConfig()
            config.silero_vad.model = str(path)
            config.silero_vad.min_silence_duration = float(self.settings.stt.min_silence)
            config.silero_vad.min_speech_duration = float(self.settings.stt.min_speech)
            config.silero_vad.threshold = float(self.settings.stt.threshold)
            config.sample_rate = self.rate
            config.num_threads = 1
            config.provider = "cpu"
            self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=30)
            return self._vad
        except Exception as exc:  # noqa: BLE001
            log.warning("VAD недоступен: %s", exc)
            self._vad_failed = True
            return None

    # --------------------------------------------------------------- запись

    def record(self) -> np.ndarray:
        """Записать одну фразу до паузы. Возвращает mono float32 16 кГц."""
        import sounddevice as sd

        silence_stop = float(self.settings.audio.silence_sec)
        max_sec = float(self.settings.audio.max_sec)
        no_speech_sec = float(self.settings.audio.no_speech_sec)
        energy_threshold = 0.012
        device = self._device()

        vad = self._get_vad()
        if vad is not None:
            try:
                vad.reset()
            except Exception:  # noqa: BLE001
                vad = None

        chunks: list[bytes] = []
        state = {"speech": False, "last": time.time()}

        def callback(indata, frames, timestamp, status) -> None:  # noqa: ARG001
            raw = bytes(indata)
            chunks.append(raw)
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if vad is not None:
                try:
                    vad.accept_waveform(arr)
                    speech = vad.is_speech_detected()
                except Exception:  # noqa: BLE001
                    speech = rms(arr) > energy_threshold
            else:
                speech = rms(arr) > energy_threshold
            if speech:
                state["speech"] = True
                state["last"] = time.time()

        kwargs = dict(samplerate=self.rate, blocksize=1600, dtype="int16",
                      channels=1, callback=callback)
        if device is not None:
            kwargs["device"] = device
        started = time.time()
        with sd.RawInputStream(**kwargs):
            while True:
                now = time.time()
                elapsed = now - started
                if elapsed > max_sec:
                    break
                if not state["speech"] and elapsed > no_speech_sec:
                    break
                if state["speech"] and (now - state["last"]) > silence_stop:
                    break
                time.sleep(0.05)

        if not chunks:
            return np.zeros(0, dtype=np.float32)
        samples = (np.frombuffer(b"".join(chunks), dtype=np.int16)
                   .astype(np.float32) / 32768.0)
        return self._trim(samples, energy_threshold)

    @staticmethod
    def _trim(samples: np.ndarray, threshold: float) -> np.ndarray:
        if samples.size == 0:
            return samples
        block = 1600
        levels = np.array([rms(samples[i:i + block])
                           for i in range(0, samples.size, block)])
        voiced = np.where(levels > threshold * 0.7)[0]
        if voiced.size:
            low = max(0, int(voiced[0]) - 2) * block
            high = min(samples.size, (int(voiced[-1]) + 3) * block)
            samples = samples[low:high]
        return samples

    # ------------------------------------------------------------- сигналы

    def chime(self, kind: str = "wake") -> None:
        """Проиграть короткий сигнал (не критично — тихо глотаем ошибки)."""
        if not getattr(self.settings.audio, "chime", True):
            return
        wave = _compose(kind)
        if wave is None:
            return
        try:
            import soundfile as sf

            path = temp_dir("yuna2_tts") / f"chime_{kind}.wav"
            sf.write(str(path), wave, 44100)
            self.play(str(path))
        except Exception as exc:  # noqa: BLE001
            log.warning("chime %s: %s", kind, exc)

    # ------------------------------------------------------------ воспроизведение

    @staticmethod
    def play(path: str) -> None:
        winmm = ctypes.windll.winmm
        alias = f"yuna2_{time.time_ns()}"
        try:
            winmm.mciSendStringW(f'open "{path}" type waveaudio alias {alias}',
                                 None, 0, None)
            winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
        finally:
            winmm.mciSendStringW(f"close {alias}", None, 0, None)

    # ---------------------------------------------------------------- устройство

    def _device(self):
        return device_arg(self.settings.audio.mic_device)

    @staticmethod
    def list_devices() -> str:
        try:
            import sounddevice as sd

            return str(sd.query_devices())
        except Exception as exc:  # noqa: BLE001
            return f"Не удалось получить список устройств: {exc}"


def temp_dir(sub: str = "yuna2_tts") -> Path:
    import tempfile

    path = Path(tempfile.gettempdir()) / sub
    path.mkdir(exist_ok=True)
    return path
