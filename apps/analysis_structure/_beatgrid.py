"""Shared helpers for reading downbeats from beatgrid beat lists."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from typing import Any


def downbeats_from_beats(beats: Iterable[Any]) -> list[float]:
    """Downbeat times (``n == 1``) from a beatgrid ``beats`` sequence."""
    return [float(b["t"]) for b in beats if int(b.get("n", 0)) == 1]


def grid_digest(downbeats: Sequence[float]) -> str:
    """Short stable digest of downbeat times for own-fast cache keys."""
    text = ",".join(f"{t:.3f}" for t in downbeats)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


__all__ = ["downbeats_from_beats", "grid_digest"]
