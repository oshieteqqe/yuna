"""Тесты текстовых утилит: падежи, опечатки, лишние слова, числа."""

from __future__ import annotations

import pytest

from yuna2 import textutil


# --------------------------------------------------------------- normalize

def test_normalize_strips_case_and_yo():
    assert textutil.normalize("ОткрОй Ёлку!") == "открой елку"


def test_normalize_removes_quotes_and_punctuation():
    assert textutil.normalize("«Привет»? ... да!!!") == "привет да"


def test_normalize_collapses_spaces():
    assert textutil.normalize("a   b\t c") == "a b c"


def test_normalize_empty():
    assert textutil.normalize("") == ""
    assert textutil.normalize(None) == ""


# ------------------------------------------------------------------- clean

@pytest.mark.parametrize("raw,expected", [
    ("Юна, открой блокнот, пожалуйста", "открой блокнот"),
    ("юна открой браузер", "открой браузер"),
    ("ну давай скриншот", "скриншот"),
    ("открой телеграм юна", "открой телеграм"),
])
def test_clean_removes_wake_word_and_politeness(raw, expected):
    assert textutil.clean(raw) == expected


# ------------------------------------------------------------------- stem

@pytest.mark.parametrize("a,b", [
    ("телегу", "телега"),
    ("браузера", "браузер"),
    ("блокноте", "блокнот"),
])
def test_stem_collapses_cases(a, b):
    assert textutil.stem(a) == textutil.stem(b)


def test_stem_keeps_short_words():
    assert textutil.stem("дом") == "дом"


# -------------------------------------------------------------- word_match

@pytest.mark.parametrize("a,b", [
    ("браузер", "браузера"),
    ("телеграм", "телеграмм"),
    ("телега", "телеге"),
    ("скриншот", "скриншоты"),
])
def test_word_match_true(a, b):
    assert textutil.word_match(a, b)


@pytest.mark.parametrize("a,b", [
    ("браузер", "телеграм"),
    ("дом", "док"),
    ("код", "кот"),
])
def test_word_match_false(a, b):
    assert not textutil.word_match(a, b)


def test_word_match_short_words_not_typo_merged():
    # Слишком короткие слова не склеиваем, иначе ложные срабатывания.
    assert not textutil.word_match("он", "она")
    assert not textutil.word_match("да", "до")


def test_word_match_prefix_truncation():
    assert textutil.word_match("оператив", "оперативки")


# ----------------------------------------------------------- contains_phrase

def test_contains_phrase_inflected():
    assert textutil.contains_phrase("открой телегу", "телега")
    assert textutil.contains_phrase("браузер открой", "браузер")


def test_contains_phrase_typo():
    # «бразуер» — типичная ошибка распознавания.
    assert textutil.contains_phrase("окрой бразуер", "браузер")


def test_contains_phrase_single_word_across_whole_text():
    assert textutil.contains_phrase("сделай скриншот сейчас", "скриншот")
    assert not textutil.contains_phrase("сними экран", "скриншот")


# ---------------------------------------------------------------- matches_any

def test_matches_any_returns_phrase():
    got = textutil.matches_any("сделай пожалуйста скриншот",
                               ["скриншот", "снимок экрана"])
    assert got == "скриншот"


def test_matches_any_none():
    assert textutil.matches_any("привет как дела", ["скриншот"]) is None


def test_matches_any_ignores_empty_entries():
    assert textutil.matches_any("привет", ["", None, "привет"]) == "привет"


# ----------------------------------------------------------- starts_with_any

def test_starts_with_any():
    assert textutil.starts_with_any("запомни что я люблю кофе",
                                    ["запомни", "запиши"])
    assert not textutil.starts_with_any("а запомни кофе", ["запомни"])


def test_starts_with_any_exact():
    assert textutil.starts_with_any("запомни", ["запомни"])


# ---------------------------------------------------------------- first_int

@pytest.mark.parametrize("text,default,expected", [
    ("тише на 20", 7, 20),
    ("громче", 5, 5),
    ("яркость 40 сколько-то", 7, 40),
    ("без чисел", 7, 7),
])
def test_first_int(text, default, expected):
    assert textutil.first_int(text, default) == expected


def test_first_int_empty():
    assert textutil.first_int("", 1) == 1
