"""Запуск Юны: настройка логов, разбор аргументов и выбор режима.

    python -m yuna2                 текстовый режим
    python -m yuna2 --bg            голосовой режим со словом-активатором
    python -m yuna2 --voice         голосовой режим без слова-активатора
    python -m yuna2 --text "привет" одна реплика и выход
    python -m yuna2 --devices       список микрофонов
    python -m yuna2 --bench         писать тайминги этапов в лог
    python -m yuna2 --stop          остановить работающую в фоне Юну
    python -m yuna2 --autostart on  автозапуск при входе (on|off|status)
    python -m yuna2 --setup         проверить пакеты/модели/Ollama
    python -m yuna2 --setup --download  докачать недостающее
    python -m yuna2 --hub           поднять веб-панель и открыть браузер
    python -m yuna2 --shortcut      ярлык «Юна — панель» на рабочем столе
    python -m yuna2 --shortcut remove  убрать ярлык
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from . import __version__
from .config import (PROGRAM_DIR, load_personality, load_settings, load_tools,
                     validate as config_warnings)


def setup_logging(level: str = "INFO") -> None:
    logs = PROGRAM_DIR / "logs"
    logs.mkdir(exist_ok=True)
    root = logging.getLogger()
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    # Не плодим обработчики при повторных вызовах (тесты, повторный запуск).
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return
    handler = RotatingFileHandler(logs / "yuna2.log", maxBytes=1_000_000,
                                  backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)


def build() -> "Yuna":
    from .assistant import Yuna

    settings = load_settings()
    setup_logging(settings.behavior.log_level)
    for warning in config_warnings(settings):
        logging.getLogger("yuna2").warning("конфиг: %s", warning)
    box = load_tools()
    personality = load_personality()
    return Yuna(settings, box, personality)


def main(argv: list[str] | None = None) -> int:
    _guard_console()
    prog = os.path.basename(sys.argv[0] or "").removesuffix(".exe") or "yuna2"
    parser = argparse.ArgumentParser(
        prog=prog, description="Юна — локальный голосовой помощник.")
    parser.add_argument("--bg", action="store_true",
                        help="голосовой режим со словом-активатором «Юна»")
    parser.add_argument("--voice", action="store_true",
                        help="голосовой режим без слова-активатора")
    parser.add_argument("--text", metavar="ФРАЗА",
                        help="обработать одну фразу и выйти")
    parser.add_argument("--no-tts", action="store_true", help="не озвучивать ответы")
    parser.add_argument("--devices", action="store_true",
                        help="показать список аудиоустройств")
    parser.add_argument("--stt", action="store_true", help="показать движок распознавания")
    parser.add_argument("--bench", action="store_true",
                        help="писать тайминги этапов (wake/STT/LLM/TTS) в лог")
    parser.add_argument("--stop", action="store_true",
                        help="остановить работающую в фоне Юну")
    parser.add_argument("--autostart", choices=["on", "off", "status"],
                        help="автозапуск при входе (Планировщик задач)")
    parser.add_argument("--setup", action="store_true",
                        help="проверить пакеты/модели/Ollama")
    parser.add_argument("--download", action="store_true",
                        help="с --setup: докачать недостающее")
    parser.add_argument("--prune", action="store_true",
                        help="ужать память до лимита и выйти")
    parser.add_argument("--hub", action="store_true",
                        help="поднять веб-панель (127.0.0.1) и открыть браузер")
    parser.add_argument("--shortcut", nargs="?", const="create",
                        choices=["create", "remove"],
                        help="ярлык «Юна — панель» на рабочем столе "
                             "(create|remove)")
    parser.add_argument("--version", action="version", version=f"yuna2 {__version__}")
    args = parser.parse_args(argv)

    try:
        return _run(args)
    except KeyboardInterrupt:
        print("\nПрервано.")
        return 130
    except Exception as exc:  # noqa: BLE001
        # Одна понятная строка вместо сырого трейсбека; детали — в логе.
        logging.getLogger("yuna2").exception("непредвиденная ошибка")
        print(f"Непредвиденная ошибка: {exc}\n"
              f"Подробности — в {PROGRAM_DIR / 'logs' / 'yuna2.log'}")
        return 1


def _run(args) -> int:
    from . import runtime

    if args.stop:
        return _stop_running()

    if args.shortcut:
        from .shortcut import install, remove

        print(install() if args.shortcut == "create" else remove())
        return 0

    if args.autostart:
        from . import autostart

        action = {"on": autostart.enable, "off": autostart.disable,
                  "status": autostart.status}[args.autostart]
        print(action())
        return 0

    if args.setup:
        from .setup_check import run_setup

        return run_setup(download=args.download)

    if args.prune:
        from .memory import Memory

        settings = load_settings()
        memory = Memory(settings.memory_path, max_items=settings.memory.max_items)
        removed = memory.prune()
        print(f"Память: удалено {removed}, осталось {memory.count()}.")
        return 0

    if args.devices:
        from .audio import Audio

        print(Audio.list_devices())
        return 0

    yuna = build()
    yuna.bench = args.bench
    if args.hub:
        yuna.settings.hub.enabled = True
        yuna.settings.hub.open_browser = True
    if args.stt:
        print(yuna.stt.describe())
        return 0

    if args.no_tts:
        yuna.tts.voice_on = False

    if args.text:
        reply = yuna.handle(args.text)
        print(reply)
        return 0

    # Долгий режим — держим единственный экземпляр.
    if not runtime.claim():
        print(f"Юна уже запущена (PID {runtime.running_pid()}). "
              "Остановить: python -m yuna2 --stop")
        return 1
    hub = None
    try:
        _start_quit_watchdog(yuna)
        yuna.warmup()
        if yuna.settings.hub.enabled:
            from .hub import Hub

            hub = Hub(yuna).start()
        if args.bg or (args.hub and not args.voice):
            yuna.run_voice(use_wake=True)
        elif args.voice:
            yuna.run_voice(use_wake=False)
        else:
            yuna.run_text()
    finally:
        if hub is not None:
            hub.stop()
        runtime.release()
    return 0


def _stop_running() -> int:
    """Остановить фоновую Юну: мягко (файл-маркер), иначе принудительно."""
    from . import runtime

    pid = runtime.running_pid()
    if pid is None:
        runtime.clear_stop()
        print("Юна не запущена.")
        return 0
    runtime.request_stop()
    if runtime.wait_stopped(pid):
        print(f"Юна остановлена (PID {pid}).")
    else:
        runtime.force_kill(pid)
        print(f"Юна не ответила — завершила принудительно (PID {pid}).")
    runtime.clear_stop()
    return 0


def _start_quit_watchdog(yuna, grace: float = 5.0) -> None:
    """Подстраховка к кнопке «Остановить Юну».

    Мягкая остановка (файл-маркер + событие `_quit`) срабатывает в голосовом
    цикле. Но в текстовом режиме ввод блокирует поток, поэтому если через
    `grace` секунд процесс не завершился сам — выходим принудительно.
    """
    import os
    import threading
    import time

    quit_event = getattr(yuna, "_quit", None)
    if quit_event is None:
        return

    def watch() -> None:
        quit_event.wait()
        time.sleep(grace)
        try:
            from . import runtime

            runtime.release()
            runtime.clear_stop()
        except Exception:  # noqa: BLE001
            pass
        logging.getLogger("yuna2").warning("Юна не остановилась сама — выхожу.")
        os._exit(0)

    threading.Thread(target=watch, daemon=True, name="yuna-quit-watchdog").start()


def _guard_console() -> None:
    """Без консоли (pythonw) stdin/stderr отсутствуют — подставляем заглушки.

    Это важно, потому что `torch.hub.load` внутри Silero пишет в `sys.stderr`.
    """
    import os

    if sys.stderr is None or sys.stdout is None:
        devnull = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = devnull
        if sys.stdout is None:
            sys.stdout = devnull
    if sys.stdin is None:
        sys.stdin = open(os.devnull, "r", encoding="utf-8")


if __name__ == "__main__":
    _guard_console()
    raise SystemExit(main())
