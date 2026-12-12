"""Диагностика и подготовка окружения Юны.

Проверяет пакеты Python, модели (STT/VAD) и Ollama и, по флагу `--download`,
докачивает недостающее.

    python -m yuna2 --setup             только проверка (что есть, чего нет)
    python -m yuna2 --setup --download  ещё и докачать недостающее
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .config import (PROGRAM_DIR, Settings, load_personality, load_settings,
                     validate)
from .llm import LLM

# Пакеты и человекочитаемое имя.
PACKAGES = [
    ("numpy", "numpy"),
    ("sounddevice", "sounddevice (микрофон/динамик)"),
    ("soundfile", "soundfile (запись/чтение WAV)"),
    ("num2words", "num2words (числа словами)"),
    ("ollama", "ollama (клиент модели)"),
    ("vosk", "vosk (слово-активатор)"),
    ("sherpa_onnx", "sherpa_onnx (GigaAM STT)"),
    ("torch", "torch (Silero TTS)"),
]

# Откуда что брать.
GIGAAM_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
              "asr-models/sherpa-onnx-nemo-ctc-giga-am-v2-russian-2025-04-19"
              ".tar.bz2")
VOSK_URL = "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip"
VAD_URL = ("https://raw.githubusercontent.com/snakers4/silero-vad/master/"
           "src/silero_vad/data/silero_vad.onnx")


@dataclass
class Problem:
    kind: str      # pip | gigaam | vosk | vad | ollama | ollama_server
    key: str       # имя пакета/модели
    label: str


# --------------------------------------------------------------------- общее

def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:  # noqa: BLE001
        return False


def _ok(flag: bool) -> str:
    return "OK " if flag else "-- "


def _ollama_names(llm: LLM) -> list[str]:
    """Список имён моделей Ollama (без тега).

    `client().list()` в разных версиях отдаёт dict, список или pydantic-объект
    `ListResponse` — аккуратно поддерживаем все три.
    """
    try:
        data = llm.client().list()
    except Exception:  # noqa: BLE001
        return []
    raw = getattr(data, "models", None)
    if raw is None and isinstance(data, dict):
        raw = data.get("models", [])
    if raw is None:
        raw = data if isinstance(data, (list, tuple)) else []
    names = []
    for item in raw or []:
        if isinstance(item, dict):
            name = item.get("model") or item.get("name")
        else:
            name = getattr(item, "model", None) or getattr(item, "name", None)
        if name:
            names.append(str(name).split(":")[0])
    return names


def _present(names: list[str], wanted: str) -> bool:
    base = wanted.split(":")[0]
    return base in names


# ------------------------------------------------------------------- проверка

def _collect(settings: Settings) -> tuple[list[str], list[Problem]]:
    """Собрать отчёт (строки для печати) и список проблем."""
    report: list[str] = []
    problems: list[Problem] = []

    report.append("[Пакеты Python]")
    for module, label in PACKAGES:
        ok = _has_module(module)
        report.append(f"  {_ok(ok)} {label}")
        if not ok:
            problems.append(Problem("pip", module, label))

    report.append("")
    report.append("[Модели]")
    gigaam = (settings.sherpa_path.is_dir()
              and any(settings.sherpa_path.glob("*.onnx")))
    vosk = settings.vosk_path.is_dir()
    vad = settings.vad_path.is_file()
    report.append(f"  {_ok(gigaam)} GigaAM STT ({settings.sherpa_path.name})")
    report.append(f"  {_ok(vosk)} Vosk для слова-активатора ({settings.vosk_path.name})")
    report.append(f"  {_ok(vad)} Silero VAD ({settings.vad_path.name})")
    if not gigaam:
        problems.append(Problem("gigaam", "gigaam", "GigaAM STT"))
    if not vosk:
        problems.append(Problem("vosk", "vosk", "Vosk"))
    if not vad:
        problems.append(Problem("vad", "vad", "Silero VAD"))

    cache = (Path.home() / ".cache/torch/hub/snakers4_silero-models_master/"
             "src/silero/model/v4_ru.pt")
    if cache.is_file():
        report.append("  OK  Silero TTS (голос)")
    else:
        report.append("  --  Silero TTS (голос скачается сам при первом запуске)")

    report.append("")
    report.append("[Ollama]")
    llm = LLM(settings, load_personality())
    if not llm.available():
        report.append("  --  сервер недоступен (запусти `ollama serve`)")
        problems.append(Problem("ollama_server", "", "Сервер Ollama"))
        return report, problems
    report.append("  OK  сервер отвечает")
    names = _ollama_names(llm)
    wanted = [settings.models.fast, settings.models.embed]
    if settings.models.expert and settings.models.expert != settings.models.fast:
        wanted.append(settings.models.expert)
    for model in wanted:
        present = _present(names, model)
        report.append(f"  {_ok(present)} модель {model}")
        if not present:
            problems.append(Problem("ollama", model, model))
    return report, problems


# ------------------------------------------------------------------ установка

def _download(url: str, dest: Path, timeout: int = 120) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    tmp = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with tmp.open("wb") as fh:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if total:
                    print(f"\r    {dest.name}: {done * 100 // total}%", end="")
        print()
    os.replace(tmp, dest)


def _check_archive_paths(names, dest_dir: Path) -> None:
    """Не дать архиву выйти за пределы `dest_dir` (path traversal).

    Архив приходит из интернета, поэтому запись по путям вида `../../x` или
    абсолютным (`C:\\Windows\\...`) должна быть отклонена.
    """
    dest = dest_dir.resolve()
    for name in names:
        target = (dest / name).resolve()
        if target != dest and dest not in target.parents:
            raise ValueError(f"небезопасный путь в архиве: {name}")


def _extract(archive: Path, dest_dir: Path, kind: str) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    if kind == "zip":
        with zipfile.ZipFile(archive) as zf:
            _check_archive_paths(zf.namelist(), dest_dir)
            zf.extractall(dest_dir)
    else:
        with tarfile.open(archive, "r:bz2") as tf:
            members = tf.getmembers()
            _check_archive_paths([m.name for m in members], dest_dir)
            # Python 3.12+ поддерживает фильтр данных; на 3.11 путь уже проверен.
            if hasattr(tarfile, "data_filter"):
                tf.extractall(dest_dir, filter="data")
            else:
                tf.extractall(dest_dir)


def _fix(settings: Settings, problem: Problem) -> bool:
    """Попытаться решить одну проблему. True — получилось."""
    tmp = PROGRAM_DIR / "data" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        if problem.kind == "pip":
            print(f"  pip install {problem.key} …")
            subprocess.run([sys.executable, "-m", "pip", "install", problem.key],
                           check=False)
            return _has_module(problem.key)
        if problem.kind == "gigaam":
            archive = tmp / "gigaam.tar.bz2"
            print("  Качаю GigaAM (~160 МБ)…")
            _download(GIGAAM_URL, archive)
            print("  Распаковываю…")
            _extract(archive, PROGRAM_DIR / "models", "tar")
            return settings.sherpa_path.is_dir()
        if problem.kind == "vosk":
            archive = tmp / "vosk.zip"
            print("  Качаю Vosk (~45 МБ)…")
            _download(VOSK_URL, archive)
            print("  Распаковываю…")
            _extract(archive, PROGRAM_DIR / "models", "zip")
            return settings.vosk_path.is_dir()
        if problem.kind == "vad":
            print("  Качаю Silero VAD…")
            _download(VAD_URL, settings.vad_path)
            return settings.vad_path.is_file()
        if problem.kind == "ollama":
            print(f"  ollama pull {problem.key} …")
            client = LLM(settings, load_personality()).client()
            client.pull(problem.key)
            return True
    except Exception as exc:  # noqa: BLE001
        print(f"    ошибка: {exc}")
        return False
    return False


# -------------------------------------------------------------------- запуск

def run_setup(download: bool = False) -> int:
    settings = load_settings()
    print("Проверка окружения Юны")
    print("=" * 46)
    warnings = validate(settings)
    if warnings:
        print("[Конфиг — на что обратить внимание]")
        for warning in warnings:
            print(f"  ! {warning}")
        print()
    report, problems = _collect(settings)
    print("\n".join(report))
    print("=" * 46)

    if not problems:
        print("Всё на месте — можно запускать.")
        return 0

    print(f"Проблем: {len(problems)}.")
    for problem in problems:
        print(f"  * {problem.label}")

    if not download:
        print("\nЧтобы докачать недостающее, запусти:")
        print("    python -m yuna2 --setup --download")
        return 1

    print("\nДокачиваю недостающее…")
    fixed = 0
    for problem in problems:
        if problem.kind == "ollama_server":
            print("  Сервер Ollama нельзя скачать — запусти `ollama serve`.")
            continue
        if _fix(settings, problem):
            fixed += 1
    print(f"\nГотово: исправлено {fixed} из {len(problems)}.")
    _, remaining = _collect(settings)
    if remaining:
        print("Осталось:")
        for problem in remaining:
            print(f"  * {problem.label}")
        return 1
    print("Всё на месте — можно запускать.")
    return 0
