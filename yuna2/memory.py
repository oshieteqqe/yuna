"""Долговременная память ЮНЫ (RAG).

Два слоя:
  * «ядро» — важные факты (имя, предпочтения), всегда в контексте;
  * «эпизоды» — остальное, подбираются по запросу (вектор + лексика).

Эмбеддинги — через Ollama (`nomic-embed-text`). Хранение — локальный JSON.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("yuna2")

MAX_RECORDS = 1000
TOP_K = 5
LEX_MIN = 0.2
SIM_STRONG = 0.86
CORE_IMPORTANCE = 0.8
CORE_LIMIT = 12

_IDENTITY = re.compile(r"меня зовут|мо[её] имя|имя пользователя|пользователя зовут", re.I)


def _word_keys(text: str) -> set[str]:
    """Грубый стемминг для русского: первые 4 буквы слова."""
    return {w[:4] for w in re.findall(r"[а-яёa-z]{3,}", (text or "").lower())}


def _as_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class Memory:
    def __init__(self, path: Path, llm=None, top_k: int = TOP_K,
                 max_items: int = MAX_RECORDS) -> None:
        self.path = Path(path)
        self.llm = llm
        self.top_k = top_k
        self.max_items = max(1, int(max_items))
        self.records: list[dict] = []
        self._lock = threading.RLock()
        self._embed_cache: dict[str, list[float]] = {}
        self._load()

    # ------------------------------------------------------------- загрузка

    def _load(self) -> None:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                raw = data.get("records", []) if isinstance(data, dict) else data
                self.records = [
                    r for r in (raw if isinstance(raw, list) else [])
                    if isinstance(r, dict) and str(r.get("text", "")).strip()
                ]
            except Exception as exc:  # noqa: BLE001
                log.warning("memory load: %s", exc)
                self.records = []

    def _save(self) -> None:
        with self._lock:
            try:
                payload = json.dumps({"records": self.records}, ensure_ascii=False)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(payload, encoding="utf-8")
                os.replace(tmp, self.path)
            except Exception as exc:  # noqa: BLE001
                log.warning("memory save: %s", exc)

    # --------------------------------------------------------------- запись

    def embed(self, text: str) -> list[float]:
        if self.llm is None:
            return []
        return self.llm.embed(text)

    def add(self, text: str, importance: float = 0.6) -> None:
        text = (text or "").strip()
        if not text:
            return
        if _IDENTITY.search(text):
            importance = max(importance, 0.9)
        key = text.lower()
        with self._lock:
            if any(r.get("text", "").lower() == key for r in self.records):
                return
        vector = self.embed(text)
        with self._lock:
            if any(r.get("text", "").lower() == key for r in self.records):
                return
            next_id = max((int(r.get("id", 0)) for r in self.records), default=0) + 1
            self.records.append({
                "id": next_id, "text": text, "embedding": vector,
                "timestamp": time.time(), "importance": importance})
            if len(self.records) > self.max_items:
                self._trim_locked()
            self._save()
        log.info("память + (imp=%.1f): %s", importance, text[:80])

    def remember_turn(self, user_msg: str, assistant_msg: str) -> None:
        """Извлечь факты из реплики и сохранить их (фоном)."""
        if self.llm is None:
            return
        try:
            facts = self.llm.extract_facts(user_msg, assistant_msg)
        except Exception as exc:  # noqa: BLE001
            log.warning("remember_turn: %s", exc)
            return
        for fact in facts:
            self.add(fact, importance=0.6)

    # ----------------------------------------------------------------- поиск

    def search(self, query: str, top_k: int | None = None) -> list[str]:
        top_k = top_k or self.top_k
        with self._lock:
            records = list(self.records)
        if not records:
            return []

        core = [r for r in records if _as_float(r.get("importance")) >= CORE_IMPORTANCE]
        core.sort(key=lambda r: (_as_float(r.get("importance")),
                                 _as_float(r.get("timestamp"))), reverse=True)
        out = [r.get("text", "") for r in core[:CORE_LIMIT] if r.get("text")]

        query_words = _word_keys(query)
        has_vectors = any(r.get("embedding") for r in records)
        vector = self._embed_cached(query) if has_vectors else []
        qvec = np.array(vector, dtype=float) if vector else None
        qnorm = float(np.linalg.norm(qvec)) if qvec is not None else 0.0

        scored = []
        for record in records:
            if _as_float(record.get("importance")) >= CORE_IMPORTANCE:
                continue
            text = record.get("text", "")
            words = _word_keys(text)
            lex = (len(query_words & words) / max(1, len(query_words))
                   if query_words else 0.0)
            sim = 0.0
            embedding = record.get("embedding") or []
            if qvec is not None and qnorm and embedding:
                rvec = np.array(embedding, dtype=float)
                rnorm = float(np.linalg.norm(rvec))
                if rnorm:
                    sim = float(np.dot(qvec / qnorm, rvec / rnorm))
            if lex < LEX_MIN and sim < SIM_STRONG:
                continue
            scored.append((sim + 0.5 * lex, text))
        scored.sort(key=lambda item: item[0], reverse=True)
        for _, text in scored[:top_k]:
            if text and text not in out:
                out.append(text)
        return out

    def _embed_cached(self, text: str) -> list[float]:
        key = (text or "").strip().lower()
        if not key:
            return []
        with self._lock:
            cached = self._embed_cache.get(key)
        if cached is not None:
            return cached
        vector = self.embed(text)
        if vector:
            with self._lock:
                if len(self._embed_cache) >= 64:
                    self._embed_cache.pop(next(iter(self._embed_cache)))
                self._embed_cache[key] = vector
        return vector

    # ------------------------------------------------------------- управление

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [{"id": r.get("id"), "text": r.get("text", ""),
                     "importance": _as_float(r.get("importance"), 0.5)}
                    for r in self.records]

    def forget(self, needle: str) -> int:
        needle = (needle or "").strip().lower()
        if not needle:
            return 0
        with self._lock:
            before = len(self.records)
            self.records = [r for r in self.records
                            if needle not in r.get("text", "").lower()]
            removed = before - len(self.records)
            if removed:
                self._save()
            return removed

    def clear(self) -> int:
        with self._lock:
            removed = len(self.records)
            self.records = []
            self._save()
            return removed

    def _trim_locked(self) -> None:
        """Оставить самые важные/свежие записи в пределах `max_items`."""
        if len(self.records) <= self.max_items:
            return
        self.records.sort(key=lambda r: (_as_float(r.get("importance")),
                                         _as_float(r.get("timestamp"))))
        self.records = self.records[-self.max_items:]

    def prune(self, max_items: int | None = None) -> int:
        """Ужать память до предела; вернуть число удалённых записей."""
        limit = self.max_items if max_items is None else max(1, int(max_items))
        with self._lock:
            before = len(self.records)
            self.max_items = limit
            self._trim_locked()
            removed = before - len(self.records)
            if removed:
                self._save()
            return removed

    def remove_id(self, record_id: int) -> bool:
        """Удалить запись по её id; True, если что-то удалили."""
        with self._lock:
            before = len(self.records)
            self.records = [r for r in self.records
                            if int(r.get("id", -1)) != int(record_id)]
            if len(self.records) != before:
                self._save()
                return True
            return False

    def count(self) -> int:
        with self._lock:
            return len(self.records)
