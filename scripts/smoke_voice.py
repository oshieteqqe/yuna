"""Офлайн smoke-прогон голосового тракта Юны — без микрофона.

Берёт wav (готовый или синтезированный голосом Silero), прогоняет его через
STT → роутер → LLM и, если нужно, через TTS. Печатает время каждого этапа.
Так проверяется, что весь конвейер жив целиком, а не по частям.

Примеры:

    python scripts/smoke_voice.py                       # синтез фразы по умолчанию
    python scripts/smoke_voice.py --phrase "Юна, сколько времени"
    python scripts/smoke_voice.py --wav путь\\к\\записи.wav
    python scripts/smoke_voice.py --wake --speak
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yuna2.assistant import Yuna  # noqa: E402
from yuna2.config import load_personality, load_settings, load_tools  # noqa: E402
from yuna2.timing import Timing  # noqa: E402
from yuna2.tts import prepare  # noqa: E402
from yuna2.wake import wake_hit  # noqa: E402

DEFAULT_PHRASE = "Юна, открой браузер пожалуйста"


def load_wav(path: Path, target_rate: int = 16000):
    """Прочитать wav как mono float32 16 кГц (простая линейная передискретизация)."""
    import numpy as np
    import soundfile as sf

    data, rate = sf.read(str(path), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    if rate != target_rate:
        size = int(len(data) * target_rate / rate)
        grid = np.linspace(0, len(data) - 1, size)
        data = np.interp(grid, np.arange(len(data)), data).astype(np.float32)
    return data, rate


def synthesize(tts, phrase: str, target_rate: int = 16000):
    """Синтезировать фразу голосом Silero и вернуть её как 16 кГц mono."""
    path = Path(tempfile.gettempdir()) / "yuna2_smoke_phrase.wav"
    model = tts._load_silero()
    tts._synth(model, phrase, path)
    return load_wav(path, target_rate)[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-прогон голосового тракта.")
    parser.add_argument("--wav", help="готовый wav вместо синтеза")
    parser.add_argument("--phrase", default=DEFAULT_PHRASE,
                        help="фраза для синтеза (если нет --wav)")
    parser.add_argument("--wake", action="store_true",
                        help="проверить слово-активатор на распознанном тексте")
    parser.add_argument("--speak", action="store_true",
                        help="озвучить ответ (иначе только синтез текста)")
    parser.add_argument("--turns", type=int, default=1,
                        help="сколько раз повторить прогон")
    args = parser.parse_args(argv)

    settings = load_settings()
    yuna = Yuna(settings, load_tools(), load_personality())
    yuna.bench = True

    print(f"STT: {yuna.stt.describe()}")
    print("Прогрев распознавания...")
    yuna.stt.warmup()

    if args.wav:
        samples, rate = load_wav(Path(args.wav), int(settings.stt.sample_rate))
        print(f"Источник: {args.wav} ({rate} Гц -> {settings.stt.sample_rate} Гц)")
    else:
        print(f"Синтезирую фразу: «{args.phrase}»")
        samples = synthesize(yuna.tts, args.phrase, int(settings.stt.sample_rate))

    duration = samples.size / float(settings.stt.sample_rate)
    print(f"Длина фразы: {duration:.2f} с\n")

    for turn in range(1, args.turns + 1):
        timing = Timing()
        print(f"--- прогон {turn} ---")
        with timing.stage("stt"):
            text = yuna.stt.transcribe(samples)
        print(f"Распознано: «{text}»")

        if args.wake:
            hit = wake_hit(text, settings.assistant.wake_words)
            print(f"Слово-активатор: {'есть' if hit else 'нет'}")

        reply = yuna.handle(text, timing)
        print(f"Юна: {reply}")

        if args.speak:
            with timing.stage("tts"):
                yuna.tts.speak(reply)
        else:
            # синтез в файл без воспроизведения — мерим только подготовку речи
            with timing.stage("tts_synth"):
                try:
                    path = Path(tempfile.gettempdir()) / "yuna2_smoke_reply.wav"
                    yuna.tts._synth(yuna.tts._load_silero(), prepare(reply), path)
                except Exception as exc:  # noqa: BLE001
                    print(f"(синтез пропущен: {exc})")

        print(f"[тайминги] {timing.line()}\n")
        time.sleep(0.05)

    print("Smoke завершён.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
