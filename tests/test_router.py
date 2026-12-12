"""Тесты роутера: фраза -> Intent, без вызова модели и без побочных эффектов."""

from __future__ import annotations

import pytest

from yuna2.config import Settings, load_tools
from yuna2.domain import Danger
from yuna2.router import Router
from yuna2.skills import SkillRegistry
from yuna2.tools import Tools


@pytest.fixture()
def router() -> Router:
    settings = Settings()
    box = load_tools()
    return Router(Tools(box, settings), SkillRegistry(settings))


# ------------------------------------------------------------------ приложения

@pytest.mark.parametrize("phrase,app", [
    ("открой браузер", "browser"),
    ("окрой бразуер", "browser"),
    ("запусти хром", "browser"),
    ("открой блокнот", "notepad"),
    ("запусти проводник", "explorer"),
    ("открой калькулятор", "calc"),
    ("открой вс код", "code"),
    ("открой диспетчер задач", "taskmgr"),
])
def test_open_app(router: Router, phrase: str, app: str):
    intent = router.parse(phrase)
    assert intent is not None
    assert intent.kind == "app" and intent.name == app
    assert intent.args["action"] == "open"


@pytest.mark.parametrize("phrase,app", [
    ("убей телеграм", "telegram"),
    ("убей телегу", "telegram"),
    ("телеграм убей", "telegram"),
    ("убей блокнот", "notepad"),
])
def test_close_app_with_ubey(router: Router, phrase: str, app: str):
    intent = router.parse(phrase)
    assert intent is not None
    assert intent.kind == "app" and intent.name == app
    assert intent.args["action"] == "close"


def test_unknown_phrase_returns_none(router: Router):
    assert router.parse("расскажи мне интересную историю") is None


@pytest.mark.parametrize("phrase", [
    "открой браузер", "окрой бразуер", "окрой браузер", "открой бразуер",
])
def test_open_is_never_confused_with_close(router: Router, phrase: str):
    """Регрессия: ASR-путаница «открой/окрой/крой» не должна закрывать."""
    intent = router.parse(phrase)
    assert intent is not None and intent.kind == "app"
    assert intent.args["action"] == "open"


def test_explicit_close_still_works(router: Router):
    intent = router.parse("закрой телеграм")
    assert intent is not None and intent.args["action"] == "close"


def test_empty_phrase_returns_none(router: Router):
    assert router.parse("") is None
    assert router.parse("   ") is None


# ---------------------------------------------------------------------- сайты

def test_open_site(router: Router):
    intent = router.parse("открой ютуб")
    assert intent is not None
    assert intent.kind == "site" and intent.name == "ютуб"


# --------------------------------------------------------------------- навыки

@pytest.mark.parametrize("phrase,skill", [
    ("сделай скриншот", "screenshot"),
    ("снимок экрана", "screenshot"),
    ("какая яркость", "brightness_get"),
    ("сколько оперативки", "sys_info"),
    ("который час", "time"),
    ("какой сегодня день", "date"),
    ("сверни окно", "window_minimize"),
    ("разверни окно", "window_maximize"),
])
def test_skill_phrases(router: Router, phrase: str, skill: str):
    intent = router.parse(phrase)
    assert intent is not None and intent.kind == "skill" and intent.name == skill


# ---------------------------------------------------------------------- бинды

def test_bind_screenshot_has_reply_or_none(router: Router):
    intent = router.parse("скриншот")
    assert intent is not None and intent.name == "screenshot"


def test_bind_lock(router: Router):
    intent = router.parse("заблокируй компьютер")
    assert intent is not None and intent.name == "lock"


def test_bind_run_with_danger():
    from yuna2.config import BindSpec, Settings, ToolBox
    box = ToolBox(binds=[BindSpec(triggers=["сделай уборку"], run="cleanmgr",
                                  danger=True)])
    r = Router(Tools(box, Settings()), SkillRegistry(Settings()))
    intent = r.parse("сделай уборку")
    assert intent is not None and intent.kind == "run"
    assert intent.danger is Danger.CONFIRM


# -------------------------------------------------------------- громкость/яркость

def test_volume_with_number(router: Router):
    intent = router.parse("тише на 20")
    assert intent is not None
    assert intent.name == "volume_down" and intent.args["value"] == 20


def test_volume_default_step(router: Router):
    intent = router.parse("громче")
    assert intent is not None
    assert intent.name == "volume_up" and intent.args["value"] == 5


def test_brightness_up_by_direction(router: Router):
    intent = router.parse("ярче")
    assert intent is not None and intent.name == "brightness_up"


def test_brightness_down_by_direction(router: Router):
    intent = router.parse("темнее")
    assert intent is not None and intent.name == "brightness_down"


def test_brightness_set_with_number(router: Router):
    intent = router.parse("яркость 40")
    assert intent is not None
    assert intent.name == "brightness_set" and intent.args["value"] == 40


def test_brightness_get_without_number(router: Router):
    intent = router.parse("какая яркость")
    assert intent is not None and intent.name == "brightness_get"


@pytest.mark.parametrize("phrase,skill", [
    ("прибавь яркость", "brightness_up"),
    ("убавь яркость", "brightness_down"),
])
def test_brightness_binds_not_hijacked(router: Router, phrase: str, skill: str):
    """Регрессия: «прибавь/убавь яркость» — это бинды, а не «показать яркость»."""
    intent = router.parse(phrase)
    assert intent is not None and intent.name == skill


# ------------------------------------------------------------------- сценарии

@pytest.mark.parametrize("phrase,scenario", [
    ("включи отдых", "Отдых"),
    ("режим работы", "Работа"),
    ("Юна, включи кино", "Кино"),
    ("пора спать", "Ночь"),
])
def test_scenario_phrases(router: Router, phrase: str, scenario: str):
    intent = router.parse(phrase)
    assert intent is not None
    assert intent.kind == "scenario" and intent.name == scenario
    assert intent.danger is Danger.SAFE


def test_scenario_free_speech_goes_to_llm(router: Router):
    assert router.parse("расскажи мне про работу") is None


# ---------------------------------------------------------------------- прочее

def test_actions_are_danger_safe_by_default(router: Router):
    intent = router.parse("сделай скриншот")
    assert intent is not None and intent.danger is Danger.SAFE
