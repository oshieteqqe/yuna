"""Фаззинг роутера под «плохое» распознавание речи.

Идея: классификация не должна «переворачиваться» и не должна теряться от
безобидных искажений — регистра, вежливых слов, лишних пробелов, пунктуации.
Всё детерминированно: без случайности, чтобы падение воспроизводилось.
"""

from __future__ import annotations

import pytest

from yuna2.config import Settings, load_tools
from yuna2.router import Router
from yuna2.skills import SkillRegistry
from yuna2.tools import Tools


@pytest.fixture()
def router() -> Router:
    settings = Settings()
    return Router(Tools(load_tools(), settings), SkillRegistry(settings))


OPEN_CASES = [
    ("открой браузер", "browser"),
    ("запусти хром", "browser"),
    ("открой блокнот", "notepad"),
    ("запусти проводник", "explorer"),
    ("открой калькулятор", "calc"),
    ("открой вс код", "code"),
    ("открой диспетчер задач", "taskmgr"),
]

CLOSE_CASES = [
    ("убей телеграм", "telegram"),
    ("убей блокнот", "notepad"),
    ("закрой браузер", "browser"),
]


def distortions(phrase: str) -> list[str]:
    """Безобидные искажения, которые не должны менять смысл."""
    return [
        phrase,
        phrase.upper(),
        phrase.capitalize(),
        f"юна {phrase}",
        f"юна, {phrase}",
        f"{phrase} пожалуйста",
        f"{phrase}, пожалуйста",
        f"ну {phrase}",
        f"пожалуйста {phrase}",
        f"{phrase}!",
        f"{phrase}.",
        f"{phrase}??",
        phrase.replace(" ", "  "),
        f"  {phrase}  ",
    ]


@pytest.mark.parametrize("phrase,app", OPEN_CASES)
def test_open_survives_distortions(router: Router, phrase: str, app: str):
    failures = []
    for variant in distortions(phrase):
        intent = router.parse(variant)
        if intent is None or intent.kind != "app" or intent.name != app \
                or intent.args.get("action") != "open":
            failures.append((variant, intent))
    assert not failures, f"открытие «{phrase}» сломалось: {failures}"


@pytest.mark.parametrize("phrase,app", CLOSE_CASES)
def test_close_survives_distortions(router: Router, phrase: str, app: str):
    failures = []
    for variant in distortions(phrase):
        intent = router.parse(variant)
        if intent is None or intent.kind != "app" or intent.name != app \
                or intent.args.get("action") != "close":
            failures.append((variant, intent))
    assert not failures, f"закрытие «{phrase}» сломалось: {failures}"


def test_open_never_becomes_close(router: Router):
    """Ключевая регрессия: искажения открытия не переворачивают его в закрытие."""
    for phrase, _app in OPEN_CASES:
        for variant in distortions(phrase):
            intent = router.parse(variant)
            if intent is not None and intent.kind == "app":
                assert intent.args.get("action") != "close", variant


def test_object_without_verb_defaults_to_open(router: Router):
    """Если ASR съел глагол — приложение всё равно открывается."""
    for name, app in [("браузер", "browser"), ("блокнот", "notepad"),
                      ("калькулятор", "calc")]:
        intent = router.parse(name)
        assert intent is not None and intent.kind == "app" and intent.name == app
        assert intent.args["action"] == "open"


def test_parse_is_deterministic(router: Router):
    for phrase, _app in OPEN_CASES + CLOSE_CASES:
        first = router.parse(phrase)
        second = router.parse(phrase)
        assert first == second


def test_noise_only_returns_none(router: Router):
    for noise in ["", "   ", "эээ ну как бы", "...", "!?!?"]:
        assert router.parse(noise) is None
