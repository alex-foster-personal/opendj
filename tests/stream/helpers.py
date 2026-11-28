"""Shared helpers for stream-area tests."""

from __future__ import annotations


def pcm_bytes(n: int, salt: int = 0) -> bytes:
    raw = bytes((i + salt) % 256 for i in range(n))
    return raw[: len(raw) - len(raw) % 4]
