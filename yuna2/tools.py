"""Реестр инструментов из tools.toml: приложения, сайты, «бинды».

Сопоставление фраз — через `textutil` (падежи, опечатки). Здесь же — запуск
и закрытие приложений, открытие сайтов и выполнение shell-команд из биндов.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import webbrowser
from pathlib import Path

from . import textutil
from .config import (AppSpec, BindSpec, Scenario, Settings, SiteSpec,
                     ToolBox)
from .sysops import CREATE_NO_WINDOW, run

log = logging.getLogger("yuna2")


class Tools:
    def __init__(self, box: ToolBox, settings: Settings) -> None:
        self.box = box
        self.settings = settings

    # ------------------------------------------------------ сопоставление

    def resolve_app(self, text: str) -> AppSpec | None:
        """Найти приложение по фразе (по самому длинному совпавшему алиасу)."""
        best: AppSpec | None = None
        best_len = 0
        for app in self.box.apps:
            for alias in (*app.aliases, app.name):
                if alias and textutil.contains_phrase(text, alias) and len(alias) > best_len:
                    best, best_len = app, len(alias)
        return best

    def resolve_site(self, text: str) -> SiteSpec | None:
        best: SiteSpec | None = None
        best_len = 0
        for site in self.box.sites:
            for alias in (*site.aliases, site.name):
                if alias and textutil.contains_phrase(text, alias) and len(alias) > best_len:
                    best, best_len = site, len(alias)
        return best

    def match_bind(self, text: str) -> BindSpec | None:
        for bind in self.box.binds:
            if textutil.matches_any(text, bind.triggers):
                return bind
        return None

    def resolve_scenario(self, text: str) -> Scenario | None:
        """Найти сценарий по фразе-триггеру (побеждает самый длинный триггер).

        Срабатывает, только если фраза почти целиком сводится к триггеру
        (не более двух «лишних» слов) — иначе свободная речь вроде «расскажи
        мне про работу» уходила бы в сценарий вместо модели.
        """
        words = textutil.tokens(text)
        best: Scenario | None = None
        best_len = 0
        for scenario in self.box.scenarios:
            for trigger in scenario.triggers:
                need = textutil.tokens(trigger)
                if not need or len(trigger) <= best_len:
                    continue
                if not textutil.contains_phrase(text, trigger):
                    continue
                if len(words) - len(need) > 2:
                    continue
                best, best_len = scenario, len(trigger)
        return best

    def scenario_by_name(self, name: str) -> Scenario | None:
        key = (name or "").strip().lower()
        if not key:
            return None
        for scenario in self.box.scenarios:
            if scenario.name.lower() == key or textutil.word_match(scenario.name, key):
                return scenario
        return None

    def app_by_name(self, name: str) -> AppSpec | None:
        """Найти приложение строго по имени или алиасу (для шагов сценария)."""
        key = (name or "").strip().lower()
        if not key:
            return None
        for app in self.box.apps:
            if app.name.lower() == key or key in [a.lower() for a in app.aliases]:
                return app
        for app in self.box.apps:
            if textutil.word_match(app.name, key):
                return app
        return None

    def site_by_name(self, name: str) -> SiteSpec | None:
        key = (name or "").strip().lower()
        if not key:
            return None
        for site in self.box.sites:
            if site.name.lower() == key or key in [a.lower() for a in site.aliases]:
                return site
        for site in self.box.sites:
            if textutil.word_match(site.name, key):
                return site
        return None

    # ---------------------------------------------------------- действия

    def launch_app(self, spec: AppSpec) -> str:
        launch = (spec.launch or "").strip()
        if not launch:
            return f"В tools.toml у «{spec.name}» не задан launch."
        if launch.startswith("uri:"):
            target = launch[4:].strip()
            try:
                if target.lower().startswith(("http://", "https://")):
                    webbrowser.open(target)
                else:
                    os.startfile(target)
                return f"Открываю «{spec.name}»."
            except Exception as exc:  # noqa: BLE001
                return f"Не смогла открыть «{spec.name}»: {exc}"
        if launch.startswith("shell:"):
            self.run_shell(launch[6:].strip())
            return f"Запускаю «{spec.name}»."
        if launch.startswith("path:"):
            target = os.path.expandvars(launch[5:].strip())
            if target and Path(target).exists():
                os.startfile(target)
                return f"Открываю «{spec.name}»."
            base = Path(target).name if target else ""
            found = (shutil.which(base) or shutil.which(base + ".exe")) if base else None
            if found:
                subprocess.Popen([found], creationflags=CREATE_NO_WINDOW)
                return f"Открываю «{spec.name}»."
            return (f"Не нашла, чем открыть «{spec.name}». "
                    "Проверь путь в config/tools.toml.")

        # Обычное имя программы: notepad, calc, code, explorer...
        found = shutil.which(launch) or shutil.which(launch + ".exe")
        try:
            if found:
                subprocess.Popen([found], creationflags=CREATE_NO_WINDOW)
            else:
                subprocess.Popen(["cmd", "/c", "start", "", launch],
                                 creationflags=CREATE_NO_WINDOW)
            return f"Открываю «{spec.name}»."
        except Exception as exc:  # noqa: BLE001
            return f"Не смогла открыть «{spec.name}»: {exc}"

    def open_site(self, spec: SiteSpec) -> str:
        try:
            webbrowser.open(spec.url)
            return f"Открываю {spec.name}."
        except Exception as exc:  # noqa: BLE001
            return f"Не смогла открыть {spec.name}: {exc}"

    def close_app(self, spec: AppSpec) -> str:
        process = spec.process or self._guess_process(spec)
        if not process:
            return (f"Не знаю, как закрыть «{spec.name}». "
                    "Допиши process = \"имя.exe\" в config/tools.toml.")
        out = run(["taskkill", "/IM", process, "/F"]).lower()
        if "not found" in out or "не найден" in out or "не удалось" in out:
            return f"{spec.name} не запущен (или уже закрыт)."
        return f"Закрываю {spec.name}."

    def run_shell(self, command: str) -> str:
        """Выполнить команду из бинда (bind.run).

        Произвольные команды гейтятся флагом behavior.dangerous_enabled —
        проверка стоит в `assistant._execute` перед вызовом.
        """
        command = (command or "").strip()
        if not command:
            return "Пустая команда."
        try:
            subprocess.Popen(command, shell=True, creationflags=CREATE_NO_WINDOW)
            return "Выполнила."
        except Exception as exc:  # noqa: BLE001
            return f"Не получилось выполнить: {exc}"

    @staticmethod
    def _guess_process(spec: AppSpec) -> str:
        launch = (spec.launch or "").strip()
        if launch.startswith("path:"):
            target = os.path.expandvars(launch[5:].strip())
            return Path(target).name
        if ":" not in launch and launch and not launch.startswith("uri"):
            return launch if launch.lower().endswith(".exe") else launch + ".exe"
        return ""

    # ----------------------------------------------------- подсказки для LLM

    def app_names(self) -> list[str]:
        return [app.name for app in self.box.apps]

    def catalog(self) -> str:
        """Короткий список того, что умеет Юна (для системного промпта)."""
        apps = ", ".join(app.name for app in self.box.apps) or "нет"
        binds = ", ".join(bind.triggers[0] for bind in self.box.binds if bind.triggers) or "нет"
        line = f"Приложения: {apps}. Готовые фразы: {binds}."
        if self.box.scenarios:
            names = ", ".join(s.name for s in self.box.scenarios)
            line += f" Сценарии (одной фразой): {names}."
        return line
