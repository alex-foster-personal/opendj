"""GET /api/v1/master-clock answers the page's master clock block, moved to now.

[if] the page never published, or its mirror is stale [then] available is false with the reason, [else stop].
[if] the page published a clock 0.2 s ago [then] each boundary's in_ms is 200 ms smaller and the beats match, [else stop].
[if] an open page predates the block [then] the reason is mirror_unversioned, never a guessed grid, [else stop]."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.telemetry import MIRROR_RECEIVED_MONOTONIC_KEY
from apps.webui.server.routes import master_clock

pytestmark = pytest.mark.requirement("DECKUX-16567")


def _boundary(index: int, in_beats: float, in_ms: float) -> dict[str, Any]:
    return {"index": index, "in_beats": in_beats, "in_ms": in_ms, "master_time_ms": 1000.0 + in_ms}


_BLOCK = {
    "available": True,
    "reason": None,
    "reason_text": None,
    "master_deck": 2,
    "bpm": 128.0,
    "beat_index": 5.5,
    "beat_in_bar": 2,
    "beat_in_phrase": 6,
    "beats_per_bar": 4,
    "phrase_beats": 16,
    "next_beat": _boundary(6, 0.5, 234.4),
    "next_bar": _boundary(8, 2.5, 1171.9),
    "next_phrase": _boundary(16, 10.5, 4921.9),
}


def _client(mirror: dict[str, Any] | None) -> TestClient:
    app = FastAPI()
    app.include_router(master_clock.router, prefix="/api/v1")
    if mirror is not None:
        app.state.ui_mirror = mirror
    return TestClient(app)


def _mirror(age_s: float, block: dict[str, Any] | None = _BLOCK) -> dict[str, Any]:
    doc: dict[str, Any] = {"client_open": True, MIRROR_RECEIVED_MONOTONIC_KEY: time.monotonic() - age_s}
    if block is not None:
        doc["master_clock"] = block
    return doc


def test_never_published_says_so() -> None:
    with _client(None) as c:
        body = c.get("/api/v1/master-clock").json()
    assert body["available"] is False
    assert body["reason"] == "mirror_missing"
    assert body["next_beat"] is None


def test_stale_mirror_says_so() -> None:
    with _client(_mirror(60.0)) as c:
        body = c.get("/api/v1/master-clock").json()
    assert (body["available"], body["reason"]) == (False, "mirror_stale")


def test_old_page_without_the_block_is_unversioned() -> None:
    with _client(_mirror(0.1, None)) as c:
        body = c.get("/api/v1/master-clock").json()
    assert (body["available"], body["reason"]) == (False, "mirror_unversioned")


def test_boundaries_move_to_now() -> None:
    with _client(_mirror(0.2)) as c:
        body = c.get("/api/v1/master-clock").json()
    assert body["available"] is True
    assert body["master_deck"] == 2
    assert body["next_phrase"]["index"] == 16
    assert body["next_phrase"]["in_beats"] == 10.5
    assert 4700 < body["next_phrase"]["in_ms"] <= 4721.9
    assert 200 <= body["sample_age_ms"] < 400


def test_page_unavailable_reason_passes_through() -> None:
    block = {
        **_BLOCK,
        "available": False,
        "reason": "no_master",
        "reason_text": "No click track: no deck is MASTER.",
        "master_deck": None,
        "bpm": None,
        "beat_index": None,
        "beat_in_bar": None,
        "beat_in_phrase": None,
        "next_beat": None,
        "next_bar": None,
        "next_phrase": None,
    }
    with _client(_mirror(0.1, block)) as c:
        body = c.get("/api/v1/master-clock").json()
    assert (body["available"], body["reason"]) == (False, "no_master")
