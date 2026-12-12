"""Тесты клиента LLM (Ollama) на заглушке — без сети."""

from __future__ import annotations

import pytest

from yuna2.config import load_personality, load_settings
from yuna2.llm import LLM


class FakeClient:
    def __init__(self, chats=None, streams=None, embed_ok=True, list_ok=True,
                 strict_think=False):
        self.chats = list(chats or [])
        self.streams = list(streams or [])
        self.embed_ok = embed_ok
        self.list_ok = list_ok
        self.strict_think = strict_think
        self.chat_calls: list[dict] = []

    def chat(self, **kw):
        if self.strict_think and "think" in kw:
            raise TypeError("unexpected keyword 'think'")
        self.chat_calls.append(kw)
        if kw.get("stream"):
            return iter(self.streams.pop(0))
        return self.chats.pop(0)

    def list(self):
        if not self.list_ok:
            raise RuntimeError("сервер недоступен")
        return {}

    def embed(self, **kw):
        if not self.embed_ok:
            raise RuntimeError("нет embed")
        return {"embeddings": [[1.0, 0.0]]}

    def embeddings(self, **kw):
        return {"embedding": [0.0, 1.0]}


@pytest.fixture()
def llm() -> LLM:
    return LLM(load_settings(), load_personality())


def test_available_true(llm: LLM):
    llm._client = FakeClient()
    assert llm.available() is True


def test_available_false(llm: LLM):
    llm._client = FakeClient(list_ok=False)
    assert llm.available() is False


def test_options_contains_cpu_settings(llm: LLM):
    options = llm._options(123, temperature=0.0)
    assert options["num_thread"] >= 1
    assert options["num_gpu"] == 0
    assert options["num_predict"] == 123
    assert options["temperature"] == 0.0


def test_respond_simple(llm: LLM):
    llm._client = FakeClient([{"message": {"content": "привет"}}])
    assert llm.respond([{"role": "user", "content": "hi"}]) == "привет"


def test_respond_tool_round(llm: LLM):
    llm._client = FakeClient([
        {"message": {"content": "", "tool_calls": [
            {"function": {"name": "open_app", "arguments": {"name": "x"}}}]}},
        {"message": {"content": "Готово"}},
    ])
    calls = []
    result = llm.respond([{"role": "user", "content": "открой x"}],
                         tools=[{"type": "function"}],
                         tool_runner=lambda name, args: calls.append((name, args)) or "ok")
    assert result == "Готово"
    assert calls == [("open_app", {"name": "x"})]


def test_respond_tool_arguments_as_json_string(llm: LLM):
    llm._client = FakeClient([
        {"message": {"tool_calls": [
            {"function": {"name": "open_app", "arguments": '{"name": "y"}'}}]}},
        {"message": {"content": "ок"}},
    ])
    calls = []
    llm.respond([{"role": "user", "content": "x"}], tools=[{"type": "function"}],
                tool_runner=lambda name, args: calls.append(args) or "ok")
    assert calls == [{"name": "y"}]


def test_respond_limits_tool_rounds(llm: LLM):
    same = {"message": {"tool_calls": [
        {"function": {"name": "open_app", "arguments": {"name": "x"}}}]}}
    llm._client = FakeClient([same] * 6)
    calls = []
    llm.respond([{"role": "user", "content": "x"}], tools=[{"type": "function"}],
                tool_runner=lambda name, args: calls.append(name) or "ok")
    assert len(calls) == 4


def test_chat_without_think_support(llm: LLM):
    llm._client = FakeClient([{"message": {"content": "ок"}}], strict_think=True)
    assert llm.respond([{"role": "user", "content": "hi"}]) == "ок"


def test_embed_primary(llm: LLM):
    llm._client = FakeClient()
    assert llm.embed("текст") == [1.0, 0.0]


def test_embed_fallback(llm: LLM):
    llm._client = FakeClient(embed_ok=False)
    assert llm.embed("текст") == [0.0, 1.0]


def test_extract_facts(llm: LLM):
    llm._client = FakeClient([{"message": {
        "content": '{"facts": ["Любит кофе", "Живёт в Москве"]}'}}])
    assert llm.extract_facts("я люблю кофе", "ок") == ["Любит кофе", "Живёт в Москве"]


def test_extract_facts_bad_json(llm: LLM):
    llm._client = FakeClient([{"message": {"content": "не json"}}])
    assert llm.extract_facts("...", "ок") == []


def test_extract_facts_empty(llm: LLM):
    llm._client = FakeClient([{"message": {"content": '{"facts": []}'}}])
    assert llm.extract_facts("...", "ок") == []


def test_stream_yields_deltas(llm: LLM):
    llm._client = FakeClient(streams=[[
        {"message": {"content": "При"}},
        {"message": {"content": "вет"}},
    ]])
    assert "".join(llm.stream([{"role": "user", "content": "hi"}])) == "Привет"


def test_stream_executes_tools(llm: LLM):
    llm._client = FakeClient(streams=[
        [{"message": {"content": "",
                      "tool_calls": [{"function": {
                          "name": "open_app",
                          "arguments": {"name": "x"}}}]}}],
        [{"message": {"content": "Готово"}}],
    ])
    calls = []
    out = "".join(llm.stream(
        [{"role": "user", "content": "x"}], tools=[{"type": "function"}],
        tool_runner=lambda name, args: calls.append((name, args)) or "ok"))
    assert out == "Готово"
    assert calls == [("open_app", {"name": "x"})]


def test_stream_parses_json_string_arguments(llm: LLM):
    llm._client = FakeClient(streams=[
        [{"message": {"tool_calls": [{"function": {
            "name": "open_app", "arguments": '{"name": "y"}'}}]}}],
        [{"message": {"content": "ок"}}],
    ])
    calls = []
    list(llm.stream([{"role": "user", "content": "x"}],
                    tools=[{"type": "function"}],
                    tool_runner=lambda name, args: calls.append(args) or "ok"))
    assert calls == [{"name": "y"}]


def test_warmup_swallows_errors(llm: LLM):
    class Bad(FakeClient):
        def chat(self, **kw):
            raise RuntimeError("сервер спит")

    llm._client = Bad()
    llm.warmup()  # не должно бросать


def test_warmup_issues_tiny_request(llm: LLM):
    client = FakeClient([{"message": {"content": "ок"}}])
    llm._client = client
    llm.warmup()
    assert client.chat_calls and client.chat_calls[0]["options"]["num_predict"] == 1


def test_client_is_lazy_and_cached(llm: LLM):
    client = llm.client()
    assert client is not None
    assert llm.client() is client


def test_embed_both_fail_returns_empty(llm: LLM):
    class BadClient(FakeClient):
        def embeddings(self, **kw):
            raise RuntimeError("нет embeddings")

    llm._client = BadClient(embed_ok=False)
    assert llm.embed("x") == []
