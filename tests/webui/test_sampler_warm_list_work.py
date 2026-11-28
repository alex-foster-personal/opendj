"""A warm sampler listing does no catalogue work: it is pinned by call counts, never by a clock.

[if] a warm 2,000-slot listing parses regions, derives, fetches meta or analyses a track again [then] these fail, [else stop].

Regression one-liners:
  - if 2,000 slots over 250 tracks are listed cold then warm and the warm listing calls loop_regions, _derive or sources.meta then broken
  - if the two listings analyse more or fewer than 250 tracks in total then broken
  - if one track's cue row changes between listings and the second listing does not derive exactly that track again then broken
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import cue_store
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter
from apps.webui.server import sampler_catalogue
from apps.webui.server.routes import sampler
from tests.webui.sampler_support import BEAT_MS, FakeSources, make_app, master, seed

TRACKS = [f"{i:040x}" for i in range(1, 251)]
LOOP = [(letter, int(k * 8 * BEAT_MS), int((k * 8 + 4) * BEAT_MS)) for k, letter in enumerate("ABCDEFGH")]
LISTING = {"limit": 5000}
WARM_LISTING = {"limit": 5000, "master_bpm": 124, "master_key": "8A"}


def _counting(calls: list[Any], fn: Callable[..., Any], key: Callable[..., Any]) -> Callable[..., Any]:
    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(key(*args, **kwargs))
        return fn(*args, **kwargs)

    return spy


@contextmanager
def _warm_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    sampler_catalogue.reset_caches()
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", master(tmp_path / "master.db", []))
    state = tmp_path / "state" / "state.db"
    state.parent.mkdir()
    seed(state, {sid: LOOP for sid in TRACKS})
    sources = FakeSources(tmp_path / "unused.wav")
    spies = SimpleNamespace(regions=[], derive=[], meta=[])
    monkeypatch.setattr(
        sampler_catalogue,
        "loop_regions",
        _counting(spies.regions, sampler_catalogue.loop_regions, lambda *a, **_k: a[0]),
    )
    monkeypatch.setattr(
        sampler_catalogue, "_derive", _counting(spies.derive, sampler_catalogue._derive, lambda *a, **_k: a[2])
    )
    monkeypatch.setattr(sources, "meta", _counting(spies.meta, sources.meta, lambda *a, **_k: tuple(a[2])))
    app = make_app(state, sources)
    app.include_router(sampler.router, prefix="/api/v1")
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, sources=sources, spies=spies, state=state)
    finally:
        sampler_catalogue.reset_caches()


def _list(client: TestClient, params: dict[str, Any]) -> dict[str, Any]:
    r = client.get("/api/v1/sampler/slots", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _clear(spies: SimpleNamespace) -> None:
    for calls in vars(spies).values():
        calls.clear()


def _move_last_loop(state: Path, sid: str) -> None:
    moved = [*LOOP[:-1], ("H", int(60 * BEAT_MS), int(64 * BEAT_MS))]
    blob = {
        "v": 1,
        "generations": {},
        "reversals": {},
        "cues": [
            {"kind": "hot_cue", "slot": slot, "in_ms": a, "out_ms": b, "active_loop": False, "color_table_index": None}
            for slot, a, b in moved
        ],
    }
    conn = state_db.open_rw(state)
    try:
        with StateWriter(conn, actor="test") as writer, writer.transaction():
            writer.set_field(sid, cue_store.CUE_FIELD, blob, source="webui", modified_at="2026-01-02T00:00:00Z")
    finally:
        conn.close()


def test_if_2000_slots_are_listed_warm_then_no_catalogue_work_is_redone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] 2,000 slots over 250 tracks are listed cold then warm [then] warm makes 0 region, derive and meta calls and analysis totals 250, [else stop]."""
    with _warm_library(tmp_path, monkeypatch) as lib:
        cold = _list(lib.client, LISTING)
        assert (cold["total"], len(lib.spies.derive)) == (2000, 250)
        _clear(lib.spies)
        warm = _list(lib.client, WARM_LISTING)
    assert len(warm["slots"]) == 2000
    assert (len(lib.spies.regions), len(lib.spies.derive), len(lib.spies.meta)) == (0, 0, 0)
    assert len(lib.sources.analysis_calls) == 250


def test_if_one_cue_row_changes_between_listings_then_only_that_track_is_derived_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] one track's cue row changes between two listings [then] the second listing derives exactly that track again, [else stop]."""
    changed = TRACKS[7]
    with _warm_library(tmp_path, monkeypatch) as lib:
        _list(lib.client, LISTING)
        _clear(lib.spies)
        _move_last_loop(lib.state, changed)
        again = _list(lib.client, WARM_LISTING)
    assert again["total"] == 2000
    assert lib.spies.derive == [changed]
