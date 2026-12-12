"""Замер времени по этапам одной реплики (wake → STT → роутер → LLM → TTS).

Собираем цифры, чтобы оптимизировать по фактам, а не на глаз. Стоит дёшево:
только `time.perf_counter`, никаких внешних зависимостей.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class Timing:
    """Длительности этапов в миллисекундах, в порядке появления."""

    marks: list[tuple[str, float]] = field(default_factory=list)
    started: float = field(default_factory=time.perf_counter)

    @contextmanager
    def stage(self, name: str):
        """Замерить блок кода и записать его длительность под именем `name`."""
        start = time.perf_counter()
        try:
            yield
        finally:
            self.add(name, (time.perf_counter() - start) * 1000.0)

    def add(self, name: str, ms: float) -> None:
        self.marks.append((name, ms))

    def get(self, name: str) -> float | None:
        """Первая длительность с таким именем (или None)."""
        for mark_name, ms in self.marks:
            if mark_name == name:
                return ms
        return None

    @property
    def total_ms(self) -> float:
        return (time.perf_counter() - self.started) * 1000.0

    def line(self) -> str:
        """Строка вида `stt=340ms llm=1200ms всего=1600ms`."""
        body = " ".join(f"{name}={ms:.0f}ms" for name, ms in self.marks)
        tail = f"всего={self.total_ms:.0f}ms"
        return f"{body} {tail}".strip()
