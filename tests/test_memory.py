"""Тесты долговременной памяти (RAG) на заглушке эмбеддингов."""

from __future__ import annotations

import pytest

import yuna2.memory as memmod
from yuna2.memory import Memory, _word_keys


class FakeEmbedder:
    def __init__(self, vector=None):
        self.vector = vector if vector is not None else [1.0, 0.0]

    def embed(self, text: str):
        return list(self.vector)


@pytest.fixture()
def mem(tmp_path) -> Memory:
    return Memory(tmp_path / "memory.json", llm=FakeEmbedder(), top_k=5)


def test_add_and_persist(tmp_path):
    path = tmp_path / "memory.json"
    Memory(path, llm=FakeEmbedder()).add("люблю кофе", importance=0.6)
    assert path.exists()
    again = Memory(path, llm=FakeEmbedder())
    assert any(r["text"] == "люблю кофе" for r in again.records)


def test_add_empty_ignored(mem: Memory):
    mem.add("   ")
    assert mem.records == []


def test_add_dedupes(mem: Memory):
    mem.add("люблю кофе", importance=0.6)
    mem.add("Люблю кофе", importance=0.6)
    assert len(mem.records) == 1


def test_identity_gets_core_importance(mem: Memory):
    mem.add("Меня зовут Иван", importance=0.6)
    record = mem.records[0]
    assert record["importance"] >= 0.8


def test_search_returns_core(mem: Memory):
    mem.add("Меня зовут Иван", importance=0.6)
    assert mem.search("совсем посторонний вопрос") == ["Меня зовут Иван"]


def test_search_lexical(tmp_path):
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(vector=[]), top_k=5)
    memory.add("люблю кофе по утрам", importance=0.6)
    assert "люблю кофе по утрам" in memory.search("кофе")


def test_search_no_match(tmp_path):
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(vector=[]), top_k=5)
    memory.add("люблю кофе по утрам", importance=0.6)
    assert memory.search("прогноз погоды") == []


def test_forget(mem: Memory):
    mem.add("люблю кофе", importance=0.6)
    mem.add("живу в Москве", importance=0.6)
    assert mem.forget("кофе") == 1
    assert all("кофе" not in r["text"] for r in mem.records)


def test_forget_empty_needle(mem: Memory):
    mem.add("люблю кофе", importance=0.6)
    assert mem.forget("") == 0


def test_clear(mem: Memory):
    mem.add("раз", importance=0.6)
    mem.add("два", importance=0.6)
    assert mem.clear() == 2
    assert mem.records == []


def test_snapshot(mem: Memory):
    mem.add("люблю кофе", importance=0.6)
    snap = mem.snapshot()
    assert snap and snap[0]["text"] == "люблю кофе"


def test_max_records_cap(tmp_path):
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(), top_k=5, max_items=5)
    for i in range(8):
        memory.add(f"факт номер {i}", importance=0.6)
    assert len(memory.records) <= 5


def test_prune_keeps_most_important(tmp_path):
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(), top_k=5, max_items=100)
    for i in range(10):
        memory.add(f"важное {i}", importance=0.9)
    for i in range(10):
        memory.add(f"мелочь {i}", importance=0.1)
    removed = memory.prune(max_items=5)
    assert removed == 15
    assert memory.count() == 5
    assert all(r["text"].startswith("важное") for r in memory.records)


def test_prune_noop_when_under_limit(tmp_path):
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(), max_items=100)
    memory.add("один", importance=0.5)
    assert memory.prune() == 0


def test_remove_id(tmp_path):
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(), max_items=100)
    memory.add("факт A", importance=0.5)
    memory.add("факт B", importance=0.5)
    target = memory.snapshot()[0]["id"]
    assert memory.remove_id(target) is True
    assert memory.count() == 1
    assert memory.remove_id(9999) is False


def test_count(tmp_path):
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(), max_items=100)
    assert memory.count() == 0
    memory.add("один", importance=0.5)
    assert memory.count() == 1


def test_word_keys():
    assert _word_keys("Люблю кофе") == {"любл", "кофе"}
    assert _word_keys("") == set()


def test_remember_turn_extracts_and_stores(tmp_path):
    class ExtractingLLM:
        def embed(self, text):
            return [1.0, 0.0]

        def extract_facts(self, user_msg, assistant_msg):
            return ["факт один", "факт два"]

    memory = Memory(tmp_path / "m.json", llm=ExtractingLLM())
    memory.remember_turn("привет", "ок")
    texts = [r["text"] for r in memory.records]
    assert "факт один" in texts and "факт два" in texts


def test_search_query_embedding_cached(tmp_path):
    class CountingEmbedder:
        def __init__(self):
            self.calls = 0

        def embed(self, text):
            self.calls += 1
            return [1.0, 0.0]

    embedder = CountingEmbedder()
    memory = Memory(tmp_path / "m.json", llm=embedder, top_k=5)
    memory.add("люблю кофе", importance=0.6)  # 1-й вызов embed
    memory.search("кофе")                      # 2-й
    memory.search("кофе")                      # из кэша, без вызова
    assert embedder.calls == 2


def test_search_vector_similarity(tmp_path):
    # Лексического совпадения нет, но вектор близок — факт должен найтись.
    memory = Memory(tmp_path / "m.json", llm=FakeEmbedder(vector=[1.0, 0.0]), top_k=5)
    memory.add("совершенно нерелевантные слова", importance=0.6)
    assert "совершенно нерелевантные слова" in memory.search("абракадабра")
