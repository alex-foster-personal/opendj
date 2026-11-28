"""Reconnect backoff schedule and bounded gap queue (issue #15200)."""

from __future__ import annotations

import threading
from collections import deque

INITIAL_BACKOFF_S = 2.0
MAX_BACKOFF_S = 30.0
DEFAULT_MAX_QUEUED_BYTES = 256 * 1024


def next_backoff(previous: float | None) -> float:
    return INITIAL_BACKOFF_S if previous is None else min(previous * 2, MAX_BACKOFF_S)


class BoundedByteQueue:
    """Bytes waiting for the socket; oldest chunks drop past ``max_bytes``."""

    def __init__(self, max_bytes: int = DEFAULT_MAX_QUEUED_BYTES) -> None:
        self._max = max_bytes
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._cond = threading.Condition()

    @property
    def size(self) -> int:
        with self._cond:
            return self._size

    def put(self, chunk: bytes) -> int:
        dropped = 0
        with self._cond:
            self._chunks.append(chunk)
            self._size += len(chunk)
            while self._size > self._max:
                old = self._chunks.popleft()
                self._size -= len(old)
                dropped += len(old)
            self._cond.notify()
        return dropped

    def get(self, timeout: float) -> bytes | None:
        with self._cond:
            if not self._chunks:
                self._cond.wait(timeout)
            if not self._chunks:
                return None
            chunk = self._chunks.popleft()
            self._size -= len(chunk)
            return chunk

    def clear(self) -> int:
        with self._cond:
            dropped, self._size = self._size, 0
            self._chunks.clear()
            return dropped

    def wake(self) -> None:
        with self._cond:
            self._cond.notify_all()


__all__ = [
    "DEFAULT_MAX_QUEUED_BYTES",
    "INITIAL_BACKOFF_S",
    "MAX_BACKOFF_S",
    "BoundedByteQueue",
    "next_backoff",
]
