"""Тесты типов предметной области."""

from __future__ import annotations

from yuna2.domain import Danger, Intent


def test_danger_values():
    assert Danger.SAFE.value == "safe"
    assert Danger.CONFIRM.value == "confirm"
    assert Danger.DANGEROUS.value == "dangerous"


def test_intent_defaults():
    intent = Intent("app")
    assert intent.args == {}
    assert intent.reply is None
    assert intent.run is None
    assert intent.danger is Danger.SAFE


def test_intent_fields():
    intent = Intent("skill", "screenshot", {"value": 1}, danger=Danger.CONFIRM)
    assert intent.kind == "skill"
    assert intent.name == "screenshot"
    assert intent.args == {"value": 1}
    assert intent.danger is Danger.CONFIRM
