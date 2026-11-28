"""Booth transfer job model and booth log protocol."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

JobState = Literal["queued", "resolving", "receiving", "ready", "owned", "local", "failed"]


@dataclass
class Job:
    """One track the booth loaded: how this laptop resolves it."""

    owner_track_id: str
    by: str
    sha256: str
    size: int
    title: str
    artist: str
    bpm: float | None
    key: str | None
    duration_s: float
    decks: set[int] = field(default_factory=set)
    state: JobState = "queued"
    received: int = 0
    stable_id: str | None = None
    reason: str | None = None
    error: str | None = None
    streams: int | None = None
    queued_at: float = field(default_factory=time.monotonic)
    started_at: float | None = None
    ready_at: float | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, nbytes: int) -> None:
        with self._lock:
            self.received += nbytes

    @property
    def percent(self) -> int:
        return min(100, int(self.received * 100 / self.size)) if self.size else 0

    def resolution(self) -> dict[str, Any]:
        """What the booth state shows for a deck holding this track (contract v3: the
        resolved ``stable_id``, or the reason: ``resolving``, ``receiving NN%``, ``not found``)."""
        if self.state in ("ready", "owned", "local"):
            return {"state": self.state, "stable_id": self.stable_id, "reason": None}
        if self.state == "receiving":
            return {
                "state": "receiving",
                "stable_id": None,
                "reason": f"receiving {self.percent}%",
                "percent": self.percent,
            }
        if self.state == "failed":
            return {"state": "failed", "stable_id": None, "reason": self.reason}
        return {"state": self.state, "stable_id": None, "reason": "resolving"}

    def as_dict(self) -> dict[str, Any]:
        now = time.monotonic()
        end = self.ready_at if self.ready_at is not None else now
        return {
            "owner_track_id": self.owner_track_id,
            "by": self.by,
            "sha256": self.sha256,
            "bytes": self.size,
            "title": self.title,
            "decks": sorted(self.decks),
            "state": self.state,
            "received": self.received,
            "percent": self.percent,
            "streams": self.streams,
            "stable_id": self.stable_id,
            "reason": self.reason,
            "error": self.error,
            "elapsed_s": None if self.started_at is None else round(end - self.started_at, 3),
            "load_to_ready_s": None if self.ready_at is None else round(self.ready_at - self.queued_at, 3),
        }

    def row(self) -> dict[str, Any]:
        """The ``track.json`` the virtual USB routes read (``peer_usb.validate_track_row``)."""
        return {
            "stable_id": self.owner_track_id,
            "title": self.title,
            "artist": self.artist,
            "album": None,
            "genre": None,
            "key": self.key,
            "bpm": self.bpm,
            "duration_s": self.duration_s,
            "rating": None,
            "content_hash": f"sha256:{self.sha256}",
            "audio_hash": None,
            "size_bytes": self.size,
        }


class BoothLog(Protocol):
    """What ``sync_from`` reads from the engine booth (``apps.b2b_booth.booth.Booth``, duck-typed:
    import-linter keeps ``apps.b2b_session`` from importing ``apps.b2b_booth``)."""

    side: str | None

    def log_since(self, seq: int) -> dict[str, Any]: ...
