"""Разбор фраз без модели: превращаем текст в Intent или None.

Работает мгновенно и офлайн. Если фраза распознаётся — LLM не вызывается.
Логика сопоставления опирается на `textutil` (падежи, опечатки, порядок слов).

Важно про глаголы: основной путь — сначала найти ОБЪЕКТ (приложение/сайт),
и лишь потом решить «открыть» или «закрыть». Так «окрой бразуер» и «браузер
окрой» работают, даже если распознавание съело глагол. Для закрытия главный
глагол — «убей» (а не «закрой»: ASR часто слышит его как «крой»).
"""

from __future__ import annotations

from . import textutil
from .domain import Danger, Intent
from .skills import SkillRegistry
from .tools import Tools

# Глаголы открытия. «окрой», «запусти» и т.п. — варианты распознавания.
OPEN_VERBS = [
    "открой", "открыть", "открывай", "окрой", "открыв", "запусти",
    "запускай", "включи", "вруби", "старт", "загрузи", "включи ка",
]

# Глаголы закрытия. Основной — «убей» (см. tools.toml). Голое «крой» сюда НЕ
# входит: распознавание речи слышит «открой» как «окрой», а «крой» ложно
# совпадало с ним и переводило открытие в закрытие. «закрой/закрыть» от
# «открой/окрой» достаточно далеки и безопасны.
CLOSE_VERBS = [
    "убей", "убить", "убейте", "прибей", "завали", "выруби", "прикончи",
    "закрой", "закрыть", "закрывай",
]

# Готовые фразы для встроенных навыков (если нет подходящего бинда).
SKILL_PHRASES: list[tuple[list[str], str]] = [
    (["следующий трек", "переключи трек", "дальше трек"], "media_next"),
    (["предыдущий трек", "верни трек", "назад трек"], "media_prev"),
    (["пауза", "поставь на паузу", "сними с паузы"], "media_play"),
    (["продолжи музыку", "играй"], "media_play"),
    (["останови музыку", "стоп музыка"], "media_stop"),
    (["выключи звук", "мут", "без звука"], "mute"),
    (["включи звук", "верни звук"], "unmute"),
    (["скриншот", "снимок экрана"], "screenshot"),
    (["заблокируй компьютер", "заблокируй", "блокировка"], "lock"),
    (["сверни окно"], "window_minimize"),
    (["разверни окно"], "window_maximize"),
    (["убей окно", "закрой активное окно", "закрой окно"], "window_close"),
    (["сколько оперативки", "сколько памяти", "сколько озу"], "sys_info"),
    (["который час", "сколько времени", "сколько сейчас времени"], "time"),
    (["какой сегодня день", "какое число", "какая дата"], "date"),
    (["что в буфере", "что в буфере обмена"], "clipboard_get"),
    (["какая яркость", "сколько яркость"], "brightness_get"),
]


class Router:
    def __init__(self, tools: Tools, skills: SkillRegistry) -> None:
        self.tools = tools
        self.skills = skills

    # ------------------------------------------------------------------ API

    def parse(self, text: str) -> Intent | None:
        value = textutil.clean(text)
        if not value:
            return None

        # 1. Громкость/яркость с числом («тише на 20», «яркость 40»).
        numeric = self._numeric(value)
        if numeric is not None:
            return numeric

        # 2. Явные бинды из tools.toml.
        bind = self.tools.match_bind(value)
        if bind is not None:
            intent = self._from_bind(bind)
            if intent is not None:
                return intent

        # 3. Сценарии «одной фразой» (Отдых, Работа…). До приложений/сайтов,
        #    потому что их триггеры — точные фразы вроде «включи отдых».
        scenario = self.tools.resolve_scenario(value)
        if scenario is not None:
            danger = Danger.CONFIRM if scenario.danger else Danger.SAFE
            return Intent("scenario", scenario.name, danger=danger)

        # 4. Приложения: сначала объект, потом глагол.
        app = self.tools.resolve_app(value)
        if app is not None:
            action = "close" if self._has(value, CLOSE_VERBS) else "open"
            return Intent("app", app.name, {"action": action})

        # 5. Сайты.
        site = self.tools.resolve_site(value)
        if site is not None:
            return Intent("site", site.name)

        # 6. Встроенные фразы-навыки.
        for phrases, skill in SKILL_PHRASES:
            if textutil.matches_any(value, phrases):
                return Intent("skill", skill, danger=self.skills.danger_of(skill))

        return None

    # -------------------------------------------------------------- helpers

    @staticmethod
    def _has(value: str, phrases: list[str]) -> bool:
        return textutil.matches_any(value, phrases) is not None

    def _from_bind(self, bind) -> Intent | None:
        danger = Danger.CONFIRM if bind.danger else Danger.SAFE
        if bind.do and self.skills.has(bind.do):
            own = self.skills.danger_of(bind.do)
            danger = Danger.CONFIRM if bind.danger else own
            return Intent("skill", bind.do, reply=bind.reply or None, danger=danger)
        if bind.run:
            return Intent("run", run=bind.run, reply=bind.reply or None, danger=danger)
        return None

    def _numeric(self, value: str) -> Intent | None:
        louder = ["громче", "прибавь звук", "сделай громче", "громкость выше"]
        quieter = ["тише", "убавь звук", "сделай тише", "громкость ниже"]
        if self._has(value, louder):
            return Intent("skill", "volume_up", {"value": textutil.first_int(value, 5)})
        if self._has(value, quieter):
            return Intent("skill", "volume_down", {"value": textutil.first_int(value, 5)})
        # Яркость: направление — по словам «ярче/темнее»; иначе только явное число.
        # «прибавь/убавь яркость» — это бинды, их трогать не нужно (см. tools.toml).
        if self._has(value, ["ярче"]):
            return Intent("skill", "brightness_up", {"value": textutil.first_int(value, 10)})
        if self._has(value, ["темнее"]):
            return Intent("skill", "brightness_down", {"value": textutil.first_int(value, 10)})
        if "яркост" in value:
            number = textutil.first_int(value, -1)
            if number >= 0:
                return Intent("skill", "brightness_set", {"value": number})
        return None
