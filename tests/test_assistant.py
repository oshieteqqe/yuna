"""Тесты оркестратора: разбор, память, подтверждения, инструменты модели."""

from __future__ import annotations

import numpy as np
import pytest

from yuna2.config import AppSpec, SiteSpec
from yuna2.domain import Danger, Intent


# ------------------------------------------------------------- быстрый путь

def test_handle_empty(yuna):
    assert yuna.handle("") == ""
    assert yuna.handle("   ") == ""


def test_handle_skill_dispatch(yuna, monkeypatch):
    monkeypatch.setattr(yuna.skills, "run", lambda name, args: f"ran:{name}")
    assert yuna.handle("сделай скриншот") == "ran:screenshot"


def test_handle_app_open(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "launch_app", lambda spec: f"open:{spec.name}")
    assert yuna.handle("открой браузер") == "open:browser"


def test_handle_actions_disabled(yuna):
    yuna.settings.behavior.actions_enabled = False
    assert "выключены" in yuna.handle("сделай скриншот")


def test_handle_unknown_goes_to_llm(yuna):
    yuna.llm.reply = "Ответ модели!"
    assert yuna.handle("расскажи анекдот") == "Ответ модели!"


def test_handle_llm_unavailable(yuna):
    yuna.llm.available_flag = False
    assert yuna.handle("привет, как дела").startswith("Не могу связаться с Ollama")


def test_handle_survives_dispatch_error(yuna, monkeypatch):
    # Сбой одной реплики не должен ронять цикл: отвечаем и возвращаемся в idle.
    def boom(*args, **kwargs):
        raise RuntimeError("бум")

    monkeypatch.setattr(yuna, "_dispatch", boom)
    reply = yuna.handle("привет")
    assert "бум" in reply
    assert yuna.state == "idle"


# ------------------------------------------------------------------ память

def test_handle_memory_add(yuna):
    assert yuna.handle("запомни что я люблю кофе") == "Запомнила."
    assert yuna.memory.added == ["я люблю кофе"]


def test_handle_memory_add_empty(yuna):
    assert yuna.handle("запомни") == "Что именно запомнить?"
    assert yuna.memory.added == []


def test_handle_memory_forget(yuna):
    yuna.memory.removed = 2
    assert yuna.handle("забудь кофе") == "Забыла (2)."


def test_handle_memory_forget_nothing(yuna):
    yuna.memory.removed = 0
    assert "Не нашла" in yuna.handle("забудь кофе")


def test_handle_memory_recall(yuna):
    yuna.memory.snapshot_items = ["имя: Иван", "любит кофе"]
    assert yuna.handle("что ты помнишь") == "Помню: имя: Иван; любит кофе."


def test_handle_memory_recall_empty(yuna):
    assert "ничего" in yuna.handle("что ты помнишь").lower()


# ---------------------------------------------------------- подтверждения

def test_confirm_required_sets_pending(yuna, monkeypatch):
    intent = Intent("skill", "screenshot", danger=Danger.CONFIRM)
    monkeypatch.setattr(yuna.router, "parse", lambda text: intent)
    reply = yuna.handle("сделай что-то опасное")
    assert "Подтверди" in reply
    assert yuna._pending is intent


def test_confirm_yes_executes(yuna, monkeypatch):
    yuna._pending = Intent("skill", "screenshot")
    called = {}

    def fake_execute(intent):
        called["i"] = intent
        return "сделано"

    monkeypatch.setattr(yuna, "_execute", fake_execute)
    assert yuna.handle("да") == "сделано"
    assert called["i"].name == "screenshot"
    assert yuna._pending is None


def test_confirm_no_cancels(yuna, monkeypatch):
    yuna._pending = Intent("skill", "screenshot")
    monkeypatch.setattr(yuna, "_execute",
                        lambda intent: pytest.fail("не должно выполняться"))
    assert yuna.handle("нет") == "Отменила."
    assert yuna._pending is None


def test_confirm_unclear_keeps_pending(yuna):
    pending = Intent("skill", "screenshot")
    yuna._pending = pending
    assert "Не поняла" in yuna.handle("может быть")
    assert yuna._pending is pending


def test_confirm_expires_after_ttl(yuna):
    # Просроченный «да/нет» не должен съедать новую реплику.
    yuna.settings.behavior.confirm_ttl_sec = 30
    yuna._set_pending(Intent("skill", "screenshot"))
    yuna._pending_at -= 1000
    yuna.llm.reply = "ответ модели"
    assert yuna.handle("расскажи анекдот") == "ответ модели"
    assert yuna._pending is None


def test_confirm_within_ttl_executes(yuna, monkeypatch):
    yuna.settings.behavior.confirm_ttl_sec = 30
    yuna._set_pending(Intent("skill", "screenshot"))
    monkeypatch.setattr(yuna, "_execute", lambda intent: "готово")
    assert yuna.handle("да") == "готово"


def test_router_off_sends_to_model(yuna):
    yuna.settings.models.router = "off"
    yuna.llm.reply = "из модели"
    # Обычно «сделай скриншот» ловит быстрый разбор; при off — идёт к модели.
    assert yuna.handle("сделай скриншот") == "из модели"


def test_expert_fallback_when_fast_empty(yuna):
    class LLM:
        def __init__(self):
            self.models: list = []

        def available(self) -> bool:
            return True

        def respond(self, messages, tools=None, tool_runner=None,
                    model=None, tokens=None, think=None):
            self.models.append(model)
            return "" if model is None else "ответ эксперта"

    llm = LLM()
    yuna.llm = llm
    assert yuna.handle("расскажи что-нибудь") == "ответ эксперта"
    assert llm.models == [None, yuna.settings.models.expert]


# --------------------------------------------------------------- выполнение

def test_execute_run_gated(yuna):
    yuna.settings.behavior.dangerous_enabled = False
    assert "выключены" in yuna._execute(Intent("run", run="echo hi"))


def test_execute_run_allowed(yuna, monkeypatch):
    yuna.settings.behavior.dangerous_enabled = True
    monkeypatch.setattr(yuna.tools, "run_shell", lambda cmd: "ok")
    assert yuna._execute(Intent("run", run="echo hi")) == "ok"


def test_execute_app_close(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "close_app", lambda spec: f"closed:{spec.name}")
    assert yuna._execute(Intent("app", "browser", {"action": "close"})) == "closed:browser"


def test_execute_unknown_app(yuna):
    assert "Не знаю приложение" in yuna._execute(Intent("app", "нет-такого"))


def test_execute_site(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "open_site", lambda site: f"site:{site.name}")
    assert yuna._execute(Intent("site", "ютуб")) == "site:ютуб"


def test_execute_unknown_site(yuna):
    assert "Не знаю сайт" in yuna._execute(Intent("site", "нет-такого"))


# ----------------------------------------------------- инструменты модели

def test_tool_open_app(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "resolve_app", lambda text: AppSpec(name="x"))
    monkeypatch.setattr(yuna.tools, "launch_app", lambda spec: "opened")
    assert yuna._run_tool("open_app", {"name": "x"}) == "opened"


def test_tool_open_app_not_found(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "resolve_app", lambda text: None)
    assert "не найдено" in yuna._run_tool("open_app", {"name": "x"})


def test_tool_close_app(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "resolve_app", lambda text: AppSpec(name="x"))
    monkeypatch.setattr(yuna.tools, "close_app", lambda spec: "closed")
    assert yuna._run_tool("close_app", {"name": "x"}) == "closed"


def test_tool_open_site(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "resolve_site", lambda text: SiteSpec(name="s", url="u"))
    monkeypatch.setattr(yuna.tools, "open_site", lambda site: "site")
    assert yuna._run_tool("open_site", {"name": "s"}) == "site"


def test_tool_do_skill(yuna, monkeypatch):
    monkeypatch.setattr(yuna.skills, "run", lambda name, args: f"ran:{name}")
    assert yuna._run_tool("do_skill", {"name": "screenshot"}) == "ran:screenshot"


def test_tool_do_skill_unknown(yuna):
    assert "нет" in yuna._run_tool("do_skill", {"name": "нет-такого"})


def test_tool_remember(yuna):
    assert yuna._run_tool("remember", {"fact": "факт"}) == "Запомнила."
    assert yuna.memory.added == ["факт"]


def test_tool_unknown(yuna):
    assert "Неизвестный инструмент" in yuna._run_tool("nope", {})


# ------------------------------------------------------------------ прочее

def test_find_app(yuna):
    assert yuna._find_app("browser") is not None
    assert yuna._find_app("нет-такого") is None


def test_system_prompt_contains_catalog(yuna):
    prompt = yuna._system_prompt()
    assert "browser" in prompt
    assert "screenshot" in prompt


def test_listen_once(yuna, monkeypatch):
    monkeypatch.setattr(yuna.audio, "record",
                        lambda: np.ones(8000, dtype=np.float32))
    monkeypatch.setattr(yuna.stt, "transcribe", lambda samples: "тест")
    assert yuna.listen_once() == "тест"


def test_listen_once_too_short(yuna, monkeypatch):
    monkeypatch.setattr(yuna.audio, "record", lambda: np.zeros(10, dtype=np.float32))
    assert yuna.listen_once() == ""


def test_history_grows_after_answer(yuna):
    yuna.handle("расскажи анекдот")
    assert len(yuna.history) == 2
    assert yuna.history[0]["role"] == "user"
    assert yuna.history[1]["role"] == "assistant"


# ------------------------------------------------------------------ тайминги


def test_handle_records_llm_timing(yuna):
    yuna.handle("расскажи анекдот")
    assert yuna.last_timing.get("llm") is not None


def test_handle_records_router_timing(yuna):
    yuna.handle("сделай скриншот")
    assert yuna.last_timing.get("router") is not None


def test_handle_empty_keeps_timing_object(yuna):
    yuna.handle("")
    assert yuna.last_timing is not None


def test_listen_once_records_stt_timing(yuna, monkeypatch):
    monkeypatch.setattr(yuna.audio, "record",
                        lambda: np.ones(8000, dtype=np.float32))
    monkeypatch.setattr(yuna.stt, "transcribe", lambda samples: "тест")
    yuna.listen_once()
    assert yuna.last_timing.get("record") is not None
    assert yuna.last_timing.get("stt") is not None


def test_bench_logs_timing(yuna, caplog):
    import logging

    yuna.bench = True
    with caplog.at_level(logging.INFO, logger="yuna2"):
        yuna.handle("какой сегодня день")
    assert any("тайминги" in record.message for record in caplog.records)


def test_bench_off_stays_quiet(yuna, caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="yuna2"):
        yuna.handle("какой сегодня день")
    assert not any("тайминги" in record.message for record in caplog.records)


def test_run_voice_passes_timing_through(yuna, monkeypatch):
    seen = {}

    def listen(timing=None):
        seen["timing"] = timing
        raise KeyboardInterrupt

    monkeypatch.setattr(yuna, "listen_once", listen)
    monkeypatch.setattr(yuna.tts, "speak", lambda text: None)
    yuna.run_voice(use_wake=False)
    assert seen["timing"] is not None


# ------------------------------------------------------- потоковая озвучка


def test_handle_streams_sentences_to_sink(yuna):
    yuna.llm.reply = "Первое. Второе. Третье."
    got: list[str] = []
    reply = yuna.handle("расскажи что-нибудь", sink=got.append)
    assert reply == "Первое. Второе. Третье."
    assert got == ["Первое.", "Второе.", "Третье."]
    assert yuna.last_was_streamed is True


def test_handle_without_sink_does_not_stream(yuna):
    yuna.handle("расскажи что-нибудь")
    assert yuna.last_was_streamed is False


def test_handle_router_path_is_not_streamed(yuna):
    got: list[str] = []
    yuna.handle("какой сегодня день", sink=got.append)
    assert yuna.last_was_streamed is False
    assert got == []


def test_stream_falls_back_to_respond_on_error(yuna):
    yuna.llm.reply = "Целый ответ."
    yuna.llm.stream_raises = True
    got: list[str] = []
    reply = yuna.handle("расскажи", sink=got.append)
    assert reply == "Целый ответ."
    assert got == ["Целый ответ."]
    assert yuna.last_was_streamed is False


def test_run_voice_streams_llm_reply(yuna, monkeypatch):
    yuna.llm.reply = "Раз. Два."
    state = {"n": 0}

    def listen(timing=None):  # noqa: ARG001
        state["n"] += 1
        if state["n"] > 1:
            raise KeyboardInterrupt
        return "расскажи историю"

    spoken: list[str] = []
    monkeypatch.setattr(yuna, "listen_once", listen)
    monkeypatch.setattr(yuna.tts, "speak", lambda text: spoken.append(text))
    yuna.run_voice(use_wake=False)
    assert "Раз." in spoken and "Два." in spoken


def test_warmup_calls_components(yuna, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(yuna.stt, "warmup", lambda: calls.append("stt"))
    monkeypatch.setattr(yuna.tts, "warmup", lambda: calls.append("tts"))
    monkeypatch.setattr(yuna.llm, "warmup", lambda: calls.append("llm"))
    yuna.warmup()
    assert calls == ["stt", "tts", "llm"]


# ------------------------------------------------------------- память


def test_memory_list_command(yuna):
    yuna.memory.added = ["люблю кофе", "живу в Москве"]
    out = yuna.handle("покажи память")
    assert "Память:" in out
    assert "1. люблю кофе" in out and "2. живу в Москве" in out


def test_memory_list_empty(yuna):
    assert yuna.handle("покажи память") == "Память пуста."


def test_memory_delete_by_number(yuna):
    yuna.memory.added = ["первый", "второй", "третий"]
    assert yuna.handle("удали факт 2") == "Удалила."
    assert "второй" not in yuna.memory.added


def test_memory_delete_bad_number(yuna):
    assert "Нет такого номера" in yuna.handle("удали факт 99")


def test_memory_clear_requires_confirmation(yuna):
    yuna.memory.added = ["a", "b"]
    assert "подтверди" in yuna.handle("очисти память").lower()
    assert yuna.handle("да") == "Очистила память (2 записей)."
    assert yuna.memory.added == []


def test_memory_clear_cancelled(yuna):
    yuna.memory.added = ["a"]
    yuna.handle("очисти память")
    assert yuna.handle("нет") == "Отменила."
    assert yuna.memory.added == ["a"]


def test_memory_prune_command(yuna, monkeypatch):
    monkeypatch.setattr(yuna.memory, "prune", lambda max_items=None: 3)
    assert "3" in yuna.handle("почисти память")


def test_memory_add_with_wake_prefix(yuna):
    # «Юна, запомни …» — обращение не должно мешать команде.
    assert yuna.handle("Юна, запомни что я люблю кофе") == "Запомнила."
    assert yuna.memory.added == ["я люблю кофе"]


def test_memory_add_with_filler_prefix(yuna):
    assert yuna.handle("ну пожалуйста запомни что я люблю чай") == "Запомнила."
    assert yuna.memory.added == ["я люблю чай"]


def test_memory_clear_with_wake_prefix(yuna):
    yuna.memory.added = ["a"]
    assert "подтверди" in yuna.handle("Юна, очисти память").lower()
    assert yuna.handle("да") == "Очистила память (1 записей)."


# ------------------------------------------------------------- горячие клавиши


class _FakeSkills:
    def __init__(self) -> None:
        self.ran: list[tuple] = []

    def has(self, name: str) -> bool:
        return name == "mute"

    def run(self, name: str, args: dict | None = None) -> str:
        self.ran.append((name, args))
        return "ок"


def test_activate_and_consume(yuna):
    assert yuna._consume_activate() is False
    yuna.activate()
    assert yuna._consume_activate() is True
    assert yuna._consume_activate() is False


def test_stop_speech_sets_event(yuna):
    yuna.stop_speech()
    assert yuna._speech_stop.is_set()


def test_hotkey_action_special(yuna, monkeypatch):
    from yuna2 import runtime

    yuna._hotkey_action("activate")
    assert yuna._activate.is_set()
    yuna._hotkey_action("стоп")
    assert yuna._speech_stop.is_set()
    called = []
    monkeypatch.setattr(runtime, "request_stop", lambda: called.append(1))
    yuna._hotkey_action("quit")
    assert called == [1]
    assert yuna._quit.is_set()


def test_request_quit_sets_event(yuna, monkeypatch):
    from yuna2 import runtime

    monkeypatch.setattr(runtime, "request_stop", lambda: None)
    monkeypatch.setattr(runtime, "stop_requested", lambda: False)
    assert yuna._should_stop() is False
    yuna.request_quit()
    assert yuna._quit.is_set()
    assert yuna._should_stop() is True


def test_hotkey_action_skill(yuna):
    yuna.skills = _FakeSkills()
    yuna._hotkey_action("mute", 5)
    assert yuna.skills.ran == [("mute", {"value": 5})]


def test_hotkey_action_unknown_does_not_crash(yuna):
    yuna._hotkey_action("нет-такого-навыка")


def test_hotkey_bindings_skip_incomplete(yuna):
    from yuna2.config import Hotkey

    yuna.box.hotkeys = [Hotkey(keys="ctrl+alt+y", do="activate"),
                        Hotkey(keys="", do="activate"),
                        Hotkey(keys="ctrl+alt+s", do="stop")]
    bindings = yuna._hotkey_bindings()
    assert [combo for combo, _ in bindings] == ["ctrl+alt+y", "ctrl+alt+s"]
    bindings[0][1]()
    assert yuna._activate.is_set()


def test_apply_hotkeys_updates_box(yuna):
    from yuna2.config import Hotkey

    yuna.apply_hotkeys([Hotkey(keys="ctrl+alt+t", do="stop")])
    assert [h.keys for h in yuna.box.hotkeys] == ["ctrl+alt+t"]


def test_handle_resets_state_to_idle(yuna):
    yuna.handle("привет")
    assert yuna.state == "idle"


def test_run_voice_stops_on_quit_request(yuna, monkeypatch, capsys):
    from yuna2 import runtime

    monkeypatch.setattr(runtime, "request_stop", lambda: None)
    monkeypatch.setattr(runtime, "stop_requested", lambda: False)
    monkeypatch.setattr(yuna.hotkeys, "start", lambda *a, **k: None)
    monkeypatch.setattr(yuna.hotkeys, "stop", lambda: None)

    def listen(timing=None):  # noqa: ARG001
        yuna._quit.set()
        return ""

    monkeypatch.setattr(yuna, "listen_once", listen)
    yuna.run_voice(use_wake=False)
    assert "Останавливаюсь" in capsys.readouterr().out


def test_drain_speech_stops_on_hotkey(yuna):
    class FakeSpeaker:
        def __init__(self) -> None:
            self.stopped = False

        @property
        def busy(self) -> bool:
            return True

        def stop(self) -> None:
            self.stopped = True

    yuna.stop_speech()
    speaker = FakeSpeaker()
    yuna._drain_speech(speaker, None)
    assert speaker.stopped is True


# ------------------------------------------------------------- сценарии


def test_run_scenario_executes_steps(yuna, monkeypatch):
    from yuna2.config import Scenario, ScenarioStep

    launched, closed, sites, skills = [], [], [], []
    monkeypatch.setattr(yuna.tools, "app_by_name", lambda name: name)
    monkeypatch.setattr(yuna.tools, "launch_app",
                        lambda spec: launched.append(spec) or f"Открываю «{spec}».")
    monkeypatch.setattr(yuna.tools, "close_app",
                        lambda spec: closed.append(spec) or f"Закрываю {spec}.")
    monkeypatch.setattr(yuna.tools, "site_by_name", lambda name: name)
    monkeypatch.setattr(yuna.tools, "open_site",
                        lambda spec: sites.append(spec) or f"Открываю {spec}.")
    monkeypatch.setattr(yuna.skills, "has", lambda name: True)
    monkeypatch.setattr(yuna.skills, "run",
                        lambda name, args: skills.append((name, args)) or "Сделала.")

    scenario = Scenario(name="Тест", reply="Готово!", steps=[
        ScenarioStep(app="code"),
        ScenarioStep(close="telegram"),
        ScenarioStep(site="ютуб"),
        ScenarioStep(do="volume_up", value=10),
    ])
    assert yuna._run_scenario(scenario) == "Готово!"
    assert launched == ["code"]
    assert closed == ["telegram"]
    assert sites == ["ютуб"]
    assert skills == [("volume_up", {"value": 10})]


def test_run_scenario_unknown(yuna):
    assert "Не знаю" in yuna._run_scenario(None)


def test_run_scenario_default_reply_and_error_note(yuna, monkeypatch):
    from yuna2.config import Scenario, ScenarioStep

    monkeypatch.setattr(yuna.tools, "app_by_name", lambda name: name)
    monkeypatch.setattr(yuna.tools, "launch_app", lambda spec: "Открываю «x».")
    monkeypatch.setattr(yuna.tools, "close_app", lambda spec: f"{spec} не запущен.")

    scenario = Scenario(name="Работа", steps=[
        ScenarioStep(app="code"), ScenarioStep(close="telegram")])
    reply = yuna._run_scenario(scenario)
    assert reply.startswith("Готово: Работа.")
    assert "не запущен" in reply  # сбой шага не молчит


def test_run_step_reply_overrides_action(yuna, monkeypatch):
    from yuna2.config import ScenarioStep

    monkeypatch.setattr(yuna.tools, "app_by_name", lambda name: name)
    monkeypatch.setattr(yuna.tools, "launch_app", lambda spec: "Открываю.")
    assert yuna._run_step(ScenarioStep(app="code", reply="Своё")) == "Своё"


def test_run_step_unknown_skill(yuna):
    from yuna2.config import ScenarioStep

    assert "нет" in yuna._run_step(ScenarioStep(do="нет_такого_навыка"))


def test_run_step_run_disabled_by_default(yuna):
    from yuna2.config import ScenarioStep

    yuna.settings.behavior.dangerous_enabled = False
    assert "выключены" in yuna._run_step(ScenarioStep(run="calc"))


def test_dispatch_runs_scenario(yuna, monkeypatch):
    from yuna2.config import Scenario

    monkeypatch.setattr(yuna.tools, "scenario_by_name",
                        lambda name: Scenario(name=name, reply="Погнали!"))
    assert yuna.handle("включи отдых") == "Погнали!"


def test_dispatch_scenario_requires_confirmation(yuna, monkeypatch):
    from yuna2.config import Scenario

    scenario = Scenario(name="Опасный", danger=True, reply="Сделано")
    monkeypatch.setattr(yuna.tools, "resolve_scenario", lambda text: scenario)
    monkeypatch.setattr(yuna.tools, "scenario_by_name", lambda name: scenario)
    assert "опасн" in yuna.handle("опасный режим").lower()
    assert yuna.handle("да") == "Сделано"


def test_run_tool_scenario(yuna, monkeypatch):
    monkeypatch.setattr(yuna.tools, "scenario_by_name", lambda name: None)
    assert "Не знаю" in yuna._run_tool("run_scenario", {"name": "xxx"})


# ------------------------------------------- окно продолжения и barge-in


def test_run_voice_continuation_window(yuna, monkeypatch):
    yuna.settings.audio.followup_turns = 2
    wake_calls: list[int] = []
    monkeypatch.setattr(yuna.wake, "wait", lambda stop=None, trigger=None: wake_calls.append(1))

    replies = iter(["раз", "два", "три"])

    def listen(timing=None):  # noqa: ARG001
        try:
            return next(replies)
        except StopIteration:
            raise KeyboardInterrupt

    spoken: list[str] = []
    monkeypatch.setattr(yuna, "listen_once", listen)
    monkeypatch.setattr(yuna.tts, "speak", lambda text: spoken.append(text))
    yuna.run_voice(use_wake=True)
    assert len(spoken) == 3
    assert wake_calls == [1, 1]  # одно «Юна» на окно из трёх реплик


def test_run_voice_followup_zero_needs_wake_each_time(yuna, monkeypatch):
    yuna.settings.audio.followup_turns = 0
    wake_calls: list[int] = []
    monkeypatch.setattr(yuna.wake, "wait", lambda stop=None, trigger=None: wake_calls.append(1))

    replies = iter(["раз", "два"])

    def listen(timing=None):  # noqa: ARG001
        try:
            return next(replies)
        except StopIteration:
            raise KeyboardInterrupt

    spoken: list[str] = []
    monkeypatch.setattr(yuna, "listen_once", listen)
    monkeypatch.setattr(yuna.tts, "speak", lambda text: spoken.append(text))
    yuna.run_voice(use_wake=True)
    assert len(spoken) == 2
    assert len(wake_calls) == 3  # активация перед каждой репликой и в конце


def test_run_voice_chimes_on_wake(yuna, monkeypatch):
    yuna.settings.audio.chime = True
    yuna.settings.audio.followup_turns = 0
    chimes: list[str] = []
    monkeypatch.setattr(yuna.audio, "chime",
                        lambda kind="wake": chimes.append(kind))
    monkeypatch.setattr(yuna.wake, "wait", lambda stop=None, trigger=None: None)

    replies = iter(["привет"])

    def listen(timing=None):  # noqa: ARG001
        try:
            return next(replies)
        except StopIteration:
            raise KeyboardInterrupt

    monkeypatch.setattr(yuna, "listen_once", listen)
    monkeypatch.setattr(yuna.tts, "speak", lambda text: None)
    yuna.run_voice(use_wake=True)
    assert "wake" in chimes


def test_drain_speech_stops_on_hit(yuna):
    class FakeSpeaker:
        def __init__(self) -> None:
            self.stopped = False

        @property
        def busy(self) -> bool:
            return True

        def stop(self) -> None:
            self.stopped = True

    class FakeListener:
        hit = "хватит"

    speaker = FakeSpeaker()
    yuna._drain_speech(speaker, FakeListener())
    assert speaker.stopped is True


def test_drain_speech_waits_without_hit(yuna):
    sequence = iter([True, False])

    class FakeSpeaker:
        @property
        def busy(self) -> bool:
            return next(sequence, False)

        def stop(self) -> None:
            pytest.fail("stop не должен вызываться")

    class FakeListener:
        hit = None

    yuna._drain_speech(FakeSpeaker(), FakeListener())


def test_barge_in_stops_speech_and_reports(yuna, monkeypatch, capsys):
    yuna.settings.audio.barge_in = True
    cancelled = {}

    class FakeSpeaker:
        def __init__(self, tts) -> None:
            self.tts = tts
            self.error = None
            self.said: list[str] = []
            self._stopped = False

        def start(self):
            return self

        def say(self, text):
            self.said.append(text)

        @property
        def busy(self) -> bool:
            return not self._stopped

        def stop(self):
            self._stopped = True

        def wait(self):
            pass

        def close(self):
            pass

    class FakeListener:
        def __init__(self, settings) -> None:
            self.hit = None

        def start(self):
            self.hit = "хватит"
            return self

        def cancel(self):
            cancelled["yes"] = True

    monkeypatch.setattr("yuna2.assistant.Speaker", FakeSpeaker)
    monkeypatch.setattr("yuna2.assistant.StopListener", FakeListener)
    yuna.llm.reply = "Первое. Второе."

    replies = iter(["расскажи историю"])

    def listen(timing=None):  # noqa: ARG001
        try:
            return next(replies)
        except StopIteration:
            raise KeyboardInterrupt

    monkeypatch.setattr(yuna, "listen_once", listen)
    yuna.run_voice(use_wake=False)
    assert "Хорошо" in capsys.readouterr().out
    assert cancelled.get("yes") is True


# ------------------------------------------------- деградация без железа


class _StubStt:
    engine = None

    def describe(self) -> str:
        return "движок: НЕ найден"

    def warmup(self) -> None:
        pass


def test_run_voice_exits_without_stt_engine(yuna, monkeypatch, capsys):
    yuna.stt = _StubStt()
    yuna.run_voice(use_wake=False)
    assert "Нет движка распознавания" in capsys.readouterr().out


def test_run_voice_exits_without_wake(yuna, monkeypatch, capsys):
    monkeypatch.setattr(yuna.wake, "available", lambda: False)
    yuna.run_voice(use_wake=True)
    assert "Слово-активатор" in capsys.readouterr().out


def test_run_voice_stops_after_repeated_record_errors(yuna, monkeypatch, capsys):
    def boom(timing=None):  # noqa: ARG001
        raise RuntimeError("нет устройства")

    monkeypatch.setattr(yuna, "listen_once", boom)
    yuna.run_voice(use_wake=False)
    assert "Не получается записывать" in capsys.readouterr().out


def test_run_voice_survives_tts_error(yuna, monkeypatch, capsys):
    state = {"n": 0}

    def listen(timing=None):  # noqa: ARG001
        state["n"] += 1
        if state["n"] == 1:
            return "какой сегодня день"
        raise KeyboardInterrupt

    def bad_speak(text):
        raise RuntimeError("голос сломался")

    monkeypatch.setattr(yuna, "listen_once", listen)
    monkeypatch.setattr(yuna.tts, "speak", bad_speak)
    yuna.run_voice(use_wake=False)
    assert "не смогла озвучить" in capsys.readouterr().out


def test_ask_includes_memory_facts(yuna):
    yuna.memory.results = ["Пользователя зовут Иван"]
    yuna.handle("как меня зовут")
    sent = yuna.llm.calls[0]
    assert any("Иван" in message["content"] for message in sent)


def test_run_text_exits_on_command(yuna, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "выход")
    yuna.run_text()  # не должно зависнуть


def test_run_text_one_turn(yuna, monkeypatch, capsys):
    replies = iter(["какой сегодня день", "выход"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    yuna.run_text()
    assert "года" in capsys.readouterr().out


def test_run_voice_loop_speaks_and_exits(yuna, monkeypatch):
    spoken = []
    state = {"n": 0}

    def listen(timing=None):  # noqa: ARG001
        state["n"] += 1
        if state["n"] > 1:
            raise KeyboardInterrupt
        return "какой сегодня день"

    monkeypatch.setattr(yuna, "listen_once", listen)
    monkeypatch.setattr(yuna.tts, "speak", lambda text: spoken.append(text))
    yuna.run_voice(use_wake=False)
    assert spoken and "года" in spoken[0]
