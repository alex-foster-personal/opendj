"""ANLZ cache prewarm for rekordbox-mapped tracks (PERF-UI-9702).

Requirements:

✔︎ One bounded pass fills the ANLZ cache of mapped tracks that have no current entry.
✔︎ A track whose ANLZ files changed after its entry is warmed again.
✔︎ The pass never writes while a deck plays.
✔︎ ``GET /api/v1/library/anlz-prewarm`` reports the pass's progress.

Acceptance tests:

* [if] 5 mapped tracks and an empty cache [then] one pass writes 5 entries and a second none.
* [if] a track's ANLZ mtime is newer than its entry [then] it is re-warmed.
* [if] the playing gate reports a deck playing [then] nothing is written and the pass yields.
* [if] the pass ran [then] the route reports cached 5, missing 0, and /anlz parses nothing.

Every input is synthetic: tmp ANLZ directories, a tmp cache dir, and a fake
ANLZ tag source in place of the parser. No rekordbox library is read.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.adapters.rekordbox import paths as rb_paths
from apps.shared import platform_paths as pp
from apps.webui.server import ahead_analysis as aa
from apps.webui.server import rb_vendor
from apps.webui.server.anlz_prewarm import AnlzPrewarm
from apps.webui.server.rb_vendor_pkg import anlz as rb_anlz
from apps.webui.server.rb_vendor_pkg import db as rb_db
from apps.webui.server.routes import library as library_routes

IDS = [f"track-{n}" for n in range(5)]


class _Library:
    """Five synthetic mapped tracks plus a call counter on the fake ANLZ parser."""

    def __init__(self, root: Path) -> None:
        """Lay out one ANLZ directory per track under ``root``."""
        self.root = root
        self.parses = 0
        for sid in IDS:
            directory = root / sid
            directory.mkdir(parents=True)
            (directory / "ANLZ0000.DAT").write_bytes(b"synthetic")

    def content(self, stable_id: str) -> rb_vendor.RbContent:
        """The RbContent a mapped track resolves to."""
        if stable_id not in IDS:
            raise KeyError(stable_id)
        return rb_vendor.RbContent(
            stable_id=stable_id,
            vendor_id=f"vendor-{stable_id}",
            folder_path=None,
            image_path=None,
            analysis_data_path=str(self.root / stable_id / "ANLZ0000.DAT"),
            length_s=None,
            comment=None,
            genre=None,
        )

    def first_tags(self, _directory: Path) -> tuple[dict[str, Any], list[str]]:
        """Fake ANLZ tag source: no tags, counted so a cache hit can be proven."""
        self.parses += 1
        return {}, []


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Library:
    """Patch the rekordbox boundary onto synthetic tracks and a tmp cache dir."""
    lib = _Library(tmp_path / "anlz")
    monkeypatch.setattr(rb_config, "ANLZ_CACHE_DIR", tmp_path / "anlz-cache")
    monkeypatch.setattr(rb_config, "BEATGRID_ISSUE_CACHE_DIR", tmp_path / "beatgrid-issue-cache")
    monkeypatch.setattr(rb_paths, "resolve_content", lib.content)
    monkeypatch.setattr(rb_vendor, "resolve_content", lib.content)
    monkeypatch.setattr(rb_paths, "anlz_dir", lambda content, **_kw: lib.root / content.stable_id)
    monkeypatch.setattr(
        rb_paths,
        "resolve_asset_path",
        lambda analysis_path, **_kw: pp.MappedPath(
            original=analysis_path, resolved=Path(analysis_path), mapped=True, reason="native"
        ),
    )
    monkeypatch.setattr(rb_anlz, "_first_tags", lib.first_tags)
    monkeypatch.setattr(rb_anlz, "vocals_payload", lambda _path: {"status": "not_analyzed"})
    monkeypatch.setattr(rb_anlz, "merge_demucs_vocals", lambda payload, _content: payload)
    monkeypatch.setattr(rb_anlz, "apply_own_overlays", lambda payload, _sid, _db: payload)
    monkeypatch.setattr(rb_db, "fetch_cues", lambda _vendor_id, **_kw: [])
    return lib


def _cache_entries() -> list[str]:
    """Names of the published ANLZ cache entries."""
    cache = rb_config.ANLZ_CACHE_DIR
    return sorted(p.name for p in cache.glob("*.json")) if cache.is_dir() else []


def test_one_pass_warms_every_missing_track_once(library: _Library) -> None:
    """[if] 5 mapped tracks and an empty cache [then] one pass writes 5, a second none [else stop]."""
    prewarm = AnlzPrewarm(playing_fn=lambda: False, rescan_s=0.0)

    assert prewarm.run_pass(IDS) == "ran"
    assert _cache_entries() == [f"{sid}.json" for sid in IDS]
    assert library.parses == 5

    assert prewarm.run_pass(IDS) == "green"
    assert library.parses == 5


def test_newer_anlz_files_are_rewarmed(library: _Library) -> None:
    """[if] a track's ANLZ mtime is newer than its entry [then] the next pass warms it [else stop]."""
    prewarm = AnlzPrewarm(playing_fn=lambda: False, rescan_s=0.0)
    prewarm.run_pass(IDS)
    dat = library.root / IDS[2] / "ANLZ0000.DAT"
    later = dat.stat().st_mtime + 60.0
    os.utime(dat, (later, later))

    assert prewarm.run_pass(IDS) == "ran"
    assert library.parses == 6
    assert prewarm.status()["missing"] == 0


def test_playing_deck_yields_without_writing(library: _Library) -> None:
    """[if] the playing gate reports a deck playing [then] nothing is written, ``yielded`` [else stop]."""
    prewarm = AnlzPrewarm(playing_fn=lambda: True, rescan_s=0.0)

    assert prewarm.run_pass(IDS) == "yielded"
    assert _cache_entries() == []
    assert library.parses == 0


def test_route_reports_progress_and_anlz_is_served_from_cache(library: _Library) -> None:
    """[if] a pass warmed 5 tracks [then] the route says 5/0 and /anlz parses nothing [else stop]."""
    app = FastAPI()
    app.include_router(library_routes.router, prefix="/api/v1")
    client = TestClient(app)
    assert client.get("/api/v1/library/anlz-prewarm").json()["state"] == "off"

    prewarm = AnlzPrewarm(playing_fn=lambda: False, rescan_s=0.0)
    app.state.anlz_prewarm = prewarm
    prewarm.run_pass(IDS)
    body = client.get("/api/v1/library/anlz-prewarm").json()
    assert (body["cached"], body["missing"]) == (5, 0)
    assert body["last_batch_ms"] is not None

    library.parses = 0
    payload = rb_vendor.build_anlz_payload(library.content(IDS[0]), prewarm._points)
    assert payload["stable_id"] == IDS[0]
    assert library.parses == 0


def test_drain_runs_prewarm_after_strips_for_mapped_tracks_only() -> None:
    """[if] the drain is idle and strips are done [then] its prewarm phase gets mapped ids only [else stop]."""
    seen: list[list[str]] = []

    def prewarm(ids: list[str]) -> str:
        """Record the ids the drain hands the prewarm phase."""
        seen.append(ids)
        return "ran"

    drain = aa.AheadDrain(
        aa.AheadSources(
            present_fn=lambda: ["a", "b", "c"],
            mapped_fn=lambda ids: {"a", "c"} & set(ids),
            has_strip_fn=lambda _sid: True,
            write_strip_fn=lambda _sid: None,
            done_fn=lambda _lane, _backend: set(),
            run_lane_fn=lambda _lane, _backend, _ids: {},
            playing_fn=lambda: False,
            blank_tags_fn=set,
            refresh_tags_fn=lambda _sid: True,
            declined_fn=lambda _lane, _backend: {},
            anlz_prewarm_fn=prewarm,
        )
    )

    assert drain.tick() == "ran:anlz_prewarm"
    assert seen == [["a", "c"]]
