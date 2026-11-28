"""Listing rows carry explicit remote_stem_status for CHROME-03."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from apps.cloud import stem_index
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter

pytestmark: list = []

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_AUDIO = REPO_ROOT / "tests" / "fixtures" / "phase7-dedup" / "src-320.mp3"
REAL_AUDIO_SHA256 = "3614b47af8c2d7ae2696f97b7f3e9658fbf26f68ed7f6854c5909b77d62c44b0"

SID_READY = "a" * 40
SID_NOT_RUN = "b" * 40
SID_STREAM = "c" * 40
PLAYLIST_ID = "pl-remote-stems"

LISTINGS = {
    "playlist": (f"/api/v1/playlists/{PLAYLIST_ID}", "tracks"),
    "tracks": ("/api/v1/tracks?limit=50", "items"),
    "tracks-q": ("/api/v1/tracks?q=track&limit=50", "items"),
    "search": ("/api/v1/search?q=track&limit=50", "items"),
    "index": ("/api/v1/tracks/index", "items"),
}

_ENGINE_READ = """
import json, sys
from tests.testclient_host_allowlist import install_loopback_testclient_default
install_loopback_testclient_default()
from apps.engine_core.config import apply_env_contract, build_config, prepare_layout
cfg = build_config(sys.argv[1], "127.0.0.1", 8683)
apply_env_contract(cfg)
prepare_layout(cfg)
from fastapi.testclient import TestClient
from apps.engine_core.app import create_app
listings = json.loads(sys.argv[2])
out = {}
with TestClient(create_app(cfg)) as client:
    for name, (url, key) in listings.items():
        response = client.get(url)
        out[name] = {"status": response.status_code, "rows": response.json().get(key)}
print(json.dumps(out))
"""

_REQ_ID = "CHROME-12736"
_LIBHY_REQ_ID = "LIBHY-16059"


def _hydrate_state(data_dir: Path) -> None:
    audio = data_dir / "audio" / "local.mp3"
    audio.parent.mkdir(parents=True)
    digest = hashlib.sha256(REAL_AUDIO.read_bytes()).hexdigest()
    assert digest == REAL_AUDIO_SHA256, f"{REAL_AUDIO} changed: {digest}"
    shutil.copy2(REAL_AUDIO, audio)
    stem_index.save_cached_index(
        data_dir,
        {
            SID_READY: {"manifest.json": "a" * 64},
            SID_NOT_RUN: {"vocals.wav": "b" * 64},
        },
    )
    conn = state_db.open_rw(data_dir / "state" / "state.db")
    try:
        writer = StateWriter(conn, actor="unit-test")
        specs = [
            (SID_READY, str(audio)),
            (SID_NOT_RUN, str(audio)),
            (SID_STREAM, "tidal:track:123"),
        ]
        for sid, file_path in specs:
            writer.upsert_track(
                stable_id=sid,
                stable_id_tier="inferred",
                title=f"track {sid[0]}",
                artists=["Artist"],
                album=None,
                isrc=None,
                duration_ms=180_000,
                file_path=file_path,
            )
        writer.insert_playlist(
            playlist_id=PLAYLIST_ID,
            name="Remote stems",
            vendor="djay",
            vendor_pl_id="djay-pl-2",
        )
        writer.set_playlist_memberships(PLAYLIST_ID, [sid for sid, _ in specs])
        writer.close()
    finally:
        conn.close()


@pytest.fixture(scope="module")
def engine_listings(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    data_dir = tmp_path_factory.mktemp("engine-data")
    _hydrate_state(data_dir)
    env = {
        **os.environ,
        "MDT_DATA_DIR": str(data_dir),
        "MDT_LIBRARY_MODE": "local",
        "PYTHONPATH": str(REPO_ROOT),
    }
    proc = subprocess.run(
        [sys.executable, "-c", _ENGINE_READ, str(data_dir), json.dumps(LISTINGS)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.fixture(params=sorted(LISTINGS))
def listing(request: pytest.FixtureRequest) -> str:
    return request.param


def _rows(engine_listings: dict[str, dict], listing: str) -> dict[str, dict]:
    result = engine_listings[listing]
    assert result["status"] == 200, result
    rows = {row["stable_id"]: row for row in result["rows"]}
    want = {SID_READY, SID_NOT_RUN, SID_STREAM}
    assert want <= set(rows), f"{listing} returned {sorted(rows)}"
    return rows


@pytest.mark.requirement(_REQ_ID)
def test_indexed_stem_bundle_is_ready(engine_listings: dict[str, dict], listing: str) -> None:
    """[if] the cache lists a manifest for the id [then] ready, [else stop]."""
    row = _rows(engine_listings, listing)[SID_READY]
    assert row["remote_stem_status"] == "ready"


@pytest.mark.requirement(_REQ_ID)
def test_absent_index_entry_is_not_run(engine_listings: dict[str, dict], listing: str) -> None:
    """[if] the cache exists but lacks the id [then] not-run, [else stop]."""
    row = _rows(engine_listings, listing)[SID_NOT_RUN]
    assert row["remote_stem_status"] == "not-run"


@pytest.mark.requirement(_REQ_ID)
def test_streaming_row_is_unknown(engine_listings: dict[str, dict], listing: str) -> None:
    """[if] the row is streaming [then] unknown, [else stop]."""
    row = _rows(engine_listings, listing)[SID_STREAM]
    assert row["is_streaming"] is True
    assert row["remote_stem_status"] == "unknown"


@pytest.mark.requirement(_REQ_ID)
def test_no_cache_yields_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] no stem index cache exists [then] every row is unknown, [else stop]."""
    from apps.webui.server import backend
    from apps.webui.server.rb_vendor_pkg import track_rows

    data_dir = tmp_path / "data"
    state_db_path = data_dir / "state" / "state.db"
    (data_dir / "state").mkdir(parents=True)
    conn = state_db.open_rw(state_db_path)
    try:
        writer = StateWriter(conn, actor="unit-test")
        writer.upsert_track(
            stable_id=SID_NOT_RUN,
            stable_id_tier="inferred",
            title="t",
            artists=["a"],
            album=None,
            isrc=None,
            duration_ms=1,
            file_path=str(tmp_path / "missing.mp3"),
        )
        writer.close()
    finally:
        conn.close()
    monkeypatch.setattr(track_rows.config, "STATE_DB", state_db_path)
    monkeypatch.setattr(track_rows, "bulk_rb_meta", lambda _ids: {})
    monkeypatch.setattr(track_rows, "bulk_availability", lambda *_a, **_k: {SID_NOT_RUN: "absent"})
    monkeypatch.setattr(track_rows, "bulk_quality", lambda *_a, **_k: {SID_NOT_RUN: {}})
    rows = track_rows.build_track_rows(
        [backend.Track(stable_id=SID_NOT_RUN)],
        data_dir=data_dir,
        with_row_assets=False,
        state_db_path=state_db_path,
    )
    assert rows[0]["remote_stem_status"] == "unknown"


@pytest.mark.requirement(_REQ_ID)
def test_remote_audio_without_stems_is_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] original audio is remote but stems are absent [then] not-run, [else stop]."""
    from apps.webui.server import backend
    from apps.webui.server.rb_vendor_pkg import track_rows

    data_dir = tmp_path / "data"
    state_db_path = data_dir / "state" / "state.db"
    (data_dir / "state").mkdir(parents=True)
    stem_index.save_cached_index(data_dir, {SID_READY: {"manifest.json": "a" * 64}})
    conn = state_db.open_rw(state_db_path)
    try:
        writer = StateWriter(conn, actor="unit-test")
        writer.upsert_track(
            stable_id=SID_NOT_RUN,
            stable_id_tier="inferred",
            title="t",
            artists=["a"],
            album=None,
            isrc=None,
            duration_ms=1,
            file_path=str(tmp_path / "missing.mp3"),
        )
        writer.close()
    finally:
        conn.close()
    monkeypatch.setattr(track_rows.config, "STATE_DB", state_db_path)
    monkeypatch.setattr(track_rows, "bulk_rb_meta", lambda _ids: {})
    monkeypatch.setattr(track_rows, "bulk_availability", lambda *_a, **_k: {SID_NOT_RUN: "absent"})
    monkeypatch.setattr(track_rows, "bulk_quality", lambda *_a, **_k: {SID_NOT_RUN: {}})
    monkeypatch.setattr(track_rows.remote_status, "sids_with_remote_copy", lambda _s, _ids: {SID_NOT_RUN})
    rows = track_rows.build_track_rows(
        [backend.Track(stable_id=SID_NOT_RUN)],
        data_dir=data_dir,
        with_row_assets=False,
        state_db_path=state_db_path,
    )
    assert rows[0]["has_remote_copy"] is True
    assert rows[0]["remote_stem_status"] == "not-run"


def test_bundled_stable_ids_missing_cache(tmp_path: Path) -> None:
    """[if] the cache file is absent [then] bundled_stable_ids is None, [else stop]."""
    assert stem_index.bundled_stable_ids(tmp_path) is None


def test_bundled_stable_ids_only_manifest_counts(tmp_path: Path) -> None:
    """[if] an entry lacks manifest.json [then] the id is not bundled, [else stop]."""
    stem_index.save_cached_index(
        tmp_path,
        {
            "with-manifest": {"manifest.json": "c" * 64},
            "no-manifest": {"vocals.wav": "d" * 64},
        },
    )
    bundled = stem_index.bundled_stable_ids(tmp_path)
    assert bundled == frozenset({"with-manifest"})


def test_bundled_stable_ids_corrupt_cache(tmp_path: Path) -> None:
    """[if] the cache is corrupt [then] bundled_stable_ids is None, [else stop]."""
    path = stem_index.local_index_cache_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{not-json", encoding="utf-8")
    assert stem_index.bundled_stable_ids(tmp_path) is None


@pytest.mark.requirement(_LIBHY_REQ_ID)
def test_local_stems_without_remote_fact_stay_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a row has local stems but no remote stem fact [then] not-run, [else stop]."""
    from apps.webui.server import backend
    from apps.webui.server.rb_vendor_pkg import track_rows

    data_dir = tmp_path / "data"
    state_db_path = data_dir / "state" / "state.db"
    (data_dir / "state").mkdir(parents=True)
    stem_index.save_cached_index(data_dir, {SID_READY: {"manifest.json": "a" * 64}})
    conn = state_db.open_rw(state_db_path)
    try:
        writer = StateWriter(conn, actor="unit-test")
        writer.upsert_track(
            stable_id=SID_NOT_RUN,
            stable_id_tier="inferred",
            title="t",
            artists=["a"],
            album=None,
            isrc=None,
            duration_ms=1,
            file_path=str(tmp_path / "missing.mp3"),
        )
        writer.close()
    finally:
        conn.close()
    local_stems = {"status": "ready", "groups": {"V": {"bytes": 1, "parts": ["vocals"]}}, "total_bytes": 1}
    monkeypatch.setattr(track_rows.config, "STATE_DB", state_db_path)
    monkeypatch.setattr(track_rows, "bulk_rb_meta", lambda _ids: {})
    monkeypatch.setattr(track_rows, "bulk_availability", lambda *_a, **_k: {SID_NOT_RUN: "absent"})
    monkeypatch.setattr(track_rows, "bulk_quality", lambda *_a, **_k: {SID_NOT_RUN: {}})
    monkeypatch.setattr(track_rows, "bulk_stem_summaries", lambda ids: {sid: local_stems for sid in ids})
    rows = track_rows.build_track_rows(
        [backend.Track(stable_id=SID_NOT_RUN)],
        data_dir=data_dir,
        with_row_assets=True,
        state_db_path=state_db_path,
    )
    assert rows[0]["stems"]["status"] == "ready"
    assert rows[0]["remote_stem_status"] == "not-run"
