"""Загрузка конфигов ЮНЫ из TOML (config/yuna.toml, tools.toml, personality.toml).

Здесь только чтение и приведение типов. Никакой логики ассистента.
TOML читается стандартной библиотекой `tomllib` (Python 3.11+).
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path
from typing import Any, TypeVar


def _program_dir() -> Path:
    """Корень Юны: папка с config/, data/, logs/, models/.

    По умолчанию — папка проекта (там же, где пакет ``yuna2``). Переменная
    окружения ``YUNA_HOME`` позволяет вынести данные в другое место (например,
    при установке пакетом через pip, когда каталог пакета только для чтения).
    """
    override = os.environ.get("YUNA_HOME")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


PROGRAM_DIR = _program_dir()
CONFIG_DIR = PROGRAM_DIR / "config"

T = TypeVar("T")


# ---------------------------------------------------------------------------
# yuna.toml
# ---------------------------------------------------------------------------

@dataclass
class AssistantCfg:
    name: str = "Юна"
    wake_words: list[str] = field(default_factory=lambda: ["юна"])


@dataclass
class ModelsCfg:
    fast: str = "qwen2.5:3b"
    expert: str = "qwen3.5:4b"
    embed: str = "nomic-embed-text"
    host: str = "http://127.0.0.1:11434"
    router: str = "heuristic"
    num_thread: int = 6
    num_gpu: int = 0
    keep_alive: str = "60m"
    temperature: float = 0.7
    max_tokens_fast: int = 256
    max_tokens_expert: int = 512
    history_turns: int = 4
    fast_think: bool = False
    expert_think: bool = False


@dataclass
class SttCfg:
    engine: str = "auto"
    sherpa_model: str = "models/sherpa-onnx-nemo-ctc-giga-am-v2-russian-2025-04-19"
    vosk_model: str = "models/vosk-model-small-ru-0.22"
    vad_model: str = "models/silero_vad.onnx"
    threads: int = 4
    sample_rate: int = 16000
    min_silence: float = 0.5
    min_speech: float = 0.25
    threshold: float = 0.5


@dataclass
class TtsCfg:
    engine: str = "silero"
    voice: str = "baya"
    rate: float = 0.9
    sample_rate: int = 48000


@dataclass
class AudioCfg:
    mic_device: Any = "default"
    silence_sec: float = 1.5
    max_sec: float = 30.0
    no_speech_sec: float = 4.0
    chime: bool = True              # звуковой сигнал на «Юна» и старт записи
    followup_turns: int = 2         # сколько реплик можно сказать без «Юна»
    barge_in: bool = True           # «Юна, хватит» перебивает Юну во время речи


@dataclass
class MemoryCfg:
    path: str = "data/memory.json"
    top_k: int = 5
    async_extract: bool = True
    max_items: int = 1000          # предел памяти: лишнее вытесняется


@dataclass
class BehaviorCfg:
    actions_enabled: bool = True
    dangerous_enabled: bool = False
    confirm_ttl_sec: int = 60
    work_dir: str = "data"
    log_level: str = "INFO"


@dataclass
class HubCfg:
    """Локальная веб-панель управления (без внешних зависимостей)."""
    enabled: bool = True             # поднимать панель при запуске
    host: str = "127.0.0.1"          # только локально
    port: int = 8765
    open_browser: bool = False       # открывать браузер (или флаг --hub)


@dataclass
class Settings:
    assistant: AssistantCfg = field(default_factory=AssistantCfg)
    models: ModelsCfg = field(default_factory=ModelsCfg)
    stt: SttCfg = field(default_factory=SttCfg)
    tts: TtsCfg = field(default_factory=TtsCfg)
    audio: AudioCfg = field(default_factory=AudioCfg)
    memory: MemoryCfg = field(default_factory=MemoryCfg)
    behavior: BehaviorCfg = field(default_factory=BehaviorCfg)
    hub: HubCfg = field(default_factory=HubCfg)

    # --- удобные пути (все относительные считаются от корня проекта) ---

    def resolve(self, value: str | Path) -> Path:
        path = Path(str(value)).expanduser()
        return path if path.is_absolute() else PROGRAM_DIR / path

    @property
    def sherpa_path(self) -> Path:
        return self.resolve(self.stt.sherpa_model)

    @property
    def vosk_path(self) -> Path:
        return self.resolve(self.stt.vosk_model)

    @property
    def vad_path(self) -> Path:
        return self.resolve(self.stt.vad_model)

    @property
    def memory_path(self) -> Path:
        return self.resolve(self.memory.path)

    @property
    def work_path(self) -> Path:
        return self.resolve(self.behavior.work_dir)


def device_arg(value):
    """Значение `mic_device` для sounddevice: индекс — числом, имя — строкой.

    TOML не различает «индекс» и «имя»: число приводится к строке при разборе
    конфига, а sounddevice воспринимает строку как часть имени устройства.
    Поэтому `mic_device = 3` нужно вернуть обратно числом.
    """
    if value in (None, "", "default", "по умолчанию"):
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lstrip("+-").isdigit():
            return int(stripped)
        return stripped
    return value


# ---------------------------------------------------------------------------
# tools.toml
# ---------------------------------------------------------------------------

@dataclass
class AppSpec:
    name: str
    launch: str = ""
    aliases: list[str] = field(default_factory=list)
    process: str = ""  # имя .exe для закрытия (иначе выводится из launch)


@dataclass
class SiteSpec:
    name: str
    url: str = ""
    aliases: list[str] = field(default_factory=list)


@dataclass
class BindSpec:
    triggers: list[str] = field(default_factory=list)
    do: str = ""
    run: str = ""
    reply: str = ""
    danger: bool = False


@dataclass
class Hotkey:
    """Глобальная горячая клавиша: сочетание → действие.

    `keys` — строка вида "ctrl+alt+y". `do` — встроенный навык (volume_up,
    mute, screenshot…), либо специальное действие: "activate" (разбудить Юну,
    как слово «Юна»), "stop" (прервать её речь), "quit" (остановить Юну).
    """
    keys: str = ""
    do: str = ""
    value: int | None = None


@dataclass
class ScenarioStep:
    """Один шаг сценария: открыть/закрыть/навык/команда/реплика."""
    app: str = ""
    close: str = ""
    site: str = ""
    do: str = ""
    value: int | None = None
    run: str = ""
    reply: str = ""


@dataclass
class Scenario:
    """Именованный набор шагов, включаемый одной фразой (как workspace в Hyprland)."""
    name: str = ""
    triggers: list[str] = field(default_factory=list)
    reply: str = ""
    danger: bool = False
    steps: list[ScenarioStep] = field(default_factory=list)


@dataclass
class ToolBox:
    apps: list[AppSpec] = field(default_factory=list)
    sites: list[SiteSpec] = field(default_factory=list)
    binds: list[BindSpec] = field(default_factory=list)
    scenarios: list[Scenario] = field(default_factory=list)
    hotkeys: list[Hotkey] = field(default_factory=list)


# ---------------------------------------------------------------------------
# personality.toml
# ---------------------------------------------------------------------------

@dataclass
class Personality:
    system: str = "Ты — Юна, голосовой помощник."
    extract: str = ""


# ---------------------------------------------------------------------------
# Чтение
# ---------------------------------------------------------------------------

def _read_toml(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _merge(base: dict, extra: dict) -> dict:
    """Слить два TOML-словаря.

    Вложенные таблицы сливаются рекурсивно, а списки (`[[app]]`, `[[bind]]`…)
    **дополняются** — так включённый файл добавляет свои приложения к базовым.
    Совпавшие скаляры из `extra` перекрывают `base`.
    """
    for key, value in extra.items():
        if key not in base:
            base[key] = value
        elif isinstance(base[key], dict) and isinstance(value, dict):
            _merge(base[key], value)
        elif isinstance(base[key], list) and isinstance(value, list):
            base[key].extend(value)
        else:
            base[key] = value
    return base


_VAR = re.compile(r"\$\{([^}]+)\}")


def _substitute(value: Any, variables: dict) -> Any:
    """Заменить `${имя}` во всех строках значениями из таблицы `[vars]`."""
    if isinstance(value, str):
        return _VAR.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, dict):
        return {k: _substitute(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, variables) for v in value]
    return value


def _read_config(path: Path, _seen: set[Path] | None = None) -> dict:
    """Прочитать TOML с поддержкой `include` и `[vars]`.

    `include` — путь/маска (или их список) **относительно папки этого файла**.
    Содержимое включённых файлов сливается (списки дополняются, свои скаляры
    важнее). Строки вида `${имя}` подставляются из таблицы `[vars]`.
    """
    seen = set() if _seen is None else _seen
    path = path.resolve()
    if path in seen or not path.is_file():
        return {}
    seen.add(path)
    raw = _read_toml(path)
    includes = raw.pop("include", [])
    if isinstance(includes, str):
        includes = [includes]
    merged: dict = {}
    for pattern in includes:
        if not isinstance(pattern, str) or not pattern.strip():
            continue
        target = path.parent / pattern.strip()
        text = str(target)
        matches = (sorted(target.parent.glob(target.name))
                   if any(ch in text for ch in "*?[") else [target])
        for match in matches:
            if match.is_file():
                _merge(merged, _read_config(match, seen))
    _merge(merged, raw)
    return _substitute(merged, merged.get("vars", {}))


def _scenario(item: dict) -> Scenario:
    """Собрать сценарий: поля плюс вложенные шаги `[[scenario.steps]]`."""
    scenario = _fill(Scenario, item)
    scenario.steps = [_fill(ScenarioStep, step) for step in item.get("steps", [])]
    return scenario


def _fill(cls: type[T], data: dict) -> T:
    """Создать dataclass из словаря TOML, приведя значения к типам полей."""
    if not isinstance(data, dict):
        data = {}
    kwargs: dict[str, Any] = {}
    for item in fields(cls):
        if item.name not in data:
            continue
        if item.default is not MISSING:
            default = item.default
        elif item.default_factory is not MISSING:  # type: ignore[comparison-overlap]
            default = item.default_factory()  # type: ignore[misc]
        else:
            default = None
        kwargs[item.name] = _coerce(data[item.name], default)
    try:
        return cls(**kwargs)
    except TypeError as exc:
        raise ValueError(f"{cls.__name__}: {exc} (проверь config)") from exc


def _coerce(value: Any, default: Any) -> Any:
    """Привести значение из TOML к типу значения по умолчанию."""
    if default is None:
        return value
    if isinstance(default, bool):
        return value if isinstance(value, bool) else (
            str(value).strip().lower() in {"1", "true", "yes", "on", "да"})
    try:
        if isinstance(default, int) and not isinstance(default, bool):
            return int(value)
        if isinstance(default, float):
            return float(value)
        if isinstance(default, str):
            return str(value)
    except (TypeError, ValueError):
        return default
    if isinstance(default, list):
        return list(value) if isinstance(value, (list, tuple)) else default
    return value


def load_settings(path: Path | None = None) -> Settings:
    path = Path(path or CONFIG_DIR / "yuna.toml")
    if not path.is_file():
        print(f"[конфиг] {path} не найден — беру значения по умолчанию.")
        return Settings()
    raw = _read_config(path)
    return Settings(
        assistant=_fill(AssistantCfg, raw.get("assistant", {})),
        models=_fill(ModelsCfg, raw.get("models", {})),
        stt=_fill(SttCfg, raw.get("stt", {})),
        tts=_fill(TtsCfg, raw.get("tts", {})),
        audio=_fill(AudioCfg, raw.get("audio", {})),
        memory=_fill(MemoryCfg, raw.get("memory", {})),
        behavior=_fill(BehaviorCfg, raw.get("behavior", {})),
        hub=_fill(HubCfg, raw.get("hub", {})),
    )


def load_tools(path: Path | None = None) -> ToolBox:
    path = Path(path or CONFIG_DIR / "tools.toml")
    if not path.is_file():
        print(f"[конфиг] {path} не найден — инструментов нет.")
        return ToolBox()
    raw = _read_config(path)
    return ToolBox(
        apps=[_fill(AppSpec, item) for item in raw.get("app", [])],
        sites=[_fill(SiteSpec, item) for item in raw.get("site", [])],
        binds=[_fill(BindSpec, item) for item in raw.get("bind", [])],
        scenarios=[_scenario(item) for item in raw.get("scenario", [])],
        hotkeys=[_fill(Hotkey, item) for item in raw.get("hotkey", [])],
    )


def load_personality(path: Path | None = None) -> Personality:
    path = Path(path or CONFIG_DIR / "personality.toml")
    if not path.is_file():
        return Personality()
    raw = _read_config(path)
    return _fill(Personality, raw.get("personality", {}))


def validate(settings: Settings) -> list[str]:
    """Проверить конфиг и вернуть понятные предупреждения (не ошибки).

    Загрузка нарочно терпимая: неизвестные ключи игнорируются, а некорректные
    значения заменяются значениями по умолчанию. Эта функция подсказывает, что
    в конфиге выглядит подозрительно, — её вывод идёт в лог и в `--setup`.
    """
    warnings: list[str] = []
    hub = settings.hub
    host = str(hub.host or "").strip().lower()
    if host not in {"", "127.0.0.1", "localhost", "::1", "[::1]"}:
        warnings.append(
            f"hub.host = {hub.host!r}: панель станет доступна из сети. "
            "Для локальной работы оставь 127.0.0.1.")
    try:
        port = int(hub.port)
        if not 0 <= port <= 65535:
            warnings.append(f"hub.port = {port}: должен быть от 0 до 65535.")
    except (TypeError, ValueError):
        warnings.append(f"hub.port = {hub.port!r}: не число.")

    numeric = [
        ("stt.sample_rate", settings.stt.sample_rate, 8000, 48000),
        ("tts.sample_rate", settings.tts.sample_rate, 8000, 48000),
        ("stt.threads", settings.stt.threads, 1, 64),
        ("models.num_thread", settings.models.num_thread, 1, 64),
    ]
    for name, value, low, high in numeric:
        try:
            number = int(value)
        except (TypeError, ValueError):
            warnings.append(f"{name} = {value!r}: не число.")
            continue
        if not low <= number <= high:
            warnings.append(f"{name} = {number}: ожидается в диапазоне {low}…{high}.")

    try:
        if not 0.0 < float(settings.stt.threshold) <= 1.0:
            warnings.append(
                f"stt.threshold = {settings.stt.threshold}: должен быть в (0, 1].")
    except (TypeError, ValueError):
        warnings.append(f"stt.threshold = {settings.stt.threshold!r}: не число.")

    for name, value in (("audio.silence_sec", settings.audio.silence_sec),
                        ("audio.max_sec", settings.audio.max_sec),
                        ("audio.no_speech_sec", settings.audio.no_speech_sec)):
        try:
            if float(value) <= 0:
                warnings.append(f"{name} = {value}: должно быть больше нуля.")
        except (TypeError, ValueError):
            warnings.append(f"{name} = {value!r}: не число.")

    if int(settings.memory.max_items) < 1:
        warnings.append("memory.max_items: должен быть хотя бы 1.")
    if str(settings.models.router).strip().lower() not in {"heuristic", "off"}:
        warnings.append(
            f"models.router = {settings.models.router!r}: понимаю только "
            "'heuristic' или 'off' — использую heuristic.")
    if str(settings.stt.engine).strip().lower() not in {"auto", "sherpa", "vosk"}:
        warnings.append(
            f"stt.engine = {settings.stt.engine!r}: понимаю auto/sherpa/vosk.")
    return warnings


# ---------------------------------------------------------------------------
# Запись горячих клавиш обратно в tools.toml
# ---------------------------------------------------------------------------

def _toml_str(value: Any) -> str:
    """Строка в кавычках для TOML (экранирование как в JSON)."""
    import json

    return json.dumps(str(value), ensure_ascii=False)


def _strip_hotkeys(text: str) -> str:
    """Убрать из текста tools.toml все блоки `[[hotkey]]` и их комментарии.

    Блок `[[hotkey]]` длится от своего заголовка до следующего заголовка
    таблицы (`[` или `[[`) либо до конца файла. Комментарии, стоящие прямо
    над блоком (подпись раздела), тоже убираем, чтобы не копились.
    """
    out: list[str] = []
    skip = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[["):
            skip = stripped == "[[hotkey]]"
            if skip:
                while out and out[-1].strip().startswith("#"):
                    out.pop()
                continue
        elif stripped.startswith("["):
            skip = False
        if not skip:
            out.append(line)
    return "\n".join(out)


def save_hotkeys(hotkeys: list[Hotkey], path: Path | None = None) -> Path:
    """Записать `[[hotkey]]` в tools.toml, сохранив остальной файл как есть."""
    path = Path(path or CONFIG_DIR / "tools.toml")
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    body = _strip_hotkeys(text).rstrip()
    lines = [body, ""] if body else []
    lines.append("# --- Горячие клавиши ([[hotkey]]): keys — сочетание, "
                 "do — действие ---")
    for hotkey in hotkeys:
        lines.append("[[hotkey]]")
        lines.append(f"keys = {_toml_str(hotkey.keys)}")
        lines.append(f"do   = {_toml_str(hotkey.do)}")
        if hotkey.value is not None:
            lines.append(f"value = {int(hotkey.value)}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path
