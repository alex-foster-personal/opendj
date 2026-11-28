"""``GET /api/v1/master-clock``: the next master beat, bar and phrase start, for agents.

The page publishes the one master clock the waveform click track draws (``master_clock`` in
the UI mirror, built by ``$lib/rb/master-clock-mirror.ts``). This route answers it with the
boundary times moved from the moment the page sampled them to the moment of this answer, so an
agent can time a queued move on the same grid the DJ sees. A missing or stale mirror answers
``available: false`` with the reason; it never guesses a grid.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from apps.shared.telemetry import MIRROR_LIVE_MAX_AGE_S, mirror_age_s

MOUNT_UNDER_API_PREFIX = True
router = APIRouter(tags=["master-clock"])

_REASON_TEXT = {
    "mirror_missing": "No click track: the page has not published its screen yet.",
    "mirror_stale": "No click track: the page's screen report is stale (closed or asleep).",
    "mirror_unversioned": "No click track: the open page predates the master clock; reload it.",
}


class MasterClockBoundaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int
    in_beats: float
    in_ms: float
    master_time_ms: float


class MasterClockOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    available: bool
    reason: str | None
    reason_text: str | None
    master_deck: int | None
    bpm: float | None
    beat_index: float | None
    beat_in_bar: int | None
    beat_in_phrase: int | None
    beats_per_bar: int
    phrase_beats: int
    next_beat: MasterClockBoundaryOut | None
    next_bar: MasterClockBoundaryOut | None
    next_phrase: MasterClockBoundaryOut | None
    sample_age_ms: float | None


def _unavailable(reason: str, age_s: float | None) -> MasterClockOut:
    return MasterClockOut(
        available=False,
        reason=reason,
        reason_text=_REASON_TEXT[reason],
        master_deck=None,
        bpm=None,
        beat_index=None,
        beat_in_bar=None,
        beat_in_phrase=None,
        beats_per_bar=4,
        phrase_beats=16,
        next_beat=None,
        next_bar=None,
        next_phrase=None,
        sample_age_ms=None if age_s is None else round(age_s * 1000, 1),
    )


def _aged(boundary: Any, age_ms: float) -> Any:
    if not isinstance(boundary, dict):
        return None
    return {**boundary, "in_ms": round(float(boundary["in_ms"]) - age_ms, 1)}


def master_clock_answer(mirror: Any) -> MasterClockOut:
    """The answer for one stored mirror document (pure apart from the monotonic clock)."""
    if not isinstance(mirror, dict):
        return _unavailable("mirror_missing", None)
    age_s = mirror_age_s(mirror)
    if age_s is None or age_s > MIRROR_LIVE_MAX_AGE_S:
        return _unavailable("mirror_stale", age_s)
    block = mirror.get("master_clock")
    if not isinstance(block, dict):
        return _unavailable("mirror_unversioned", age_s)
    age_ms = age_s * 1000
    return MasterClockOut.model_validate(
        {
            **block,
            "next_beat": _aged(block.get("next_beat"), age_ms),
            "next_bar": _aged(block.get("next_bar"), age_ms),
            "next_phrase": _aged(block.get("next_phrase"), age_ms),
            "sample_age_ms": round(age_ms, 1),
        }
    )


@router.get("/master-clock", response_model=MasterClockOut)
def get_master_clock(request: Request) -> MasterClockOut:
    """Next master beat, bar and phrase start (beats and ms from now), or why there is no clock."""
    return master_clock_answer(getattr(request.app.state, "ui_mirror", None))
