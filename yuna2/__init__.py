"""Юна — локальный голосовой помощник (чистый рерайт, config-first).

Пакет собирает вместе несколько небольших модулей:

    config      — чтение TOML-конфигов (yuna.toml, tools.toml, personality.toml)
    textutil    — нормализация фраз, основы слов, нечёткое сравнение
    router      — разбор фраз без модели (быстрый путь)
    tools       — приложения/сайты/бинды из tools.toml
    skills      — встроенные навыки (звук, яркость, скриншот, питание...)
    llm         — клиент Ollama: чат, tool-calling, эмбеддинги
    memory      — долговременная память (RAG)
    audio, wake, stt, tts — микрофон, слово-активатор, распознавание, озвучка
    assistant   — оркестратор: wake → stt → router/LLM → ответ
    cli         — режимы запуска: текст, голос, фон
"""

from __future__ import annotations

__version__ = "1.1.0"
__all__ = ["__version__"]
