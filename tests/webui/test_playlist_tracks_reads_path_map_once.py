"""PLAY-5884 / PERF-RB-01: a playlist-tracks page reads no per-track files for its beat-grid check.

PR 14378 gave every ``GET /playlists/{id}/tracks`` page a beat-grid presence
check. For each member without an own-lane grid it resolved the member's ANLZ
path with no path map handed in (one reload and re-validation of
``path-map.json`` per member) and then read that member's ANLZ cache entry or
parsed its ANLZ file. On the Air (16,082 tracks, 66 KB map) that joined the
start-up scans in starving the library routes (Fri 13 Nov 2026 hang).

[if] a playlist-tracks page loads the path map per member or reads a per-member ANLZ file [then] fail, [else stop].

Regression one-liners:
  - if one playlist-tracks page of 60 members loads the path map more than once then broken
  - if one playlist-tracks page reads an ANLZ cache entry or ANLZ file per member then broken
  - if a member with an own-lane or legacy grid stops being reported True/False then broken
  - if a rekordbox member with no stored grid is reported False without its file being read then broken
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared import platform_paths
from apps.shared.state.db import open_rw as open_state_rw
from apps.webui.server import library_readiness
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, Playlist, Track

from .app_fixtures import _stub_rb_vendor
from .test_playlist_beatgrid_presence import _seed

pytestmark = pytest.mark.requirement("PLAY-5884")

PAGE = 60
CACHED = 30  # members whose ANLZ payload sits in the ANLZ cache dir
ANLZ_ROOT = "/Volumes/not-mounted-here/PIONEER/USBANLZ"


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> tuple[list[Path | None], list[Path]]:
    """Record every path-map load and every ``Path.read_text`` while a test runs."""
    loads: list[Path | None] = []
    reads: list[Path] = []
    real_load = platform_paths.load_path_map
    real_read_text = Path.read_text

    def counting_load(data_dir: Path | None = None) -> platform_paths.PathMap:
        loads.append(data_dir)
        return real_load(data_dir)

    def counting_read_text(self: Path, *args: object, **kwargs: object) -> str:
        reads.append(self)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(platform_paths, "load_path_map", counting_load)
    monkeypatch.setattr(Path, "read_text", counting_read_text)
    return loads, reads


def _rekordbox_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    """A state.db with PAGE rekordbox members, half with an ANLZ cache entry, plus a real path map."""
    state_db = tmp_path / "state.db"
    open_state_rw(state_db).close()
    cache_dir = tmp_path / "anlz-cache"
    cache_dir.mkdir()
    monkeypatch.setattr(rb_config, "STATE_DB", state_db)
    monkeypatch.setattr(rb_config, "ANLZ_CACHE_DIR", cache_dir)
    map_file = tmp_path / "path-map.json"
    map_file.write_text(
        json.dumps({"entries": [{"from": ANLZ_ROOT, "to": str(tmp_path / "anlz")}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("MDT_PATH_MAP", str(map_file))
    sids = [f"rb-{i:03d}" for i in range(PAGE)]
    for i, sid in enumerate(sids):
        _seed(state_db, sid, None)
        if i < CACHED:
            beats = [{"n": 1 + (k % 4), "bpm": 128.0, "t": k * 0.46875} for k in range(8)]
            (cache_dir / f"{sid}.json").write_text(
                json.dumps({"payload": {"beatgrid": {"beat_count": 8, "beats": beats}}}),
                encoding="utf-8",
            )
    metas = {
        sid: SimpleNamespace(analysis_data_path=f"{ANLZ_ROOT}/P{i:03d}/ANLZ0000.DAT") for i, sid in enumerate(sids)
    }
    monkeypatch.setattr(library_readiness, "bulk_rb_meta", lambda ids, **_kw: {s: metas[s] for s in ids if s in metas})
    return state_db, sids


def test_beatgrid_presence_reads_no_per_member_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] 60 rekordbox members are checked for a beat grid [then] the map loads at most once and no member file is read, [else stop]."""
    state_db, sids = _rekordbox_page(tmp_path, monkeypatch)
    _seed(state_db, "own-gridded", [i * 2.0 for i in range(30)])
    _seed(state_db, "own-gridless", [])
    loads, reads = _count_reads(monkeypatch)

    presence = library_readiness.beatgrid_presence(state_db, [*sids, "own-gridded", "own-gridless"])

    assert len(loads) <= 1, f"{len(loads)} path-map loads for one page of {PAGE} members"
    member_reads = [p for p in reads if p.parent == rb_config.ANLZ_CACHE_DIR or p.suffix == ".DAT"]
    assert member_reads == [], f"{len(member_reads)} per-member reads for one page of {PAGE} members"
    assert len(reads) <= 1, f"{len(reads)} file reads for one page of {PAGE} members"
    assert presence["own-gridded"] is True
    assert presence["own-gridless"] is False
    assert all(presence[sid] is None for sid in sids), "a rekordbox grid was judged without its file"


def test_playlist_tracks_page_loads_the_path_map_at_most_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] one playlist-tracks request serves 60 rekordbox members [then] the map loads at most once and no member file is read, [else stop]."""
    state_db, sids = _rekordbox_page(tmp_path, monkeypatch)
    _stub_rb_vendor(monkeypatch)
    backend = InMemoryBackend()
    for sid in sids:
        audio = tmp_path / f"{sid}.mp3"
        audio.write_bytes(b"\x00")
        backend.seed_track(Track(stable_id=sid, file_path=str(audio), title=sid))
    backend.seed_playlist(Playlist(playlist_id="pl-rb", name="RB", vendor="rekordbox", items=list(sids)))
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        syncthing_status_fn=lambda: None,
        state_db_path=str(state_db),
    )
    loads, reads = _count_reads(monkeypatch)

    with TestClient(app) as client:
        response = client.get("/api/v1/playlists/pl-rb/tracks", params={"limit": PAGE, "offset": 0})

    assert response.status_code == 200, response.text
    rows = response.json()["tracks"]
    assert len(rows) == PAGE
    assert all(row["has_beatgrid"] is None for row in rows)
    assert len(loads) <= 1, f"{len(loads)} path-map loads for one playlist-tracks page of {PAGE}"
    member_reads = [p for p in reads if p.parent == rb_config.ANLZ_CACHE_DIR or p.suffix == ".DAT"]
    assert member_reads == [], f"{len(member_reads)} per-member reads for one playlist-tracks page"
