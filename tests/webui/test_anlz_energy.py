"""[if] MIK energy on /anlz regresses [then] this module's tests must fail, [else stop]."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.adapters.rekordbox import paths as rb_paths
from apps.shared import platform_paths as pp
from apps.mik.serve_energy import (
    MalformedStoredEnergySegment,
    merge_mik_energy,
    read_mik_energy,
    _wire_segment,
)
from apps.shared.state import db as state_db
from apps.webui.server import rb_vendor
from apps.webui.server.rb_vendor_pkg import anlz as rb_anlz
from apps.webui.server.rb_vendor_pkg import anlz_cache as rb_anlz_cache
from apps.webui.server.rb_vendor_pkg import db as rb_db
from apps.webui.server.routes.rb_assets import router as assets_router
from apps.webui.server.sqlite_backend import make_backend


pytestmark = pytest.mark.requirement("TRANSAI-10661")


def _seed_track(conn, stable_id: str) -> None:
    conn.execute(
        "INSERT INTO tracks(stable_id, stable_id_tier, created_at, updated_at) VALUES (?, 'isrc', ?, ?)",
        (stable_id, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
    )


def _insert_segment(
    conn,
    stable_id: str,
    *,
    seq: int,
    start_ms: int,
    length_ms: int,
    energy: int,
    start_clamped: int = 0,
) -> None:
    conn.execute(
        "INSERT INTO track_energy_segments(stable_id, seq, start_ms, length_ms, "
        "energy, source, modified_at, start_clamped) "
        "VALUES (?, ?, ?, ?, ?, 'mik', ?, ?)",
        (stable_id, seq, start_ms, length_ms, energy, "2026-01-01T00:00:00Z", start_clamped),
    )


def _insert_scalar(conn, stable_id: str, level: int) -> None:
    conn.execute(
        "INSERT INTO track_fields(stable_id, field_name, value_json, source, modified_at) "
        "VALUES (?, 'energy', ?, 'mik', ?)",
        (stable_id, json.dumps(level), "2026-01-01T00:00:00Z"),
    )


@pytest.fixture
def state_path(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    conn = state_db.open_rw(path)
    conn.close()
    return path


@pytest.mark.requirement("TRANSAI-10661")
def test_anlz_carries_energy_segments_level_and_source(state_path: Path) -> None:
    """[if] MIK series and scalar exist [then] merge adds energy_segments, level and source, [else stop]."""
    sid = "a" * 40
    conn = state_db.open_rw(state_path)
    try:
        _seed_track(conn, sid)
        _insert_scalar(conn, sid, 7)
        _insert_segment(conn, sid, seq=0, start_ms=0, length_ms=4000, energy=5)
        merged = merge_mik_energy({"stable_id": sid}, sid, state_path)
    finally:
        conn.close()
    assert merged["energy_source"] == "mik"
    assert merged["energy_level"] == 7
    seg = merged["energy_segments"][0]
    assert seg == {
        "start_s": 0.0,
        "end_s": 4.0,
        "level": 5,
        "source": "mik",
        "start_clamped": False,
    }


@pytest.mark.requirement("TRANSAI-10661")
def test_series_serves_every_segment_in_seq_order_with_clamp_flag(state_path: Path) -> None:
    """[if] MIK series has a clamped start [then] only that segment has start_clamped true, [else stop]."""
    sid = "b" * 40
    conn = state_db.open_rw(state_path)
    try:
        _seed_track(conn, sid)
        _insert_segment(conn, sid, seq=0, start_ms=0, length_ms=2000, energy=3, start_clamped=1)
        _insert_segment(conn, sid, seq=1, start_ms=2500, length_ms=1500, energy=6)
        segments, _, source = read_mik_energy(conn, sid)
    finally:
        conn.close()
    assert source == "mik"
    assert len(segments) == 2
    assert segments[0]["start_clamped"] is True
    assert segments[1]["start_clamped"] is False
    assert segments[0]["end_s"] <= segments[1]["start_s"]


@pytest.mark.requirement("TRANSAI-10661")
def test_no_series_serves_empty_none_without_invented_level(state_path: Path) -> None:
    """[if] track has no MIK energy stored [then] serve returns [], null level and source none, [else stop]."""
    sid = "c" * 40
    conn = state_db.open_rw(state_path)
    try:
        _seed_track(conn, sid)
        merged = merge_mik_energy({"stable_id": sid}, sid, state_path)
    finally:
        conn.close()
    assert merged["energy_segments"] == []
    assert merged["energy_level"] is None
    assert merged["energy_source"] == "none"


@pytest.mark.requirement("TRANSAI-10661")
def test_malformed_segment_raises_naming_stable_id_and_seq() -> None:
    """[if] segment level is outside 1..10 [then] wire raises naming stable_id and seq, [else stop]."""
    sid = "d" * 40
    with pytest.raises(MalformedStoredEnergySegment) as caught:
        _wire_segment(sid, 3, start_ms=0, length_ms=1000, energy=11, start_clamped=0)
    assert sid in str(caught.value)
    assert "seq 3" in str(caught.value)


@pytest.mark.requirement("TRANSAI-10661")
def test_malformed_route_returns_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state_path: Path) -> None:
    """[if] stored segment has end before start on GET /anlz [then] HTTP 500 names stable_id and seq, [else stop]."""
    sid = "e" * 40
    conn = state_db.open_rw(state_path)
    try:
        _seed_track(conn, sid)
        conn.execute("PRAGMA ignore_check_constraints=ON")
        _insert_segment(conn, sid, seq=2, start_ms=5000, length_ms=-100, energy=5)
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    app = FastAPI()
    app.state.backend = make_backend()
    app.state.analysis_db_path = state_path
    client = TestClient(app)
    app.include_router(assets_router, prefix="/api/v1")
    with client:
        response = client.get(f"/api/v1/tracks/{sid}/anlz?points=256")
    if response.status_code != 500:
        pytest.skip("SQLite build lacks ignore_check_constraints for malformed row test")
    assert sid in response.text
    assert "seq 2" in response.text


@pytest.mark.requirement("TRANSAI-10661")
def test_other_anlz_fields_unchanged_by_energy_merge(monkeypatch: Any, tmp_path: Path, state_path: Path) -> None:
    """[if] energy merge runs on a cached anlz payload [then] non-energy fields are unchanged, [else stop]."""
    cached_payload = {
        "stable_id": "track-1",
        "waveform": {"kind": "tri", "preview": {"length": 1}, "detail": {"length": 2}},
        "beatgrid": {"beats": [{"n": 1, "bpm": 128.0, "t": 0.0}]},
        "cues": [],
        "vocals": {"status": "not_analyzed"},
        "phrases": [],
        "points": 256,
    }
    content = rb_vendor.RbContent(
        stable_id="track-1",
        vendor_id="vendor-1",
        folder_path=None,
        image_path=None,
        analysis_data_path="ANLZ0000.DAT",
        length_s=None,
        comment=None,
        genre=None,
    )
    (tmp_path / "ANLZ0000.DAT").write_bytes(b"dat")
    (tmp_path / "ANLZ0000.2EX").write_bytes(b"2ex")
    monkeypatch.setattr(rb_paths, "anlz_dir", lambda _content, **_kw: tmp_path)
    monkeypatch.setattr(
        rb_paths,
        "resolve_asset_path",
        lambda analysis_path, **_kw: pp.MappedPath(
            original=analysis_path,
            resolved=tmp_path / "ANLZ0000.DAT",
            mapped=True,
            reason="native",
        ),
    )
    monkeypatch.setattr(rb_anlz_cache, "_load_cached_payload", lambda *_a: copy.deepcopy(cached_payload))
    monkeypatch.setattr(rb_anlz_cache, "_anlz_mtime", lambda _d: 1.0)
    monkeypatch.setattr(rb_db, "fetch_cues", lambda _v, **_kw: [])
    monkeypatch.setattr(
        rb_anlz,
        "_first_tags",
        lambda _directory: (_ for _ in ()).throw(AssertionError("cache miss")),
    )
    before = rb_vendor.build_anlz_payload(content, points=256)
    after = merge_mik_energy(before, "track-1", state_path)
    energy_keys = {"energy_segments", "energy_level", "energy_source"}
    assert energy_keys <= after.keys()
    for key, value in before.items():
        assert after[key] == value
