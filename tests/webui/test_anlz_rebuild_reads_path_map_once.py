"""PERF-RB-01: an anlz cache rebuild reads the path map once per pass, not once per path.

``anlz_cache_rebuild.run_rebuild`` builds one ANLZ payload per stable id over
the whole library when the job names no ids. Each build resolved the track's
``AnalysisDataPath`` twice with no map, and each resolve reloaded
``path-map.json``: 2.53 ms per path, about 40 s on a 16,082-track library.

[if] an anlz cache rebuild loads the path map more than once per pass [then] fail, [else stop].

Regression one-liners:
  - if an anlz cache rebuild of 25 tracks loads the path map more than once then broken
  - if the rebuilt cache files differ from the per-track-resolve output then broken
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.adapters.rekordbox.paths import resolve_content
from apps.webui.server.rb_vendor_pkg import anlz_cache_rebuild
from apps.webui.server.rb_vendor_pkg.anlz import build_anlz_payload
from tests.sync.usb.anlz_bytes import grid, pmai, pqtz

from .test_full_scan_reads_path_map_once import _count_default_map_loads
from .test_rb_availability_budget import _configure_data_dir, _seed_library

pytestmark = pytest.mark.requirement("PERF-RB-01")

TRACKS = 25
POINTS = 200
UNMOUNTED_ANLZ_ROOT = "/Volumes/not-mounted-here/anlz"
_REBOUND = (
    "DATA_DIR",
    "MASTER_PLAIN_DB",
    "ANLZ_CACHE_DIR",
    "BEATGRID_ISSUE_CACHE_DIR",
    "LOCAL_WAVEFORM_CACHE_DIR",
    "STATE_DB",
    "VOCAL_CACHE_DIR",
)


def _mapped_anlz_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    """Seed 25 tracks whose ANLZ files resolve only through a path map."""
    for name in _REBOUND:  # run_rebuild rebinds these globals; restore them on teardown
        monkeypatch.setattr(rb_config, name, getattr(rb_config, name))
    data = tmp_path / "data"
    state_db_path = _configure_data_dir(monkeypatch, data)
    sids, audio_paths = _seed_library(state_db_path, track_count=TRACKS)
    anlz_root = tmp_path / "anlz"
    map_path = tmp_path / "path-map.json"
    map_path.write_text(json.dumps({"entries": [{"from": UNMOUNTED_ANLZ_ROOT, "to": str(anlz_root)}]}), "utf-8")
    monkeypatch.setenv("MDT_PATH_MAP", str(map_path))

    master = sqlite3.connect(data / "master.plain.db")
    master.execute("CREATE TABLE djmdGenre (ID TEXT, Name TEXT, rb_local_deleted INTEGER)")
    master.execute(
        "CREATE TABLE djmdContent (ID TEXT, FolderPath TEXT, ImagePath TEXT, "
        "AnalysisDataPath TEXT, Length INTEGER, Commnt TEXT, GenreID TEXT, rb_local_deleted INTEGER)"
    )
    master.execute(
        "CREATE TABLE djmdCue (ID TEXT, ContentID TEXT, Kind INTEGER, InMsec INTEGER, "
        "InFrame INTEGER, InMpegFrame INTEGER, InMpegAbs INTEGER, OutMsec INTEGER, "
        "OutFrame INTEGER, ActiveLoop INTEGER, BeatLoopSize INTEGER, "
        "ColorTableIndex INTEGER, Comment TEXT, updated_at TEXT, rb_local_deleted INTEGER)"
    )
    state = sqlite3.connect(state_db_path)
    for i, (sid, audio) in enumerate(zip(sids, audio_paths, strict=True)):
        vendor_id = str(100 + i)
        dat = anlz_root / f"{i:04d}" / "ANLZ0000.DAT"
        dat.parent.mkdir(parents=True)
        dat.write_bytes(pmai(pqtz(grid(500 + i, 120.0 + i, 8))))
        os.utime(dat, (1_700_000_000, 1_700_000_000))
        master.execute(
            "INSERT INTO djmdContent VALUES (?, ?, '', ?, 1, '', NULL, 0)",
            (vendor_id, audio, f"{UNMOUNTED_ANLZ_ROOT}/{i:04d}/ANLZ0000.DAT"),
        )
        state.execute(
            "INSERT INTO track_vendor_ids (stable_id, vendor, vendor_id) VALUES (?, 'rekordbox', ?)",
            (sid, vendor_id),
        )
    master.commit()
    master.close()
    state.commit()
    state.close()
    return data, sids


def _cache_bytes(data: Path, sids: list[str]) -> dict[str, bytes]:
    return {sid: (data / "state" / "anlz-cache" / f"{sid}.json").read_bytes() for sid in sids}


def test_rebuild_of_25_tracks_loads_the_path_map_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] run_rebuild rebuilds 25 stable ids in one pass [then] the path map is loaded once, [else stop]."""
    data, sids = _mapped_anlz_library(tmp_path, monkeypatch)
    loads = _count_default_map_loads(monkeypatch)

    anlz_cache_rebuild.run_rebuild(data_dir=data, points=POINTS, stable_ids=sids)

    assert len(_cache_bytes(data, sids)) == TRACKS
    assert len(loads) == 1, f"{len(loads)} path-map loads in one rebuild pass of {TRACKS} tracks"


def test_rebuild_cache_files_match_per_track_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the one-map rebuild is compared with per-track resolves [then] cache files are byte-identical, [else stop]."""
    data, sids = _mapped_anlz_library(tmp_path, monkeypatch)

    anlz_cache_rebuild.run_rebuild(data_dir=data, points=POINTS, stable_ids=sids)
    one_map = _cache_bytes(data, sids)
    for path in (data / "state" / "anlz-cache").glob("*.json"):
        path.unlink()
    for sid in sids:
        build_anlz_payload(resolve_content(sid), POINTS, state_db_path=rb_config.STATE_DB)

    assert _cache_bytes(data, sids) == one_map
