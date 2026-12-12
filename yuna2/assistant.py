"""Оркестратор Юны: связывает вход (текст/голос) с действиями и моделью.

Порядок обработки одной реплики:

    1. Подтверждение опасного действия («да/нет»), если такое ждёт очереди.
    2. Явная просьба «запомни ...» / «забудь ...» / «что ты помнишь».
    3. Быстрый разбор `router` — приложения, сайты, бинды, навыки (без модели).
    4. Иначе — LLM с долговременной памятью и инструментами.

Если `router` распознал фразу, модель не вызывается: это и есть скорость.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

from . import runtime, textutil
from .audio import Audio
from .config import Personality, Settings, ToolBox
from .domain import Danger, Intent
from .hotkeys import HotkeyManager
from .llm import LLM
from .memory import Memory
from .router import Router
from .skills import SkillRegistry
from .stt import Stt
from .timing import Timing
from .tools import Tools
from .tts import Speaker, Tts, split_ready
from .wake import StopListener, WakeWord

log = logging.getLogger("yuna2")

_YES = ["да", "ага", "давай", "подтверждаю", "подтверждаю да", "ок", "окей",
        "хорошо", "верно", "точно", "yes"]
_NO = ["нет", "не надо", "не нужно", "отмена", "отмени", "стоп", "не", "no"]

# Инструменты, которые модель может звать при свободном ответе.
TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "open_app",
        "description": "Открыть приложение по имени.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Имя приложения"}},
            "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "close_app",
        "description": "Закрыть приложение по имени.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Имя приложения"}},
            "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "open_site",
        "description": "Открыть сайт по имени.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Название сайта"}},
            "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "do_skill",
        "description": "Выполнить системный навык (звук, яркость, скриншот и т.п.).",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Идентификатор навыка"},
            "value": {"type": "integer", "description": "Число, если нужно"}},
            "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "run_scenario",
        "description": "Включить сценарий (например, «Отдых», «Работа», «Кино»).",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Имя сценария"}},
            "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "remember",
        "description": "Сохранить факт о пользователе в долговременную память.",
        "parameters": {"type": "object", "properties": {
            "fact": {"type": "string", "description": "Короткий факт"}},
            "required": ["fact"]}}},
]


class Yuna:
    def __init__(self, settings: Settings, box: ToolBox, personality: Personality) -> None:
        self.settings = settings
        self.box = box
        self.personality = personality
        self.tools = Tools(box, settings)
        self.skills = SkillRegistry(settings)
        self.router = Router(self.tools, self.skills)
        self.llm = LLM(settings, personality)
        self.memory = Memory(settings.memory_path, llm=self.llm,
                             top_k=settings.memory.top_k,
                             max_items=settings.memory.max_items)
        self.stt = Stt(settings)
        self.tts = Tts(settings)
        self.audio = Audio(settings)
        self.wake = WakeWord(settings)
        self.history: list[dict] = []
        self._pending: Intent | None = None
        self._pending_at = 0.0           # когда задан вопрос «да/нет»
        self.bench = False               # печатать тайминги этапов (--bench)
        self.state = "idle"              # idle | listening | thinking | speaking
        self.last_timing = Timing()      # замер последней реплики
        self.last_was_streamed = False   # ответ шёл потоком (озвучен по ходу)
        # Синхронизация: голосовой цикл и веб-хаб могут звать handle() сразу.
        self._lock = threading.RLock()
        self._activate = threading.Event()    # хоткей «разбуди Юну»
        self._speech_stop = threading.Event()  # хоткей «прерви речь»
        self._quit = threading.Event()         # просьба остановить процесс
        self.hotkeys = HotkeyManager()
        home = Path.home()
        self._system_context = (
            f"- Пользователь: {home.name}\n"
            f"- Домашняя папка: {home}\n"
            f"- Рабочая папка Юны: {settings.work_path}\n")

    # ===================================================== основной обработчик

    def handle(self, text: str, timing: Timing | None = None, sink=None) -> str:
        """Обработать одну реплику.

        Если передан `timing`, этапы пишутся в него (сквозной замер всей фразы);
        иначе создаётся свой. При `bench=True` длительности уходят в лог.
        Если передан `sink`, свободный ответ модели отдаётся в него по
        предложениям по мере генерации (для потоковой озвучки).
        """
        text = (text or "").strip()
        if not text:
            return ""
        with self._lock:
            previous = self.state
            self.state = "thinking"
            try:
                owned = timing is None
                self.last_timing = timing or Timing()
                self.last_was_streamed = False
                try:
                    reply = self._dispatch(text, self.last_timing, sink)
                except Exception as exc:  # noqa: BLE001
                    # Сбой одной реплики (Ollama, устройство, инструмент) не
                    # должен ронять голосовой/текстовый цикл — отвечаем и живём.
                    log.exception("обработка реплики")
                    reply = f"Ой, не получилось обработать: {exc}"
                if self.bench and owned:
                    log.info("тайминги: %s", self.last_timing.line())
                return reply
            finally:
                self.state = previous if previous in ("listening", "speaking") else "idle"

    def _dispatch(self, text: str, timing: Timing, sink=None) -> str:
        # 1. Ответ на запрос подтверждения. Если вопрос провисел дольше
        # confirm_ttl_sec, он больше не «съедает» новую реплику.
        if self._pending is not None:
            ttl = int(getattr(self.settings.behavior, "confirm_ttl_sec", 0) or 0)
            expired = (ttl > 0 and self._pending_at > 0
                       and time.time() - self._pending_at > ttl)
            if expired:
                log.info("подтверждение устарело — сбрасываю")
                self._pending = None
            else:
                pending, self._pending = self._pending, None
                if textutil.matches_any(text, _YES):
                    return self._execute(pending)
                if textutil.matches_any(text, _NO):
                    return "Отменила."
                self._pending = pending  # не поняли ответ — спросим ещё раз
                return "Не поняла. Подтверди: да или нет?"

        # 2. Явные просьбы про память.
        reply = self._memory_command(text)
        if reply is not None:
            return reply

        # 3. Быстрый детерминированный разбор (гасится models.router = "off").
        if str(getattr(self.settings.models, "router", "heuristic")).strip().lower() != "off":
            with timing.stage("router"):
                intent = self.router.parse(text)
            if intent is not None:
                if not self.settings.behavior.actions_enabled:
                    return "Действия с компьютером выключены в настройках."
                if intent.danger is Danger.CONFIRM:
                    self._set_pending(intent)
                    return "Это опасное действие. Подтверди: да или нет?"
                with timing.stage("action"):
                    return self._execute(intent)

        # 4. Свободный ответ модели.
        return self._ask(text, timing, sink)

    def _set_pending(self, intent: Intent) -> None:
        """Запомнить опасное действие, ждущее подтверждения «да/нет»."""
        self._pending = intent
        self._pending_at = time.time()

    # ========================================================== выполнение

    def _execute(self, intent: Intent) -> str:
        if intent.kind == "app":
            app = self._find_app(intent.name)
            if app is None:
                return f"Не знаю приложение «{intent.name}»."
            if intent.args.get("action") == "close":
                return self.tools.close_app(app)
            return self.tools.launch_app(app)

        if intent.kind == "site":
            site = next((s for s in self.box.sites if s.name == intent.name), None)
            return self.tools.open_site(site) if site else f"Не знаю сайт «{intent.name}»."

        if intent.kind == "skill":
            result = self.skills.run(intent.name, intent.args)
            return intent.reply or result

        if intent.kind == "scenario":
            return self._run_scenario(self.tools.scenario_by_name(intent.name))

        if intent.kind == "run":
            if not self.settings.behavior.dangerous_enabled:
                return "Произвольные команды выключены (behavior.dangerous_enabled)."
            result = self.tools.run_shell(intent.run or "")
            return intent.reply or result

        if intent.kind == "memory_clear":
            return f"Очистила память ({self.memory.clear()} записей)."

        return "Не поняла, что сделать."

    def _find_app(self, name: str):
        for app in self.box.apps:
            if app.name == name or textutil.word_match(app.name, name):
                return app
        return None

    # ============================================== внешние команды (хаб/хоткеи)

    def activate(self) -> None:
        """Разбудить голосовой цикл — как будто услышали «Юна»."""
        self._activate.set()

    def request_quit(self) -> None:
        """Попросить процесс остановиться (кнопка в панели или хоткей)."""
        runtime.request_stop()
        self._quit.set()

    def stop_speech(self) -> None:
        """Прервать текущую речь Юны (аналог barge-in)."""
        self._speech_stop.set()

    def _should_stop(self) -> bool:
        """Просят остановиться: панель/хоткей или внешний `--stop`."""
        return self._quit.is_set() or runtime.stop_requested()

    def run_scenario(self, name: str) -> str:
        """Включить сценарий по имени (для хаба и горячих клавиш)."""
        return self._run_scenario(self.tools.scenario_by_name(name))

    def apply_hotkeys(self, hotkeys) -> None:
        """Применить новый набор горячих клавиш (из хаба).

        Если цикл клавиш уже работает, перерегистрируем его на месте; иначе
        просто запоминаем — подхватится при входе в голосовой режим.
        """
        self.box.hotkeys = list(hotkeys)
        if self.hotkeys.active:
            self.hotkeys.stop()
            self.hotkeys.start(self._hotkey_bindings())

    def _consume_activate(self) -> bool:
        """True (и сброс), если нажата клавиша «разбуди Юну»."""
        if self._activate.is_set():
            self._activate.clear()
            return True
        return False

    def _hotkey_action(self, action: str, value: int | None = None) -> None:
        """Выполнить действие горячей клавиши (в потоке хоткеев)."""
        key = (action or "").strip().lower()
        if key in ("activate", "разбуди", "слушай"):
            self.activate()
        elif key in ("stop", "стоп", "тише"):
            self.stop_speech()
        elif key in ("quit", "выход", "останови"):
            self.request_quit()
        elif self.skills.has(key):
            args = {} if value is None else {"value": value}
            log.info("хоткей %s: %s", key, self.skills.run(key, args))
        else:
            log.warning("хоткей: неизвестное действие %r", action)

    def _hotkey_bindings(self) -> list[tuple[str, Callable[[], None]]]:
        """Список (сочетание, callback) из [[hotkey]] в tools.toml."""
        bindings: list[tuple[str, Callable[[], None]]] = []
        for hotkey in self.box.hotkeys:
            if not hotkey.keys or not hotkey.do:
                continue
            bindings.append((
                hotkey.keys,
                lambda do=hotkey.do, val=hotkey.value: self._hotkey_action(do, val)))
        return bindings

    # ========================================================== сценарии

    # Ответы рутинных шагов, которые не стоят отдельной фразы.
    _STEP_QUIET = ("Открываю", "Запускаю", "Закрываю", "Сделала", "Переключила",
                   "Выключила", "Включила", "Остановила", "Яркость",
                   "Следующий", "Предыдущий", "Выполнила", "Готово")

    def _run_scenario(self, scenario) -> str:
        """Выполнить шаги сценария по очереди и вернуть одну фразу-ответ."""
        if scenario is None:
            return "Не знаю такого сценария."
        notes: list[str] = []
        for step in scenario.steps:
            result = self._run_step(step)
            if result:
                log.debug("сценарий %s: %s", scenario.name, result)
                if not result.startswith(self._STEP_QUIET):
                    notes.append(result)
        base = scenario.reply or f"Готово: {scenario.name}."
        return f"{base} {' '.join(notes)}".strip() if notes else base

    def _run_step(self, step) -> str:
        """Один шаг сценария: приложение, сайт, навык, команда или реплика."""
        result = ""
        if step.app:
            app = self.tools.app_by_name(step.app)
            result = self.tools.launch_app(app) if app else f"Не знаю приложение «{step.app}»."
        elif step.close:
            app = self.tools.app_by_name(step.close)
            result = self.tools.close_app(app) if app else f"Не знаю приложение «{step.close}»."
        elif step.site:
            site = self.tools.site_by_name(step.site)
            result = self.tools.open_site(site) if site else f"Не знаю сайт «{step.site}»."
        elif step.do:
            if not self.skills.has(step.do):
                result = f"Навыка «{step.do}» нет."
            else:
                args = {} if step.value is None else {"value": step.value}
                result = self.skills.run(step.do, args)
        elif step.run:
            if not self.settings.behavior.dangerous_enabled:
                result = "Команды в сценарии выключены (behavior.dangerous_enabled)."
            else:
                result = self.tools.run_shell(step.run)
        return step.reply or result

    # ============================================================ память

    def _memory_command(self, text: str) -> str | None:
        # Обращение и вежливые слова по краям («Юна, пожалуйста, …») не должны
        # мешать: команды памяти проверяем по очищенному тексту.
        value = textutil.clean(text)
        # Очистка всей памяти — только с подтверждением. Точное начало фразы,
        # иначе «почисти память» путается с «очисти память» (нечёткое сравнение).
        if textutil.starts_with_any(value, ["очисти память", "очисти всю память",
                                            "очистить память", "сотри всю память",
                                            "удали всю память", "сотри память",
                                            "забудь всё", "забудь все"]):
            self._set_pending(Intent("memory_clear"))
            return "Это удалит всю память. Подтверди: да или нет?"
        # Чистка по лимиту (вытесняем наименее важное/старое).
        if textutil.starts_with_any(value, ["почисти память", "сожми память",
                                            "уплотни память"]):
            removed = self.memory.prune()
            return (f"Почистила память: удалила {removed}."
                    if removed else "Память и так в пределах лимита.")
        # Удаление по номеру из списка «покажи память».
        if textutil.starts_with_any(value, ["удали факт", "удали запись",
                                            "удали из памяти", "удали пункт",
                                            "сотри факт", "сотри запись"]):
            number = textutil.first_int(value, -1)
            snapshot = self.memory.snapshot()
            if number < 1 or number > len(snapshot):
                return "Нет такого номера. Скажи «покажи память»."
            record_id = snapshot[number - 1].get("id")
            ok = record_id is not None and self.memory.remove_id(int(record_id))
            return "Удалила." if ok else "Не получилось удалить."
        # Нумерованный список памяти.
        if textutil.matches_any(value, ["покажи память", "список памяти",
                                        "что в памяти", "вся память"]):
            return self._memory_list()

        if textutil.starts_with_any(value, ["запомни", "запиши в память", "запомни что"]):
            fact = value
            for prefix in ("запомни что", "запомни", "запиши в память"):
                if fact.lower().startswith(prefix):
                    fact = fact[len(prefix):].strip()
                    break
            if not fact:
                return "Что именно запомнить?"
            self.memory.add(fact, importance=0.7)
            return "Запомнила."
        if textutil.starts_with_any(value, ["забудь", "забудь про"]):
            needle = value
            for prefix in ("забудь про", "забудь"):
                if needle.lower().startswith(prefix):
                    needle = needle[len(prefix):].strip()
                    break
            removed = self.memory.forget(needle)
            return f"Забыла ({removed})." if removed else "Не нашла такого в памяти."
        if textutil.matches_any(value, ["что ты помнишь", "что ты знаешь обо мне",
                                        "расскажи что помнишь"]):
            facts = self.memory.snapshot()
            if not facts:
                return "Пока ничего о тебе не запомнила."
            return "Помню: " + "; ".join(f["text"] for f in facts[:12]) + "."
        return None

    def _memory_list(self) -> str:
        snapshot = self.memory.snapshot()
        if not snapshot:
            return "Память пуста."
        lines = [f"{i}. {item['text']}" for i, item in enumerate(snapshot[:20], 1)]
        tail = "" if len(snapshot) <= 20 else f" …всего записей: {len(snapshot)}."
        return ("Память:\n" + "\n".join(lines) + tail
                + "\nУдалить запись: «удали факт 2».")

    # =============================================================== LLM

    def _expert_ready(self) -> bool:
        """Есть ли отдельная «экспертная» модель как запасная."""
        expert = (self.settings.models.expert or "").strip()
        return bool(expert) and expert != self.settings.models.fast

    def _ask(self, text: str, timing: Timing | None = None, sink=None) -> str:
        timing = timing or self.last_timing
        with timing.stage("check"):
            available = self.llm.available()
        if not available:
            return ("Не могу связаться с Ollama. Запусти её (ollama serve) "
                    "и проверь модель в config/yuna.toml.")

        with timing.stage("recall"):
            facts = self.memory.search(text)
        messages = [{"role": "system", "content": self._system_prompt()}]
        if facts:
            messages.append({"role": "system", "content":
                             "Что известно о пользователе:\n"
                             + "\n".join(f"- {fact}" for fact in facts)})
        messages += self.history[-self.settings.models.history_turns * 2:]
        messages.append({"role": "user", "content": text})

        if sink is not None and hasattr(self.llm, "stream"):
            answer = self._stream_answer(messages, timing, sink)
        else:
            with timing.stage("llm"):
                answer = self.llm.respond(messages, tools=TOOL_SCHEMAS,
                                          tool_runner=self._run_tool)
            if not (answer or "").strip() and self._expert_ready():
                log.info("быстрый ответ пуст — пробую модель %s",
                         self.settings.models.expert)
                with timing.stage("llm_expert"):
                    answer = self.llm.respond(
                        messages, tools=TOOL_SCHEMAS, tool_runner=self._run_tool,
                        model=self.settings.models.expert,
                        tokens=self.settings.models.max_tokens_expert,
                        think=self.settings.models.expert_think)
        answer = (answer or "").strip() or "(молчит)"
        self.history.append({"role": "user", "content": text})
        self.history.append({"role": "assistant", "content": answer})
        if self.settings.memory.async_extract:
            threading.Thread(target=self.memory.remember_turn,
                             args=(text, answer), daemon=True).start()
        return answer

    def _stream_answer(self, messages: list, timing: Timing, sink) -> str:
        """Ответ модели потоком: готовые предложения сразу уходят в `sink`."""
        self.last_was_streamed = True
        collected: list[str] = []
        buffer = ""
        with timing.stage("llm"):
            try:
                for delta in self.llm.stream(messages, tools=TOOL_SCHEMAS,
                                             tool_runner=self._run_tool):
                    collected.append(delta)
                    buffer += delta
                    ready, buffer = split_ready(buffer)
                    for sentence in ready:
                        sink(sentence)
            except Exception:  # noqa: BLE001
                log.exception("поток не удался — обычный ответ")
                if not collected:
                    self.last_was_streamed = False
                    answer = self.llm.respond(messages, tools=TOOL_SCHEMAS,
                                              tool_runner=self._run_tool)
                    if answer:
                        sink(answer)
                    return answer
        if buffer.strip():
            sink(buffer.strip())
        return "".join(collected)

    def _system_prompt(self) -> str:
        catalog = self.tools.catalog()
        skills = ", ".join(self.skills.names())
        return (self.personality.system.strip()
                + "\n\nЧто умеешь прямо сейчас:\n" + catalog
                + f"\nНавыки (do_skill): {skills}."
                + "\n\nКонтекст системы:\n" + self._system_context)

    def _run_tool(self, name: str, args: dict) -> str:
        """Выполнить инструмент, вызванный моделью. Возвращает текст-результат."""
        args = args or {}
        if name == "open_app":
            app = self.tools.resolve_app(str(args.get("name", "")))
            return self.tools.launch_app(app) if app else "Приложение не найдено."
        if name == "close_app":
            app = self.tools.resolve_app(str(args.get("name", "")))
            return self.tools.close_app(app) if app else "Приложение не найдено."
        if name == "open_site":
            site = self.tools.resolve_site(str(args.get("name", "")))
            return self.tools.open_site(site) if site else "Сайт не знаю."
        if name == "do_skill":
            skill = str(args.get("name", ""))
            if not self.skills.has(skill):
                return f"Навыка «{skill}» нет."
            payload = {k: v for k, v in args.items() if k != "name"}
            return self.skills.run(skill, payload)
        if name == "run_scenario":
            scenario = self.tools.scenario_by_name(str(args.get("name", "")))
            return self._run_scenario(scenario)
        if name == "remember":
            fact = str(args.get("fact", "")).strip()
            if fact:
                self.memory.add(fact, importance=0.7)
                return "Запомнила."
            return "Пустой факт."
        return f"Неизвестный инструмент: {name}"

    # ============================================================== запуск

    def warmup(self) -> None:
        self.stt.warmup()
        self.tts.warmup()
        if hasattr(self.llm, "warmup"):
            self.llm.warmup()

    def listen_once(self, timing: Timing | None = None) -> str:
        """Записать фразу и распознать её (для голосового режима)."""
        timing = timing or Timing()
        self.state = "listening"
        with timing.stage("record"):
            samples = self.audio.record()
        rate = int(self.settings.stt.sample_rate)
        if samples is None or samples.size < rate * 0.15:
            self.last_timing = timing
            self.state = "idle"
            return ""
        with timing.stage("stt"):
            text = self.stt.transcribe(samples)
        self.last_timing = timing
        return text

    def run_text(self) -> None:
        print(self._banner())
        while True:
            try:
                text = input("Ты: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if text.lower() in {"выход", "exit", "quit", "q"}:
                break
            reply = self.handle(text)
            if reply:
                print(f"Юна: {reply}")

    def run_voice(self, use_wake: bool) -> None:
        # Внятные сообщения вместо трейсбеков, если чего-то нет.
        if self.stt.engine is None:
            print("Нет движка распознавания речи: нужны sherpa-onnx + GigaAM "
                  "или Vosk с моделью в models/.")
            return
        if use_wake and not self.wake.available():
            print("Слово-активатор «Юна» недоступен без Vosk. "
                  "Запусти без него: python -m yuna2 --voice")
            return
        print(self._banner_voice(use_wake))
        chime_on = bool(getattr(self.settings.audio, "chime", True))
        followup = max(0, int(getattr(self.settings.audio, "followup_turns", 0)))
        limit = 1 + followup if use_wake else None
        errors = 0
        self.hotkeys.start(self._hotkey_bindings())
        try:
            while True:
                if self._should_stop():
                    print("\n⏹ Останавливаюсь по запросу.")
                    break
                self.state = "idle"
                wake_ms = 0.0
                if use_wake:
                    started = time.perf_counter()
                    try:
                        self.wake.wait(self._should_stop,
                                       self._consume_activate)
                    except KeyboardInterrupt:
                        print()
                        break
                    except Exception as exc:  # noqa: BLE001
                        errors += 1
                        log.exception("слово-активатор")
                        if errors >= 3:
                            print(f"Слово-активатор не работает ({exc}). Останавливаюсь.")
                            break
                        continue
                    wake_ms = (time.perf_counter() - started) * 1000.0
                    if self._should_stop():
                        break
                    if chime_on:
                        self.audio.chime("wake")
                    print("🎤 Слушаю...")
                # Окно продолжения диалога: несколько реплик без повторного «Юна».
                turns = 0
                while True:
                    if self._should_stop():
                        break
                    if use_wake and turns > 0 and chime_on:
                        self.audio.chime("listen")
                    timing = Timing()
                    if use_wake and turns == 0 and wake_ms:
                        timing.add("wake", wake_ms)
                    try:
                        text = self.listen_once(timing)
                    except KeyboardInterrupt:
                        print()
                        return
                    except Exception as exc:  # noqa: BLE001
                        errors += 1
                        log.exception("голосовой цикл")
                        if errors >= 3:
                            print(f"Не получается записывать с микрофона ({exc}). "
                                  "Останавливаюсь. Проверь устройства: python -m yuna2 --devices")
                            return
                        print(f"(сбой записи: {exc})")
                        break
                    errors = 0
                    if not text:
                        if use_wake:
                            break
                        print("(не расслышала)")
                        continue
                    print(f"Ты: {text}")
                    self._speak_reply(text, timing)
                    if self.bench:
                        log.info("тайминги: %s", timing.line())
                    turns += 1
                    if limit is not None and turns >= limit:
                        break
        finally:
            self.hotkeys.stop()

    def _speak_reply(self, text: str, timing: Timing) -> str:
        """Ответить вслух: потоковая озвучка + возможность перебить (barge-in)."""
        speaker = Speaker(self.tts).start()
        self._speech_stop.clear()
        self.state = "speaking"
        listener = None
        if bool(getattr(self.settings.audio, "barge_in", True)):
            listener = StopListener(self.settings).start()
        try:
            reply = self.handle(text, timing, sink=speaker.say)
            if reply and not self.last_was_streamed:
                speaker.say(reply)
            if reply:
                print(f"Юна: {reply}")
            self._drain_speech(speaker, listener)
        finally:
            if listener is not None:
                listener.cancel()
            with timing.stage("tts"):
                speaker.close()
            self.state = "idle"
        if listener is not None and listener.hit:
            print("⏹ Хорошо.")
            if bool(getattr(self.settings.audio, "chime", True)):
                self.audio.chime("off")
        if speaker.error is not None:
            log.exception("озвучка", exc_info=speaker.error)
            print(f"(не смогла озвучить: {speaker.error})")
        return reply

    def _drain_speech(self, speaker: Speaker, listener) -> None:
        """Ждать конца речи, оборвав её по barge-in или горячей клавише."""
        while speaker.busy:
            if listener is not None and listener.hit:
                speaker.stop()
                return
            if self._speech_stop.is_set():
                speaker.stop()
                return
            time.sleep(0.05)

    # ============================================================ баннеры

    def _banner(self) -> str:
        scenarios = (f", {len(self.box.scenarios)} сценариев"
                     if self.box.scenarios else "")
        return ("Юна (текстовый режим). Выход: «выход» или Ctrl+C.\n"
                f"STT: {self.stt.describe()}\n"
                f"Инструментов: {len(self.box.apps)} приложений, "
                f"{len(self.box.sites)} сайтов, {len(self.box.binds)} биндов"
                f"{scenarios}.")

    def _banner_voice(self, use_wake: bool) -> str:
        head = ("Юна слушает слово-активатор «Юна»." if use_wake
                else "Юна в голосовом режиме (без слова-активатора).")
        return f"{head} Ctrl+C — выход.\nSTT: {self.stt.describe()}"
