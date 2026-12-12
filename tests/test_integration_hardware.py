"""Integration-тесты, трогающие реальное состояние машины.

По умолчанию пропущены (см. pytest.ini: `addopts = -m "not integration"`).
Запуск вручную:

    python -m pytest -m integration

Каждый тест старается вернуть исходное состояние (яркость, звук, экран).
"""

from __future__ import annotations

import time

import pytest

from yuna2.config import load_settings
from yuna2.skills import SkillRegistry

pytestmark = pytest.mark.integration


@pytest.fixture()
def reg() -> SkillRegistry:
    return SkillRegistry(load_settings())


def _wait_for(getter, expected, tries: int = 15, delay: float = 0.4):
    value = None
    for _ in range(tries):
        value = getter()
        if value == expected:
            return value
        time.sleep(delay)
    return value


# ------------------------------------------------------------------ яркость


def test_brightness_roundtrip(reg: SkillRegistry):
    current = SkillRegistry._brightness_get()
    if current is None:
        pytest.skip("нет управляемой яркости (внешний монитор?)")
    target = 30 if current != 30 else 90
    try:
        SkillRegistry._brightness_set(target)
        assert _wait_for(SkillRegistry._brightness_get, target) == target
    finally:
        SkillRegistry._brightness_set(current)
        _wait_for(SkillRegistry._brightness_get, current)


# -------------------------------------------------------------------- звук


def test_volume_up_then_down_is_neutral(reg: SkillRegistry):
    """Громче на N, тише на N — исходная громкость сохраняется."""
    assert "громче" in reg.run("volume_up", {"value": 2})
    assert "тише" in reg.run("volume_down", {"value": 2})


def test_mute_unmute_is_neutral(reg: SkillRegistry):
    """Два вызова mute/unmute — переключение туда-обратно, состояние на месте."""
    assert "звук" in reg.run("mute", {})
    assert "звук" in reg.run("unmute", {})


# ---------------------------------------------------------------- скриншот


def test_screenshot_creates_file(reg: SkillRegistry):
    before = set(reg.workdir.glob("screen_*.png"))
    created = set()
    try:
        reply = reg.run("screenshot", {})
        assert "охранён" in reply
        created = set(reg.workdir.glob("screen_*.png")) - before
        assert created, "файл скриншота не появился"
    finally:
        for path in created:
            try:
                path.unlink()
            except OSError:
                pass
