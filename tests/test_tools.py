"""Тесты реестра инструментов: сопоставление, запуск, закрытие, shell."""

from __future__ import annotations

import pytest

from yuna2 import tools as tools_mod
from yuna2.config import AppSpec, Settings, SiteSpec, ToolBox, load_tools
from yuna2.tools import Tools


@pytest.fixture()
def box() -> ToolBox:
    return load_tools()


@pytest.fixture()
def tools(box: ToolBox) -> Tools:
    return Tools(box, Settings())


# --------------------------------------------------------------- сопоставление

@pytest.mark.parametrize("phrase,expected", [
    ("открой блокнот", "notepad"),
    ("запусти хром", "browser"),
    ("открой телЕГУ", "telegram"),
    ("запусти вс код", "code"),
])
def test_resolve_app(tools: Tools, phrase: str, expected: str):
    app = tools.resolve_app(phrase)
    assert app is not None and app.name == expected


def test_resolve_app_longest_alias_wins(tools: Tools):
    # «командная строка» длиннее, чем «консоль» — но обе ведут в cmd.
    app = tools.resolve_app("открой командную строку")
    assert app is not None and app.name == "cmd"


def test_resolve_app_none(tools: Tools):
    assert tools.resolve_app("свари кофе") is None


def test_resolve_site(tools: Tools):
    site = tools.resolve_site("открой вконтакте")
    assert site is not None and site.name == "вк"


def test_match_bind(tools: Tools):
    bind = tools.match_bind("сделай скриншот")
    assert bind is not None and bind.do == "screenshot"


def test_match_bind_none(tools: Tools):
    assert tools.match_bind("просто поболтаем") is None


def test_app_names_and_catalog(tools: Tools):
    names = tools.app_names()
    assert "browser" in names
    catalog = tools.catalog()
    assert "browser" in catalog and "Приложения" in catalog


# ------------------------------------------------------------------- запуск

def test_launch_uri_https(tools: Tools, monkeypatch):
    opened = []
    monkeypatch.setattr(tools_mod.webbrowser, "open", lambda url: opened.append(url))
    spec = AppSpec(name="browser", launch="uri:https://ya.ru")
    assert tools.launch_app(spec) == "Открываю «browser»."
    assert opened == ["https://ya.ru"]


def test_launch_uri_scheme(tools: Tools, monkeypatch):
    started = []
    monkeypatch.setattr(tools_mod.os, "startfile", lambda target: started.append(target))
    spec = AppSpec(name="settings", launch="uri:ms-settings:")
    assert "settings" in tools.launch_app(spec)
    assert started == ["ms-settings:"]


def test_launch_path_existing(tools: Tools, monkeypatch, tmp_path):
    exe = tmp_path / "app.exe"
    exe.write_text("x")
    started = []
    monkeypatch.setattr(tools_mod.os, "startfile", lambda target: started.append(target))
    spec = AppSpec(name="app", launch=f"path:{exe}")
    assert "app" in tools.launch_app(spec)
    assert started == [str(exe)]


def test_launch_path_missing(tools: Tools, monkeypatch):
    monkeypatch.setattr(tools_mod.shutil, "which", lambda name: None)
    spec = AppSpec(name="ghost", launch="path:C:/нет/такого.exe")
    assert "Не нашла" in tools.launch_app(spec)


def test_launch_plain_program(tools: Tools, monkeypatch):
    launched = []
    monkeypatch.setattr(tools_mod.shutil, "which", lambda name: "C:/bin/notepad.exe")
    monkeypatch.setattr(tools_mod.subprocess, "Popen",
                        lambda cmd, **kw: launched.append(cmd))
    spec = AppSpec(name="notepad", launch="notepad")
    assert "notepad" in tools.launch_app(spec)
    assert launched == [["C:/bin/notepad.exe"]]


def test_launch_shell(tools: Tools, monkeypatch):
    launched = []
    monkeypatch.setattr(tools_mod.subprocess, "Popen",
                        lambda cmd, **kw: launched.append(cmd))
    spec = AppSpec(name="job", launch="shell:echo hi")
    assert "job" in tools.launch_app(spec)
    assert launched and launched[0] != []


def test_launch_empty(tools: Tools):
    assert "не задан launch" in tools.launch_app(AppSpec(name="x", launch=""))


# ------------------------------------------------------------------ закрытие

def test_close_app_with_process(tools: Tools, monkeypatch):
    monkeypatch.setattr(tools_mod, "run", lambda cmd, **kw: "SUCCESS")
    spec = AppSpec(name="telegram", process="Telegram.exe")
    assert "Закрываю telegram" in tools.close_app(spec)


def test_close_app_not_running(tools: Tools, monkeypatch):
    monkeypatch.setattr(tools_mod, "run", lambda cmd, **kw: "ERROR: not found")
    spec = AppSpec(name="telegram", process="Telegram.exe")
    assert "не запущен" in tools.close_app(spec)


def test_close_app_unknown_process(tools: Tools):
    spec = AppSpec(name="browser", launch="uri:https://ya.ru")
    assert "как закрыть" in tools.close_app(spec)


# --------------------------------------------------------------- guess_process

@pytest.mark.parametrize("launch,expected", [
    ("notepad", "notepad.exe"),
    ("path:C:/x/App.exe", "App.exe"),
    ("uri:https://ya.ru", ""),
    ("shell:echo hi", ""),
])
def test_guess_process(launch: str, expected: str):
    assert Tools._guess_process(AppSpec(name="x", launch=launch)) == expected


# ---------------------------------------------------------------------- shell

def test_run_shell(tools: Tools, monkeypatch):
    launched = []
    monkeypatch.setattr(tools_mod.subprocess, "Popen",
                        lambda cmd, **kw: launched.append(cmd))
    assert tools.run_shell("echo привет") == "Выполнила."
    assert launched == ["echo привет"]


def test_run_shell_empty(tools: Tools):
    assert tools.run_shell("   ") == "Пустая команда."


def test_open_site(tools: Tools, monkeypatch):
    opened = []
    monkeypatch.setattr(tools_mod.webbrowser, "open", lambda url: opened.append(url))
    assert "ютуб" in tools.open_site(SiteSpec(name="ютуб", url="https://youtube.com"))
    assert opened == ["https://youtube.com"]


def test_launch_plain_fallback_when_not_found(tools: Tools, monkeypatch):
    launched = []
    monkeypatch.setattr(tools_mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(tools_mod.subprocess, "Popen",
                        lambda cmd, **kw: launched.append(cmd))
    spec = AppSpec(name="foo", launch="foo")
    assert "foo" in tools.launch_app(spec)
    assert launched == [["cmd", "/c", "start", "", "foo"]]


def test_resolve_app_empty(tools: Tools):
    assert tools.resolve_app("") is None
    assert tools.resolve_site("") is None


# ------------------------------------------------------------- сценарии

def test_resolve_scenario(tools: Tools):
    scenario = tools.resolve_scenario("включи отдых")
    assert scenario is not None and scenario.name == "Отдых"


def test_resolve_scenario_rejects_free_speech(tools: Tools):
    # «работа» внутри длинной фразы — это болтовня, а не сценарий.
    assert tools.resolve_scenario("расскажи мне про работу") is None


def test_resolve_scenario_none(tools: Tools):
    assert tools.resolve_scenario("открой блокнот") is None
    assert tools.resolve_scenario("") is None


def test_scenario_by_name(tools: Tools):
    assert tools.scenario_by_name("Работа") is not None
    assert tools.scenario_by_name("нет такого") is None
    assert tools.scenario_by_name("") is None


def test_app_by_name(tools: Tools):
    assert tools.app_by_name("notepad") is not None
    assert tools.app_by_name("блокнот").name == "notepad"


def test_app_by_name_unknown(tools: Tools):
    assert tools.app_by_name("нет такого") is None
    assert tools.app_by_name("") is None


def test_site_by_name(tools: Tools):
    assert tools.site_by_name("ютуб") is not None
    assert tools.site_by_name("нет такого") is None


def test_catalog_mentions_scenarios(tools: Tools):
    assert "Сценарии" in tools.catalog()
