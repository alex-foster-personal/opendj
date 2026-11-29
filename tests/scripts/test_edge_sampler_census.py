"""Hermetic tests for scripts/edge_sampler_census.py (issue #10777).

The fixture is a synthetic master.plain.db built in tmp_path. t5 is a deleted
track holding a loop: its cue joins a deleted row, so it is ignored and is NOT
counted as an orphan (orphans are cues whose ContentID has no row at all).

Regression lines:
  - if collect_census miscounts loop hot cues, memory loops or no-grid skips then broken
  - if p50 / p95 are not nearest-rank over valid loops only then broken
  - if an invalid loop (OutMsec <= InMsec) is counted as a hot loop then broken
  - if the connection accepts a write then broken
  - if a run changes the library bytes or leaves a journal then broken
  - if a path resolving to the live library (directly or via symlink) is opened then broken
  - if --dry-run writes a file then broken
  - if --out naming a live library or the --library input (path, symlink or hard link) is written then broken
  - if the script needs apps.* to run standalone then broken
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import edge_sampler_census as mod

SOURCE = Path(__file__).resolve().parents[2] / "scripts" / "edge_sampler_census.py"

_CONTENT = [
    ("t1", "PIONEER/USBANLZ/t1/ANLZ0000.DAT", 0),
    ("t2", "PIONEER/USBANLZ/t2/ANLZ0000.DAT", 0),
    ("t3", None, 0),
    ("t4", "", 0),
    ("t5", "PIONEER/USBANLZ/t5/ANLZ0000.DAT", 1),
]
# (ID, ContentID, Kind, InMsec, OutMsec, rb_local_deleted)
_CUES = [
    ("c1", "t1", 1, 10_000, 11_000, 0),
    ("c2", "t1", 2, 20_000, 22_000, 0),
    ("c3", "t1", 8, 30_000, 34_000, 0),
    ("c4", "t1", 3, 40_000, 0, 0),
    ("c5", "t1", 4, 50_000, None, 0),
    ("c6", "t1", 5, 5_000, 4_000, 0),
    ("c7", "t2", 0, 1_000, 1_500, 0),
    ("c8", "t2", 0, 2_000, 10_000, 0),
    ("c9", "t2", 9, 3_000, 4_000, 0),
    ("c10", "t2", 1, 6_000, 7_000, 1),
    ("c11", "t3", 1, 1_000, 2_000, 0),
    ("c12", "t3", 0, 3_000, 4_000, 0),
    ("c13", "t5", 1, 1_000, 2_000, 0),
    ("c14", "missing", 1, 1_000, 2_000, 0),
]
_EXPECTED_COUNTS = {
    "tracks_total": 4,
    "tracks_no_grid": 2,
    "tracks_with_loops": 2,
    "tracks_skipped_no_grid": 1,
    "loop_hot_cues": 3,
    "memory_loops": 2,
    "unmapped_kind_loops": 1,
    "loops_skipped_no_grid": 2,
    "invalid_loops": 1,
    "orphan_cues": 1,
}


def _make_library(path: Path, cues: list[tuple] = _CUES) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE djmdContent (ID TEXT PRIMARY KEY, AnalysisDataPath TEXT, rb_local_deleted INTEGER DEFAULT 0)"
    )
    conn.execute(
        "CREATE TABLE djmdCue (ID TEXT PRIMARY KEY, ContentID TEXT, Kind INTEGER, "
        "InMsec INTEGER, OutMsec INTEGER, ActiveLoop INTEGER, BeatLoopSize INTEGER, "
        "rb_local_deleted INTEGER DEFAULT 0)"
    )
    conn.executemany("INSERT INTO djmdContent VALUES (?, ?, ?)", _CONTENT)
    conn.executemany(
        "INSERT INTO djmdCue (ID, ContentID, Kind, InMsec, OutMsec, rb_local_deleted) VALUES (?, ?, ?, ?, ?, ?)",
        cues,
    )
    conn.commit()
    conn.close()
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MDT_DATA_DIR", str(tmp_path / "live"))
    return _make_library(tmp_path / "copy" / "census-copy.db")


def _census(path: Path) -> mod.Census:
    conn = mod.open_library_readonly(path)
    try:
        return mod.collect_census(conn)
    finally:
        conn.close()


def test_counts_on_fixture(library: Path) -> None:
    census = _census(library)
    for field, expected in _EXPECTED_COUNTS.items():
        assert getattr(census, field) == expected, field


def test_clip_percentiles_on_fixture(library: Path, tmp_path: Path) -> None:
    clips = _census(library).clip_ms
    assert clips is not None
    assert (clips.count, clips.p50, clips.p95, clips.mean, clips.min, clips.max) == (
        5,
        2000.0,
        8000.0,
        3100.0,
        500,
        8000,
    )
    assert clips.method == "nearest-rank"
    with pytest.raises(ValueError):
        mod.percentile([], 0.5)
    all_invalid = _make_library(tmp_path / "invalid.db", [("c1", "t1", 1, 5_000, 4_000, 0)])
    census = _census(all_invalid)
    assert census.clip_ms is None
    assert census.invalid_loops == 1


def test_connection_is_read_only(library: Path) -> None:
    conn = mod.open_library_readonly(library)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO djmdCue (ID) VALUES ('x')")
    finally:
        conn.close()


def test_run_leaves_fixture_byte_identical(library: Path, tmp_path: Path) -> None:
    before = _sha256(library)
    assert mod.main(["--library", str(library), "--out", str(tmp_path / "out.json")]) == 0
    assert _sha256(library) == before
    siblings = sorted(p.name for p in library.parent.iterdir())
    assert siblings == [library.name]


def test_refuses_live_library_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MDT_DATA_DIR", str(tmp_path / "live"))
    live = _make_library(tmp_path / "live" / "master.plain.db")
    before = _sha256(live)
    assert mod.main(["--library", str(live), "--dry-run"]) == 3
    assert "refusing to open the live library" in capsys.readouterr().err
    assert _sha256(live) == before


def test_refuses_live_library_via_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_DATA_DIR", str(tmp_path / "live"))
    live = _make_library(tmp_path / "live" / "master.plain.db")
    link = tmp_path / "looks-like-a-copy.db"
    link.symlink_to(live)
    assert mod.main(["--library", str(link), "--dry-run"]) == 3


def test_refuses_rekordbox_app_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rb_dir = tmp_path / "rb"
    monkeypatch.setattr(mod, "rekordbox_app_dir", lambda: rb_dir)
    inside = _make_library(rb_dir / "backup" / "copy.db")
    assert mod.main(["--library", str(inside), "--dry-run"]) == 3


def test_dry_run_writes_no_file(library: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out" / "census.json"
    assert mod.main(["--library", str(library), "--dry-run", "--out", str(out)]) == 0
    assert not out.exists()
    assert not out.parent.exists()
    summary = json.loads(capsys.readouterr().out)
    for field, expected in _EXPECTED_COUNTS.items():
        assert summary[field] == expected, field


def test_out_writes_json(library: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "nested" / "census.json"
    assert mod.main(["--library", str(library), "--out", str(out)]) == 0
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written == json.loads(capsys.readouterr().out)
    assert written["schema"] == 1
    assert written["clip_ms"]["p95"] == 8000.0


def test_missing_out_without_dry_run_exits_2(library: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        mod.main(["--library", str(library)])
    assert exc.value.code == 2


def test_missing_library_fails_fast(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_DATA_DIR", str(tmp_path / "live"))
    missing = tmp_path / "nope.db"
    with pytest.raises(FileNotFoundError):
        mod.main(["--library", str(missing), "--dry-run"])
    assert not missing.exists()


def test_script_runs_standalone(library: Path, tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(SOURCE), "--library", str(library), "--dry-run"],
        cwd=tmp_path,
        env={**os.environ, "MDT_DATA_DIR": str(tmp_path / "unused")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["loop_hot_cues"] == 3


# requirement: EDGESAMP-17050
@pytest.mark.parametrize("alias", ["path", "symlink", "hardlink"])
def test_out_refuses_the_library_input(
    library: Path, tmp_path: Path, alias: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #16868: --out naming the input copy would truncate it with JSON."""
    out = library
    if alias == "symlink":
        out = tmp_path / "out-link.json"
        out.symlink_to(library)
    elif alias == "hardlink":
        out = tmp_path / "out-hard.json"
        os.link(library, out)
    before = _sha256(library)
    assert mod.main(["--library", str(library), "--out", str(out)]) == 3
    assert "it is the --library input" in capsys.readouterr().err
    assert _sha256(library) == before


@pytest.mark.parametrize("alias", ["path", "symlink", "hardlink", "rekordbox"])
def test_out_refuses_a_live_library(library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, alias: str) -> None:
    """Issue #16868: --out $MDT_DATA_DIR/master.plain.db overwrote the live store."""
    live = _make_library(tmp_path / "live" / "master.plain.db")
    out = live
    if alias == "symlink":
        out = tmp_path / "live-link.json"
        out.symlink_to(live)
    elif alias == "hardlink":
        out = tmp_path / "live-hard.json"
        os.link(live, out)
    elif alias == "rekordbox":
        rb_dir = tmp_path / "rb"
        monkeypatch.setattr(mod, "rekordbox_app_dir", lambda: rb_dir)
        live = _make_library(rb_dir / "master.db")
        out = rb_dir / "census.json"
    before = _sha256(live)
    assert mod.main(["--library", str(library), "--out", str(out)]) == 3
    assert _sha256(live) == before
    if alias == "rekordbox":
        assert not out.exists()


def test_out_elsewhere_is_still_written(library: Path, tmp_path: Path) -> None:
    """Control: a fresh --out beside the copy is written as before."""
    out = library.parent / "census.json"
    assert mod.main(["--library", str(library), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["schema"] == 1
