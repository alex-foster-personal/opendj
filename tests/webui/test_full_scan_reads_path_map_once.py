"""PERF-RB-01: a full availability scan reads the path map once, not once per path.

A full scan resolves every path whose index answer is older than the 30 s
TTL. Each resolve used to reload and re-validate ``path-map.json``. On a
16,000-track library with a 66 KB map, six start-up scans doing that at once
held the interpreter lock long enough that the library routes stopped
answering (Fri 13 Nov 2026 hang).

The playable snapshot (the ahead-analysis "present" and "coverage" phases)
and the background refresher had the same per-path reload.

[if] a whole-library scan, snapshot or refresh loads the path map more than once per pass [then] fail, [else stop].

Regression one-liners:
  - if a full scan of 25 uncached paths reloads the path map per path then broken
  - if the playable snapshot of 25 tracks loads the path map more than once then broken
  - if a background refresh of 25 paths reloads the path map per path then broken
  - if the full scan stops answering every path with its on-disk size then broken
  - if the full scan resolves through a map other than the one its index namespace used then broken
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.shared import platform_paths
from apps.shared.state import db as state_db
from apps.webui.server import library_playable
from apps.webui.server.rb_vendor_pkg import availability

from .test_rb_availability_budget import _configure_data_dir, _refresh_now, _seed_library

pytestmark = pytest.mark.requirement("PERF-RB-01")

TRACKS = 25


def _count_default_map_loads(monkeypatch: pytest.MonkeyPatch) -> list[Path | None]:
    """Record every path-map load a resolver makes for itself (no map handed in)."""
    loads: list[Path | None] = []
    real_load = platform_paths.load_path_map

    def counting_load(data_dir: Path | None = None) -> platform_paths.PathMap:
        loads.append(data_dir)
        return real_load(data_dir)

    monkeypatch.setattr(platform_paths, "load_path_map", counting_load)
    return loads


def test_full_scan_does_not_reload_the_path_map_per_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a full scan stats 25 uncached paths [then] no resolve reloads the path map, [else stop]."""
    state_db_path = _configure_data_dir(monkeypatch, tmp_path / "data")
    _sids, paths = _seed_library(state_db_path, track_count=TRACKS)
    loads = _count_default_map_loads(monkeypatch)

    sizes = availability.bulk_file_size(paths, state_db_path=state_db_path)

    assert len(sizes) == TRACKS
    assert all(size == 131 for size in sizes.values()), sizes
    assert loads == [], f"{len(loads)} per-path path-map reloads in one full scan"


def test_full_scan_resolves_through_the_selected_data_dir_map(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the selected data dir remaps a folder [then] the full scan measures the remapped file, [else stop]."""
    data_dir = tmp_path / "data"
    state_db_path = _configure_data_dir(monkeypatch, data_dir)
    _seed_library(state_db_path, track_count=1)
    here = tmp_path / "here"
    here.mkdir()
    (here / "song.flac").write_bytes(b"nine byte")
    elsewhere = "/Volumes/not-mounted-here/music"
    (data_dir / "path-map.json").write_text(
        json.dumps({"entries": [{"from": elsewhere, "to": str(here)}]}), encoding="utf-8"
    )

    sizes = availability.bulk_file_size([f"{elsewhere}/song.flac"], state_db_path=state_db_path)

    assert sizes == {f"{elsewhere}/song.flac": 9}


def test_playable_snapshot_loads_the_path_map_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] 25 tracks are resolved to this machine's files [then] the path map is loaded once, [else stop]."""
    state_db_path = _configure_data_dir(monkeypatch, tmp_path / "data")
    sids, paths = _seed_library(state_db_path, track_count=TRACKS)
    loads = _count_default_map_loads(monkeypatch)
    conn = state_db.open_ro(state_db_path)
    try:
        here = library_playable.local_audio_paths(conn, sids)
    finally:
        conn.close()

    assert {sid: str(path) for sid, path in here.items()} == {
        sid: str(Path(path).resolve()) for sid, path in zip(sids, paths, strict=True)
    }
    assert len(loads) == 1, f"{len(loads)} path-map loads for one playable snapshot"


def test_background_refresh_does_not_reload_the_path_map_per_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the background refresher stats 25 paths [then] no resolve reloads the path map, [else stop]."""
    data_dir = tmp_path / "data"
    state_db_path = _configure_data_dir(monkeypatch, data_dir)
    _sids, paths = _seed_library(state_db_path, track_count=TRACKS)
    loads = _count_default_map_loads(monkeypatch)

    _refresh_now(data_dir, state_db_path, paths)

    assert loads == [], f"{len(loads)} per-path path-map reloads in one background refresh"
