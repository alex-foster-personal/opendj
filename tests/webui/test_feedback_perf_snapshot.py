"""Bounded perf snapshot on feedback pin create (#11207, Refs #535).

[if] a pin is created with or without a perf snapshot [then] the bounded snapshot round-trips or stays null, [else stop].

A pin may carry an optional ``perf_snapshot``: the newest deck-load and
transport perf rows, audio Hz, JS heap MB and the surface it was made on,
capped per list and in serialised bytes.

Regression lines:
- if a pin posted with a snapshot does not return it, persist it, or list it
  back over GET, a "felt laggy" pin still arrives without numbers
- if a pin posted WITHOUT a snapshot is refused, every older client broke
- if a snapshot over the byte cap, with too many rows, or with a raw ring key
  (``series``) is accepted, the whole ring can be stored on a pin
- if an agent cannot post a snapshot over plain HTTP, agents lose parity
- if a stored pin from before the field existed stops listing, old pins vanish
- if the mountable pins router drops the snapshot, synced pins lose it
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.opendj_pins.http import mount_pins_router
from apps.opendj_pins.perf_snapshot import PERF_SNAPSHOT_MAX_BYTES, PERF_SNAPSHOT_MAX_ROWS
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend

pytestmark = pytest.mark.requirement("PERF-16844")

_SNAPSHOT = {
    "deck_loads": [
        {
            "t": "2026-11-24T06:30:02.000Z",
            "kind": "deck-load",
            "deck": 2,
            "message": "deck-load sid=abc deck=2",
            "severity": "info",
            "stages": {"fetch": 120.0, "decode": 340.5},
            "facts": {"audioBytes": 5059178.0},
            "blocking_stages": {"firstAudio": 410.0},
            "labels": {"stem_layout": "4-stem"},
        },
        {
            "t": "2026-11-24T06:29:50.000Z",
            "kind": "deck-load-fail",
            "deck": 1,
            "message": "decode failed",
            "severity": "error",
        },
    ],
    "transport": [
        {
            "t": "2026-11-24T06:30:05.000Z",
            "kind": "transport-schedule",
            "deck": 2,
            "message": "",
            "stages": {"scheduled_offset_ms": 3.5},
        }
    ],
    "hz": 48000.0,
    "memory_mb": 312.5,
    "surface": "/performance",
}


@pytest.fixture
def fb(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    app = create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
    )
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        client.data_dir = data_dir  # type: ignore[attr-defined]
        yield client


def _body(**extra: object) -> dict[str, object]:
    return {
        "x_pct": 41.5,
        "y_pct": 12.0,
        "anchor": "#deck-a",
        "page": "/performance",
        "text": "the UI felt laggy here",
        "ui": "chrome-loop",
        "viewport_width": 1280,
        "viewport_height": 800,
        **extra,
    }


def _comments_path(client: TestClient) -> Path:
    return client.data_dir / "feedback" / "comments.json"  # type: ignore[attr-defined]


def _stored(client: TestClient) -> list[dict[str, object]]:
    path = _comments_path(client)
    if not path.exists():
        return []
    return json.loads(path.read_text())["comments"]


def _expected_snapshot() -> dict[str, object]:
    """The snapshot as the server echoes it: every optional row key present."""
    keys = ("deck", "severity", "stages", "facts", "blocking_stages", "labels")

    def full(row: dict[str, object]) -> dict[str, object]:
        return {"message": "", **{k: None for k in keys}, **row}

    return {
        **_SNAPSHOT,
        "deck_loads": [full(r) for r in _SNAPSHOT["deck_loads"]],  # type: ignore[union-attr]
        "transport": [full(r) for r in _SNAPSHOT["transport"]],  # type: ignore[union-attr]
    }


def _fat_row(i: int) -> dict[str, object]:
    return {"t": f"2026-11-24T06:30:0{i}.000Z", "kind": "deck-load", "labels": {"blob": "x" * 1000}}


def test_snapshot_roundtrips_persists_and_lists(fb: TestClient) -> None:
    """[if] a pin is POSTed with a snapshot [then] POST, disk and GET carry the same rows, Hz, memory, surface, [else stop]."""
    r = fb.post("/api/v1/feedback/comments", json=_body(perf_snapshot=_SNAPSHOT))
    assert r.status_code == 201, r.text
    expected = _expected_snapshot()
    assert r.json()["perf_snapshot"] == expected
    (stored,) = _stored(fb)
    assert stored["perf_snapshot"] == expected
    (listed,) = fb.get("/api/v1/feedback/comments").json()["comments"]
    assert listed["perf_snapshot"] == expected


def test_pin_without_snapshot_still_creates(fb: TestClient) -> None:
    """[if] the snapshot is omitted [then] the pin is still created with a null snapshot, [else stop]."""
    r = fb.post("/api/v1/feedback/comments", json=_body())
    assert r.status_code == 201, r.text
    assert r.json()["perf_snapshot"] is None


def test_snapshot_over_byte_cap_is_refused_and_not_stored(fb: TestClient) -> None:
    """[if] the snapshot serialises over the cap [then] 422 and nothing is stored, [else stop]."""
    fat = {"deck_loads": [_fat_row(i) for i in range(PERF_SNAPSHOT_MAX_ROWS)], "surface": "/performance"}
    assert len(json.dumps(fat)) > PERF_SNAPSHOT_MAX_BYTES
    r = fb.post("/api/v1/feedback/comments", json=_body(perf_snapshot=fat))
    assert r.status_code == 422, r.text
    assert _stored(fb) == []


def test_snapshot_with_too_many_rows_is_refused(fb: TestClient) -> None:
    """[if] a list carries more than the row cap [then] 422, [else stop]."""
    row = {"t": "2026-11-24T06:30:00.000Z", "kind": "deck-load"}
    snap = {"deck_loads": [row] * (PERF_SNAPSHOT_MAX_ROWS + 1), "surface": "/performance"}
    r = fb.post("/api/v1/feedback/comments", json=_body(perf_snapshot=snap))
    assert r.status_code == 422, r.text
    assert _stored(fb) == []


def test_raw_ring_row_keys_are_refused(fb: TestClient) -> None:
    """[if] a row carries a ring-only key such as series [then] 422, [else stop]."""
    row = {"t": "2026-11-24T06:30:00.000Z", "kind": "transport-schedule", "series": {"ms": [1.0]}}
    snap = {"transport": [row], "surface": "/performance"}
    r = fb.post("/api/v1/feedback/comments", json=_body(perf_snapshot=snap))
    assert r.status_code == 422, r.text


def test_agent_can_post_snapshot_over_http(fb: TestClient) -> None:
    """[if] an agent POSTs a pin with a snapshot, no browser [then] it is stored, [else stop]."""
    r = fb.post(
        "/api/v1/feedback/comments",
        json=_body(author="agent", agent_kind="claude", perf_snapshot=_SNAPSHOT),
    )
    assert r.status_code == 201, r.text
    (stored,) = _stored(fb)
    assert stored["author"] == "agent"
    assert stored["perf_snapshot"]["hz"] == 48000.0
    assert stored["perf_snapshot"]["memory_mb"] == 312.5
    assert stored["perf_snapshot"]["surface"] == "/performance"


def test_legacy_pin_without_field_still_lists(fb: TestClient) -> None:
    """[if] a stored pin predates the field [then] it still lists with a null snapshot, [else stop]."""
    fb.post("/api/v1/feedback/comments", json=_body())
    (stored,) = _stored(fb)
    stored.pop("perf_snapshot")
    _comments_path(fb).write_text(json.dumps({"comments": [stored]}))
    (listed,) = fb.get("/api/v1/feedback/comments").json()["comments"]
    assert listed["perf_snapshot"] is None


def test_mountable_pins_router_keeps_snapshot(tmp_path: Path) -> None:
    """[if] the synced pins router takes a snapshot [then] GET returns it, [else stop]."""
    app = FastAPI()
    mount_pins_router(app, sqlite_path=tmp_path / "pins.sqlite")
    client = TestClient(app)
    r = client.post("/feedback/comments", json=_body(perf_snapshot=_SNAPSHOT))
    assert r.status_code == 201, r.text
    (listed,) = client.get("/feedback/comments").json()["comments"]
    assert listed["perf_snapshot"] == _expected_snapshot()
