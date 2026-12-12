"""Типы предметной области: намерение и уровень риска действия."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Danger(Enum):
    """Уровень риска: SAFE — сразу, CONFIRM — спросить «да/нет»."""

    SAFE = "safe"
    CONFIRM = "confirm"
    DANGEROUS = "dangerous"


@dataclass
class Intent:
    """Разобранное намерение пользователя.

    kind:
        "app"      — открыть/закрыть приложение (args: {"action": "open"|"close"});
        "site"     — открыть сайт;
        "skill"    — встроенный навык (name — id навыка);
        "scenario" — включить сценарий (name — имя сценария);
        "run"      — произвольная shell-команда.
    """

    kind: str
    name: str = ""
    args: dict = field(default_factory=dict)
    reply: str | None = None
    run: str | None = None
    danger: Danger = Danger.SAFE
