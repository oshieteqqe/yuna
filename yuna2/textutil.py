"""Текстовые утилиты: нормализация, основы слов и нечёткое сравнение.

Задача — узнавать фразы, несмотря на падежи, порядок слов и ошибки
распознавания речи. Всё чистыми эвристиками, без тяжёлых зависимостей.

Примеры, которые обязаны срабатывать как одно и то же:
    «открой браузер» ≈ «браузер открой» ≈ «окрой бразуер» ≈ «открывай браузер»
    «убей телеграм» ≈ «убей телегу» ≈ «телеграм убей»
"""

from __future__ import annotations

import difflib
import re

# Вежливые слова и обращения по краям фразы.
_FILLERS = (
    "юна", "юнна", "юной", "юну", "юно", "пожалуйста", "пожалуйсто",
    "плиз", "пж", "ну", "давай", "давайте", "мне", "ка", "будь добра",
)

_LEAD = re.compile(
    r"^(?:(?:" + "|".join(re.escape(w) for w in _FILLERS) + r")[\s,]+)+",
    re.I,
)
_TRAIL = re.compile(
    r"[\s,]*(?:" + "|".join(re.escape(w) for w in _FILLERS) + r")[!?.\s]*$",
    re.I,
)

# Русские падежные окончания — от длинных к коротким.
_SUFFIXES = (
    "ями", "ами", "ыми", "ими", "ого", "его", "ему", "ому", "ей", "ой",
    "ый", "ий", "ая", "яя", "ое", "ее", "ые", "ие", "ов", "ев", "ах", "ях",
    "ом", "ем", "ам", "ям", "ую", "юю", "ии", "ия", "ы", "и", "а", "я", "у",
    "ю", "е", "о", "ь",
)

_TOKEN = re.compile(r"[а-яёa-z0-9]+", re.I)


def normalize(text: str) -> str:
    """Нижний регистр, ё→е, без лишней пунктуации и пробелов."""
    value = (text or "").lower().replace("ё", "е")
    value = value.replace("«", " ").replace("»", " ").strip('"').strip()
    value = re.sub(r"[!?…,.;:]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def clean(text: str) -> str:
    """Убрать обращение «Юна» и вежливые слова по краям."""
    value = normalize(text)
    previous = None
    while previous != value:
        previous = value
        value = _LEAD.sub("", value).strip()
    value = _TRAIL.sub("", value).strip()
    return value.strip()


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(normalize(text))


def stem(word: str) -> str:
    """Очень грубая основа: «телегу» → «телег», «браузера» → «браузер»."""
    word = word.lower()
    for suffix in _SUFFIXES:
        if len(word) - len(suffix) >= 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def word_match(a: str, b: str) -> bool:
    """Похожи ли два слова (с учётом падежа и опечаток)."""
    a, b = a.lower(), b.lower()
    if a == b:
        return True
    if len(a) < 3 or len(b) < 3:
        return False
    if stem(a) == stem(b):
        return True
    # Одно — префикс другого (усечение при распознавании): «оператив» ~ «оперативки».
    shorter, longer = sorted((a, b), key=len)
    if longer.startswith(shorter) and len(shorter) >= 4:
        return True
    threshold = 0.80 if min(len(a), len(b)) >= 6 else 0.86
    return _ratio(a, b) >= threshold


def contains_phrase(haystack: str, phrase: str) -> bool:
    """Встречается ли фраза в тексте как связная последовательность слов."""
    hay = tokens(haystack)
    need = tokens(phrase)
    if not need:
        return False
    if len(need) > len(hay):
        # Однословная фраза может быть длиннее текста только при опечатке.
        return len(need) == 1 and any(word_match(token, need[0]) for token in hay)
    for start in range(len(hay) - len(need) + 1):
        window = hay[start:start + len(need)]
        if all(word_match(token, want) for token, want in zip(window, need)):
            return True
    return False


def matches_any(text: str, phrases: list[str]) -> str | None:
    """Вернуть первую фразу из списка, которая встречается в тексте."""
    for phrase in phrases:
        if phrase and contains_phrase(text, phrase):
            return phrase
    return None


def starts_with_any(text: str, phrases: list[str]) -> bool:
    """Начинается ли текст с одной из фраз (для команд-глаголов)."""
    value = normalize(text)
    for phrase in phrases:
        key = normalize(phrase)
        if value == key or value.startswith(key + " "):
            return True
    return False


def first_int(text: str, default: int) -> int:
    """Первое число в тексте (для «тише на 20», «яркость 40»)."""
    match = re.search(r"\d+", text or "")
    return int(match.group()) if match else default
