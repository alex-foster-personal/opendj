"""Tests for scripts.perf.seed_library_scale (PERF-12098, issue #11265).

[if] seed_library_scale mis-counts tracks, audio, or readiness present [then] fail, [else stop].
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from scripts.perf.seed_library_scale import seed
from tests.webui.app_fixtures import _stub_rb_vendor
from tests.webui.testclient_host import TEST_HOST_BASE_URL

pytestmark = pytest.mark.requirement("PERF-12098")

SMALL_COUNT = 20
SLOW_SEED_SECONDS = 5.0
SEED_MARKER_NAME = "library-scale-seed-owner.txt"
SEED_MARKER_CONTENT = "seed_library_scale:v1\n"


def _snapshot(out: Path) -> dict[str, bytes | None]:
    return {str(path.relative_to(out)): path.read_bytes() if path.is_file() else None for path in out.rglob("*")}


def _run_cli(out: Path, count: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.perf.seed_library_scale", "--count", str(count), "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_seed_writes_requested_tracks_and_mp3_files(tmp_path: Path) -> None:
    """[if] --count 20 seeds a library [then] 20 rows and 20 mp3 files exist, [else stop]."""
    out = tmp_path / "datadir"
    seed(out, count=SMALL_COUNT)
    conn = sqlite3.connect(str(out / "state" / "state.db"))
    try:
        n = conn.execute("SELECT COUNT(*) FROM tracks WHERE deleted_at IS NULL").fetchone()[0]
    finally:
        conn.close()
    mp3s = list((out / "audio").glob("track-*.mp3"))
    assert n == SMALL_COUNT
    assert len(mp3s) == SMALL_COUNT
    assert all(p.stat().st_size > 0 for p in mp3s)
    assert (out / SEED_MARKER_NAME).read_text(encoding="utf-8") == SEED_MARKER_CONTENT


def test_seed_finishes_small_count_quickly(tmp_path: Path) -> None:
    """[if] --count 20 is used in unit tests [then] seeding finishes within a few seconds, [else stop]."""
    out = tmp_path / "datadir"
    started = time.perf_counter()
    seed(out, count=SMALL_COUNT)
    assert time.perf_counter() - started < SLOW_SEED_SECONDS


def test_seed_overwrites_owned_output(tmp_path: Path) -> None:
    """[if] owned output is reseeded [then] rows and audio are replaced, [else stop]."""
    out = tmp_path / "datadir"
    seed(out, count=SMALL_COUNT)
    sentinel = out / "keep.txt"
    sentinel.write_bytes(b"unrelated root file")
    seed(out, count=SMALL_COUNT // 2)
    conn = sqlite3.connect(str(out / "state" / "state.db"))
    try:
        n = conn.execute("SELECT COUNT(*) FROM tracks WHERE deleted_at IS NULL").fetchone()[0]
    finally:
        conn.close()
    assert n == SMALL_COUNT // 2
    assert {path.name for path in (out / "audio").iterdir()} == {
        f"track-{index:05d}.mp3" for index in range(SMALL_COUNT // 2)
    }
    assert sentinel.read_bytes() == b"unrelated root file"
    assert (out / SEED_MARKER_NAME).read_text(encoding="utf-8") == SEED_MARKER_CONTENT


@pytest.mark.parametrize("contents", ["library", "unrelated", "marker-dir", "marker-invalid", "other-marker"])
def test_seed_refuses_unowned_output_without_changes(tmp_path: Path, contents: str) -> None:
    """[if] nonempty output is unowned [then] every byte and entry survives, [else stop]."""
    out = tmp_path / "datadir"
    out.mkdir()
    (out / "keep.txt").write_bytes(b"must survive")
    if contents == "library":
        (out / "state").mkdir()
        (out / "state" / "state.db").write_bytes(b"unowned database")
        (out / "audio").mkdir()
        (out / "audio" / "original.mp3").write_bytes(b"unowned media")
    elif contents == "marker-dir":
        (out / SEED_MARKER_NAME).mkdir()
    elif contents == "marker-invalid":
        (out / SEED_MARKER_NAME).write_bytes(b"invalid ownership")
    elif contents == "other-marker":
        (out / "library-scale-fixture-revision.txt").write_bytes(b"1\n")
    before = _snapshot(out)

    with pytest.raises(ValueError, match=f"refusing.*{SEED_MARKER_NAME}.*new or empty"):
        seed(out, count=1)

    assert _snapshot(out) == before


def test_seed_initializes_empty_directory(tmp_path: Path) -> None:
    """[if] output is an empty directory [then] seed creates a valid marker, [else stop]."""
    out = tmp_path / "datadir"
    out.mkdir()
    seed(out, count=1)
    assert (out / SEED_MARKER_NAME).read_text(encoding="utf-8") == SEED_MARKER_CONTENT
    assert (out / "audio" / "track-00000.mp3").is_file()


def test_seed_refuses_file_destination(tmp_path: Path) -> None:
    """[if] output is a file [then] seed refuses and preserves its bytes, [else stop]."""
    out = tmp_path / "file"
    out.write_bytes(b"keep file")
    with pytest.raises(ValueError, match="not a directory"):
        seed(out, count=1)
    assert out.read_bytes() == b"keep file"


def _symlink_or_skip(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f"symlink creation requires OS support and permission: {exc}")


@pytest.mark.parametrize("symlink_kind", ["destination", "marker"])
def test_seed_refuses_symlink_ownership(tmp_path: Path, symlink_kind: str) -> None:
    """[if] destination or marker is a symlink [then] targets stay untouched, [else stop]."""
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_bytes(b"keep target")
    (target / SEED_MARKER_NAME).write_text(SEED_MARKER_CONTENT, encoding="utf-8")
    out = tmp_path / "datadir"
    if symlink_kind == "destination":
        _symlink_or_skip(out, target, directory=True)
    elif symlink_kind == "marker":
        out.mkdir()
        _symlink_or_skip(out / SEED_MARKER_NAME, target / SEED_MARKER_NAME)
    before = _snapshot(target)
    with pytest.raises(ValueError, match="refusing"):
        seed(out, count=1)
    assert _snapshot(target) == before
    if symlink_kind == "destination":
        assert out.is_symlink()
    elif symlink_kind == "marker":
        assert list(out.iterdir()) == [out / SEED_MARKER_NAME]
        assert (out / SEED_MARKER_NAME).is_symlink()


@pytest.mark.parametrize("name", ["state", "audio"])
def test_seed_unlinks_owned_reset_symlinks(tmp_path: Path, name: str) -> None:
    """[if] owned output links a reset directory [then] its target survives, [else stop]."""
    out = tmp_path / "datadir"
    out.mkdir()
    (out / SEED_MARKER_NAME).write_text(SEED_MARKER_CONTENT, encoding="utf-8")
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_bytes(b"keep target")
    _symlink_or_skip(out / name, target, directory=True)
    before = _snapshot(target)
    seed(out, count=1)
    assert _snapshot(target) == before
    assert (out / name).is_dir()
    assert not (out / name).is_symlink()


def test_cli_refuses_unowned_output(tmp_path: Path) -> None:
    """[if] CLI receives unowned output [then] exit 2 preserves all entries, [else stop]."""
    out = tmp_path / "datadir"
    out.mkdir()
    (out / "keep.txt").write_bytes(b"keep file")
    before = _snapshot(out)
    result = _run_cli(out, 1)
    assert result.returncode == 2, result.stderr
    assert "refusing" in result.stderr
    assert SEED_MARKER_NAME in result.stderr
    assert "new or empty" in result.stderr
    assert _snapshot(out) == before


def test_cli_seeds_and_reseeds_owned_output(tmp_path: Path) -> None:
    """[if] CLI reseeds owned output [then] rows and audio match each count, [else stop]."""
    out = tmp_path / "datadir"
    for count in (SMALL_COUNT, SMALL_COUNT // 2):
        result = _run_cli(out, count)
        assert result.returncode == 0, result.stderr
        with sqlite3.connect(out / "state" / "state.db") as connection:
            assert connection.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == count
        assert {path.name for path in (out / "audio").iterdir()} == {f"track-{index:05d}.mp3" for index in range(count)}
        assert (out / SEED_MARKER_NAME).read_text(encoding="utf-8") == SEED_MARKER_CONTENT


def test_engine_readiness_present_matches_seed_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the engine uses MDT_DATA_DIR on a seeded library [then] readiness present equals count, [else stop]."""
    out = tmp_path / "datadir"
    seed(out, count=SMALL_COUNT)
    state_db_path = out / "state" / "state.db"
    monkeypatch.setenv("MDT_DATA_DIR", str(out))
    monkeypatch.setattr(rb_config, "DATA_DIR", out)
    monkeypatch.setattr(rb_config, "STATE_DB", state_db_path)
    _stub_rb_vendor(monkeypatch)
    backend = SqliteBackend(state_db_path)
    app = create_app(backend=backend, state_db_path=str(state_db_path), enable_cors=False, hostname="test-host")
    client = TestClient(app, base_url=TEST_HOST_BASE_URL)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    assert body["denominator"] == "present"
    assert body["present"] == SMALL_COUNT
    assert body["unreachable"] == 0
