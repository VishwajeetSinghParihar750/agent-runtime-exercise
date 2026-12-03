"""In-memory state: the idempotency cache and the set of threads locked for a human.

The interface is the seam for Redis or Postgres in production; nothing else touches these dicts."""
from __future__ import annotations

from .models import Result


class Store:
    def __init__(self) -> None:
        self._results: dict[str, Result] = {}
        self._locked: set[str] = set()

    def get(self, key: str) -> Result | None:
        return self._results.get(key)

    def put(self, key: str, result: Result) -> None:
        self._results[key] = result

    def lock(self, thread_id: str) -> None:
        self._locked.add(thread_id)

    def is_locked(self, thread_id: str) -> bool:
        return thread_id in self._locked
