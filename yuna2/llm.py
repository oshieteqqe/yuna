"""Обёртка над Ollama: чат, инструменты (tool-calling), эмбеддинги.

Клиент создаётся лениво. Все обращения проходят через `ollama` (пакет).
Модель «не думает» по умолчанию (`think=False`) — на CPU это критично.
"""

from __future__ import annotations

import json
import logging

from .config import Personality, Settings

log = logging.getLogger("yuna2")

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {"type": "string"}}},
    "required": ["facts"],
}


class LLM:
    def __init__(self, settings: Settings, personality: Personality) -> None:
        self.settings = settings
        self.personality = personality
        self._client = None

    # --------------------------------------------------------------- клиент

    def client(self):
        if self._client is None:
            import ollama

            self._client = ollama.Client(host=self.settings.models.host)
        return self._client

    def available(self) -> bool:
        try:
            self.client().list()
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("Ollama недоступен: %s", exc)
            return False

    def _options(self, tokens: int, temperature: float | None = None) -> dict:
        m = self.settings.models
        return {
            "temperature": m.temperature if temperature is None else temperature,
            "num_ctx": 2048,
            "num_thread": m.num_thread,
            "num_gpu": m.num_gpu,
            "num_predict": tokens,
        }

    def _chat(self, *, model: str, messages: list, tools=None,
              fmt=None, options=None, think: bool | None = None,
              stream: bool = False):
        """Вызвать chat, аккуратно обращаясь с параметром think."""
        kwargs = dict(model=model, messages=messages, options=options,
                      keep_alive=self.settings.models.keep_alive)
        if stream:
            kwargs["stream"] = True
        if tools:
            kwargs["tools"] = tools
        if fmt:
            kwargs["format"] = fmt
        if think is not None:
            kwargs["think"] = think
        try:
            return self.client().chat(**kwargs)
        except TypeError:
            # Старая версия клиента без think.
            kwargs.pop("think", None)
            return self.client().chat(**kwargs)

    # ---------------------------------------------------------------- чат

    def respond(self, messages: list, tools=None, tool_runner=None,
                model: str | None = None, tokens: int | None = None,
                think: bool | None = None) -> str:
        """Ответ модели с возможным вызовом инструментов (несколько раундов)."""
        m = self.settings.models
        model = model or m.fast
        tokens = tokens or m.max_tokens_fast
        use_think = m.fast_think if think is None else think
        rounds = 0
        while True:
            response = self._chat(
                model=model, messages=messages, tools=tools,
                options=self._options(tokens), think=use_think)
            message = response.get("message") or {}
            calls = message.get("tool_calls") or []
            if calls and tool_runner is not None and rounds < 4:
                messages.append(message)
                for call in calls:
                    function = call.get("function", {}) or {}
                    name = function.get("name", "")
                    args = function.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    result = tool_runner(name, args)
                    messages.append({"role": "tool", "tool_name": name,
                                     "content": str(result)})
                rounds += 1
                continue
            return (message.get("content") or "").strip()

    def stream(self, messages: list, tools=None, tool_runner=None,
               model: str | None = None, tokens: int | None = None):
        """Генератор дельт ответа (как `respond`, но по мере генерации токенов).

        Позволяет начинать озвучку, пока модель ещё дописывает. Инструменты
        поддерживаются: пока модель их не позвала, отдаём текст как есть.
        """
        m = self.settings.models
        model = model or m.fast
        tokens = tokens or m.max_tokens_fast
        rounds = 0
        while True:
            kwargs = dict(model=model, messages=messages, tools=tools,
                          options=self._options(tokens), think=m.fast_think,
                          stream=True)
            content, calls = "", []
            for chunk in self._chat(**kwargs):
                message = chunk.get("message") or {}
                delta = message.get("content") or ""
                if delta:
                    content += delta
                    yield delta
                if message.get("tool_calls"):
                    calls.extend(message["tool_calls"])
            if calls and tool_runner is not None and rounds < 4:
                messages.append({"role": "assistant", "content": content,
                                 "tool_calls": calls})
                for call in calls:
                    function = call.get("function", {}) or {}
                    name = function.get("name", "")
                    args = function.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    result = tool_runner(name, args)
                    messages.append({"role": "tool", "tool_name": name,
                                     "content": str(result)})
                rounds += 1
                continue
            return

    def warmup(self) -> None:
        """Один крошечный запрос, чтобы модель оказалась в памяти Ollama."""
        try:
            self._chat(model=self.settings.models.fast,
                       messages=[{"role": "user", "content": "привет"}],
                       options=self._options(1, temperature=0.0),
                       think=self.settings.models.fast_think)
        except Exception as exc:  # noqa: BLE001
            log.warning("прогрев LLM: %s", exc)

    # ---------------------------------------------------------- эмбеддинги

    def embed(self, text: str) -> list[float]:
        model = self.settings.models.embed
        try:
            response = self.client().embed(model=model, input=text)
            embeddings = response.get("embeddings") or []
            if embeddings:
                return list(embeddings[0])
        except Exception:  # noqa: BLE001
            pass
        try:
            response = self.client().embeddings(model=model, prompt=text)
            embedding = response.get("embedding", [])
            return list(embedding) if embedding else []
        except Exception as exc:  # noqa: BLE001
            log.warning("embed: %s", exc)
            return []

    # ----------------------------------------------------- извлечение фактов

    def extract_facts(self, user_msg: str, assistant_msg: str) -> list[str]:
        user_msg = (user_msg or "").strip()[:2000]
        prompt = (self.personality.extract.strip() + "\n\n"
                  f"Сообщение пользователя: {user_msg}\n")
        try:
            response = self._chat(
                model=self.settings.models.fast,
                messages=[{"role": "user", "content": prompt}],
                fmt=EXTRACT_SCHEMA,
                options=self._options(256, temperature=0.0), think=False)
            content = (response.get("message") or {}).get("content") or "{}"
            data = json.loads(content)
        except Exception as exc:  # noqa: BLE001
            log.warning("extract_facts: %s", exc)
            return []
        facts = data.get("facts") if isinstance(data, dict) else data
        return [str(f).strip() for f in (facts or []) if str(f).strip()][:5]
