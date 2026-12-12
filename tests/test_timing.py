"""Тесты замеров времени по этапам."""

from __future__ import annotations

from yuna2.timing import Timing


def test_stage_records_mark():
    timing = Timing()
    with timing.stage("x"):
        pass
    assert timing.get("x") is not None
    assert timing.get("x") >= 0.0


def test_stage_records_even_on_error():
    timing = Timing()
    try:
        with timing.stage("boom"):
            raise ValueError("ой")
    except ValueError:
        pass
    assert timing.get("boom") is not None


def test_get_missing_is_none():
    assert Timing().get("нет-такого") is None


def test_marks_keep_order():
    timing = Timing()
    timing.add("a", 1.0)
    timing.add("b", 2.0)
    assert [name for name, _ in timing.marks] == ["a", "b"]


def test_get_returns_first_match():
    timing = Timing()
    timing.add("llm", 10.0)
    timing.add("llm", 20.0)
    assert timing.get("llm") == 10.0


def test_line_contains_names_and_total():
    timing = Timing()
    timing.add("stt", 340.0)
    line = timing.line()
    assert "stt=340ms" in line
    assert "всего=" in line


def test_total_ms_non_negative():
    assert Timing().total_ms >= 0.0
