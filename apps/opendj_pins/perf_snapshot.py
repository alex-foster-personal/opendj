"""Bounded client perf snapshot attached to a comment pin (#11207, Refs #535).

A pin that says "the UI felt laggy" used to arrive with no numbers. The
browser now attaches the newest deck-load and transport rows from its perf
ring, plus the audio Hz, the JS heap in MB and the surface the pin was made
on. Rows keep the client ``PerfEvent`` field names, so they are the same rows
the client-perf JSONL sink stores.

Newest first: the rows nearest the "felt laggy" moment are the ones worth
keeping. ``deck_loads`` holds rows whose kind starts with ``deck-load``
(including ``deck-load-fail``); ``transport`` holds ``transport-schedule``
rows. The server does not re-filter kinds.

Bounded twice: at most ``PERF_SNAPSHOT_MAX_ROWS`` rows per list, and at most
``PERF_SNAPSHOT_MAX_BYTES`` serialised bytes in total. Unknown keys are
refused, so a raw ring row (with ``series`` or ``id``) or the whole ring can
never be stored by posting it as-is.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PERF_SNAPSHOT_MAX_BYTES = 4096
PERF_SNAPSHOT_MAX_ROWS = 4


class PinPerfRow(BaseModel):
    """One perf ring row, in the client ``PerfEvent`` shape."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    t: str = Field(min_length=1, max_length=64)
    kind: str = Field(min_length=1, max_length=128)
    deck: Literal[1, 2, 3, 4] | None = None
    message: str = Field(default="", max_length=512)
    severity: Literal["info", "warn", "error"] | None = None
    stages: dict[str, float] | None = None
    facts: dict[str, float] | None = None
    blocking_stages: dict[str, float] | None = None
    labels: dict[str, str] | None = None


class PinPerfSnapshot(BaseModel):
    """Newest deck-load and transport rows plus Hz, memory and surface at pin time."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    deck_loads: list[PinPerfRow] = Field(default_factory=list, max_length=PERF_SNAPSHOT_MAX_ROWS)
    transport: list[PinPerfRow] = Field(default_factory=list, max_length=PERF_SNAPSHOT_MAX_ROWS)
    hz: float | None = Field(default=None, ge=0)
    memory_mb: float | None = Field(default=None, ge=0)
    surface: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _within_byte_cap(self) -> PinPerfSnapshot:
        size = len(self.model_dump_json().encode())
        if size > PERF_SNAPSHOT_MAX_BYTES:
            raise ValueError(f"perf_snapshot is {size} bytes; cap is {PERF_SNAPSHOT_MAX_BYTES}")
        return self


__all__ = ["PERF_SNAPSHOT_MAX_BYTES", "PERF_SNAPSHOT_MAX_ROWS", "PinPerfRow", "PinPerfSnapshot"]
