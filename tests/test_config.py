"""Тесты загрузки и приведения конфигов."""

from __future__ import annotations

from pathlib import Path

import pytest

from yuna2 import config as cfg
from yuna2.config import (AppSpec, BindSpec, Settings, load_personality,
                          load_settings, load_tools)


# --------------------------------------------------------------- yuna.toml

def test_default_settings_values():
    settings = load_settings()
    assert settings.assistant.name == "Юна"
    assert settings.models.fast
    assert settings.models.embed
    assert settings.memory.top_k > 0
    assert settings.memory.max_items > 0
    assert settings.stt.sample_rate == 16000


def test_paths_resolve_under_project():
    settings = load_settings()
    assert settings.sherpa_path.is_absolute()
    assert settings.vosk_path.is_absolute()
    assert settings.vad_path.is_absolute()
    assert settings.memory_path.is_absolute()
    assert settings.work_path.is_absolute()


def test_hub_defaults():
    settings = Settings()
    assert settings.hub.enabled is True
    assert settings.hub.host == "127.0.0.1"
    assert settings.hub.port > 0
    assert settings.hub.open_browser is False


def test_tools_load_hotkeys():
    box = load_tools()
    combos = [hotkey.keys for hotkey in box.hotkeys]
    assert "ctrl+alt+y" in combos
    assert any(hotkey.do == "activate" for hotkey in box.hotkeys)


def test_save_hotkeys_roundtrip(tmp_path):
    path = tmp_path / "tools.toml"
    path.write_text(
        '[[app]]\nname = "code"\n\n'
        '[[scenario]]\nname = "Работа"\n\n  [[scenario.steps]]\n  app = "code"\n\n'
        '[[hotkey]]\nkeys = "ctrl+alt+y"\ndo = "activate"\n',
        encoding="utf-8")
    from yuna2.config import Hotkey, save_hotkeys

    save_hotkeys([Hotkey(keys="ctrl+alt+s", do="stop", value=3)], path=path)
    box = load_tools(path)
    assert [h.keys for h in box.hotkeys] == ["ctrl+alt+s"]
    assert box.hotkeys[0].value == 3
    # Остальной файл не пострадал: приложение и сценарий со шагом на месте.
    assert [a.name for a in box.apps] == ["code"]
    assert box.scenarios[0].name == "Работа"
    assert box.scenarios[0].steps[0].app == "code"
    text = path.read_text(encoding="utf-8")
    assert "ctrl+alt+y" not in text
    assert sum(1 for line in text.splitlines() if line.strip() == "[[hotkey]]") == 1


def test_save_hotkeys_creates_file(tmp_path):
    from yuna2.config import Hotkey, save_hotkeys

    path = tmp_path / "tools.toml"
    save_hotkeys([Hotkey(keys="ctrl+alt+m", do="mute")], path=path)
    box = load_tools(path)
    assert [h.keys for h in box.hotkeys] == ["ctrl+alt+m"]


def test_audio_experience_defaults():
    settings = Settings()
    assert settings.audio.chime is True
    assert settings.audio.followup_turns == 2
    assert settings.audio.barge_in is True


def test_audio_experience_from_toml(tmp_path):
    path = tmp_path / "yuna.toml"
    path.write_text(
        "[audio]\nchime = false\nfollowup_turns = 5\nbarge_in = false\n",
        encoding="utf-8")
    settings = load_settings(path)
    assert settings.audio.chime is False
    assert settings.audio.followup_turns == 5
    assert settings.audio.barge_in is False


def test_resolve_absolute_path_untouched():
    settings = load_settings()
    absolute = Path("C:/somewhere/model").as_posix()
    assert settings.resolve(absolute) == Path(absolute)


def test_missing_file_returns_defaults(tmp_path):
    settings = load_settings(tmp_path / "нет-такого.toml")
    assert isinstance(settings, Settings)
    assert settings.models.fast == "qwen2.5:3b"


def test_settings_from_custom_toml(tmp_path):
    path = tmp_path / "yuna.toml"
    path.write_text(
        '[models]\nfast = "custom:1b"\nnum_thread = 3\n\n'
        '[behavior]\nactions_enabled = false\n',
        encoding="utf-8")
    settings = load_settings(path)
    assert settings.models.fast == "custom:1b"
    assert settings.models.num_thread == 3
    assert settings.behavior.actions_enabled is False


# ------------------------------------------------------------- _fill / _coerce

def test_fill_coerces_types():
    spec = cfg._fill(AppSpec, {"name": "x", "launch": 5,
                               "aliases": ("a", "b"), "process": 7})
    assert spec.name == "x"
    assert spec.launch == "5"
    assert spec.aliases == ["a", "b"]
    assert spec.process == "7"


def test_fill_bool_from_string():
    behavior = cfg._fill(cfg.BehaviorCfg, {"actions_enabled": "да",
                                           "dangerous_enabled": "нет"})
    assert behavior.actions_enabled is True
    assert behavior.dangerous_enabled is False


def test_fill_missing_required_raises():
    with pytest.raises(ValueError):
        cfg._fill(AppSpec, {"launch": "x"})


def test_fill_ignores_unknown_keys():
    spec = cfg._fill(AppSpec, {"name": "x", "что-то": 1})
    assert spec.name == "x"


def test_coerce_bad_number_falls_back():
    assert cfg._coerce("не число", 5) == 5
    assert cfg._coerce("7", 5) == 7


# --------------------------------------------------------------- tools.toml

def test_tools_load_apps_sites_binds():
    box = load_tools()
    names = {app.name for app in box.apps}
    assert {"browser", "notepad", "telegram", "explorer"} <= names
    assert any(site.name for site in box.sites)
    assert any(bind.do == "screenshot" for bind in box.binds)


def test_telegram_has_process():
    box = load_tools()
    telegram = next(app for app in box.apps if app.name == "telegram")
    assert telegram.process == "Telegram.exe"


def test_tools_missing_file_returns_empty(tmp_path):
    box = load_tools(tmp_path / "нет.toml")
    assert box.apps == [] and box.sites == [] and box.binds == []


def test_tools_custom_file(tmp_path):
    path = tmp_path / "tools.toml"
    path.write_text(
        '[[app]]\nname = "foo"\nlaunch = "foo"\naliases = ["фу"]\n\n'
        '[[bind]]\ntriggers = ["сделай"]\nrun = "echo"\ndanger = true\n',
        encoding="utf-8")
    box = load_tools(path)
    assert box.apps[0].name == "foo"
    assert box.binds[0].danger is True
    assert isinstance(box.binds[0], BindSpec)


# --------------------------------------------------------- personality.toml

def test_personality_has_system_prompt():
    person = load_personality()
    assert person.system.strip()
    assert person.extract.strip()


def test_personality_missing_file_defaults(tmp_path):
    person = load_personality(tmp_path / "нет.toml")
    assert person.system.strip()


# ------------------------------------------------------- инклюды и переменные

def test_include_merges_lists(tmp_path):
    (tmp_path / "extra.toml").write_text(
        '[[app]]\nname = "foo"\nlaunch = "foo"\n', encoding="utf-8")
    base = tmp_path / "tools.toml"
    base.write_text(
        'include = ["extra.toml"]\n\n[[app]]\nname = "bar"\nlaunch = "bar"\n',
        encoding="utf-8")
    box = load_tools(base)
    assert {app.name for app in box.apps} == {"foo", "bar"}


def test_include_glob(tmp_path):
    sub = tmp_path / "parts"
    sub.mkdir()
    (sub / "a.toml").write_text('[[site]]\nname = "a"\nurl = "https://a"\n',
                                encoding="utf-8")
    (sub / "b.toml").write_text('[[site]]\nname = "b"\nurl = "https://b"\n',
                                encoding="utf-8")
    base = tmp_path / "tools.toml"
    base.write_text('include = "parts/*.toml"\n', encoding="utf-8")
    box = load_tools(base)
    assert {site.name for site in box.sites} == {"a", "b"}


def test_include_missing_is_ignored(tmp_path):
    base = tmp_path / "tools.toml"
    base.write_text('include = ["нет-такого.toml"]\n\n'
                    '[[app]]\nname = "ok"\nlaunch = "ok"\n', encoding="utf-8")
    box = load_tools(base)
    assert [app.name for app in box.apps] == ["ok"]


def test_vars_substitution(tmp_path):
    path = tmp_path / "tools.toml"
    path.write_text(
        '[vars]\nbase = "C:/apps"\n\n'
        '[[app]]\nname = "x"\nlaunch = "path:${base}/x.exe"\n',
        encoding="utf-8")
    box = load_tools(path)
    assert box.apps[0].launch == "path:C:/apps/x.exe"


def test_include_cycle_is_safe(tmp_path):
    a = tmp_path / "a.toml"
    b = tmp_path / "b.toml"
    a.write_text('include = ["b.toml"]\n[[app]]\nname = "a"\nlaunch = "a"\n',
                 encoding="utf-8")
    b.write_text('include = ["a.toml"]\n[[app]]\nname = "b"\nlaunch = "b"\n',
                 encoding="utf-8")
    box = load_tools(a)
    assert {app.name for app in box.apps} == {"a", "b"}


# ------------------------------------------------------------- сценарии

def test_scenario_from_toml(tmp_path):
    path = tmp_path / "tools.toml"
    path.write_text(
        '[[scenario]]\nname = "Тест"\ntriggers = ["тест режим"]\nreply = "Готово."\n\n'
        '  [[scenario.steps]]\n  app = "code"\n\n'
        '  [[scenario.steps]]\n  do = "volume_up"\n  value = 10\n',
        encoding="utf-8")
    box = load_tools(path)
    scenario = box.scenarios[0]
    assert scenario.name == "Тест" and scenario.reply == "Готово."
    assert len(scenario.steps) == 2
    assert scenario.steps[0].app == "code"
    assert scenario.steps[1].do == "volume_up" and scenario.steps[1].value == 10


def test_bundled_scenarios_present():
    box = load_tools()
    names = {scenario.name for scenario in box.scenarios}
    assert {"Отдых", "Работа"} <= names
    for scenario in box.scenarios:
        assert scenario.triggers and scenario.steps


def test_device_arg_numeric_and_name():
    from yuna2.config import device_arg

    assert device_arg("default") is None
    assert device_arg("") is None
    assert device_arg("по умолчанию") is None
    assert device_arg("3") == 3          # индекс из TOML приходит строкой
    assert device_arg("микрофон USB") == "микрофон USB"
    assert device_arg(2) == 2


# ------------------------------------------------------------- валидация

def test_validate_defaults_is_clean():
    from yuna2.config import validate

    assert validate(Settings()) == []


def test_validate_warns_on_suspicious_values():
    from yuna2.config import validate

    settings = Settings()
    settings.hub.host = "0.0.0.0"
    settings.hub.port = 99999
    settings.stt.threshold = 5
    settings.models.router = "magic"
    settings.stt.engine = "whisper"
    settings.audio.max_sec = 0
    joined = " ".join(validate(settings))
    for needle in ("hub.host", "hub.port", "threshold", "router", "engine",
                   "max_sec"):
        assert needle in joined


def test_program_dir_env_override(monkeypatch, tmp_path):
    from yuna2 import config

    monkeypatch.setenv("YUNA_HOME", str(tmp_path))
    assert config._program_dir() == tmp_path.resolve()
