"""Общие фикстуры и заглушки для тестов.

Заглушки заменяют сетевую модель (Ollama), память и озвучку, чтобы тесты были
быстрыми и не зависели от интернета, микрофона и колонок.
"""

from __future__ import annotations

import pytest

from yuna2.assistant import Yuna
from yuna2.config import load_personality, load_settings, load_tools


class FakeLLM:
    """Мини-замена Ollama: всегда отвечает заранее заданной строкой."""

    def __init__(self, reply: str = "Ответ модели", available: bool = True,
                 facts: list[str] | None = None, stream_raises: bool = False) -> None:
        self.reply = reply
        self.available_flag = available
        self.facts = facts or []
        self.calls: list[list] = []
        self.stream_raises = stream_raises
        self.stream_calls = 0
        self.last_model = None

    def available(self) -> bool:
        return self.available_flag

    def respond(self, messages, tools=None, tool_runner=None,
                model=None, tokens=None, think=None) -> str:
        self.calls.append(messages)
        self.last_model = model
        return self.reply

    def stream(self, messages, tools=None, tool_runner=None,
               model=None, tokens=None):
        self.calls.append(messages)
        self.stream_calls += 1
        if self.stream_raises:
            raise RuntimeError("поток сломан")
        text = self.reply
        for index in range(0, len(text), 3):
            yield text[index:index + 3]

    def warmup(self) -> None:
        pass

    def embed(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3]

    def extract_facts(self, user_msg: str, assistant_msg: str) -> list[str]:
        return list(self.facts)

    def client(self):
        return None


class FakeMemory:
    """Мини-замена RAG-памяти: хранит строки в списке."""

    def __init__(self, results: list[str] | None = None, removed: int = 0) -> None:
        self.added: list[str] = []
        self.results = results or []
        self.removed = removed
        self.snapshot_items: list[str] = []

    def add(self, text: str, importance: float = 0.6) -> None:
        self.added.append(text)

    def search(self, query: str, top_k: int | None = None) -> list[str]:
        return list(self.results)

    def snapshot(self) -> list[dict]:
        items = self.snapshot_items or self.added
        return [{"id": i, "text": t, "importance": 0.9} for i, t in enumerate(items)]

    def forget(self, needle: str) -> int:
        return self.removed

    def remember_turn(self, user_msg: str, assistant_msg: str) -> None:
        pass

    def remove_id(self, record_id: int) -> bool:
        if 0 <= int(record_id) < len(self.added):
            del self.added[int(record_id)]
            return True
        return False

    def prune(self, max_items: int | None = None) -> int:
        return 0

    def count(self) -> int:
        return len(self.added)

    def clear(self) -> int:
        count = len(self.added)
        self.added = []
        return count


@pytest.fixture(autouse=True)
def _no_stop_marker():
    """Не даём тестам увидеть чужой файл-остановку в data/run."""
    from yuna2 import runtime

    runtime.clear_stop()
    yield
    runtime.clear_stop()


@pytest.fixture()
def settings():
    cfg = load_settings()
    cfg.memory.async_extract = False
    cfg.behavior.actions_enabled = True
    cfg.behavior.dangerous_enabled = False
    # Тесты не должны пищать и лезть в микрофон.
    cfg.audio.chime = False
    cfg.audio.barge_in = False
    return cfg


@pytest.fixture()
def yuna(monkeypatch, settings):
    """Готовая Юна с заглушками вместо модели и памяти."""
    y = Yuna(settings, load_tools(), load_personality())
    y.llm = FakeLLM()
    y.memory = FakeMemory()
    y.box.hotkeys = []  # тесты не регистрируют настоящие глобальные клавиши
    return y
