"""``python -m apps.shared.state.cli trim`` dry-run store report (CORE-14948).

[if] trim dry-run runs [then] categories and live-row denominator print without writes, [else stop].
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from apps.shared.state import cli as state_cli
from apps.shared.state import schema as state_schema
from apps.shared.state.trim_store import category_map
from apps.stems.store_trim import build_trim_report

pytestmark = pytest.mark.requirement("CORE-14948")

LIVE_ID = "a" * 40
ORPHAN_ID = "b" * 40
DELETED_ID = "c" * 40
DUP_ID = "d" * 40


def _init_store(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    (data / "state" / "stems").mkdir(parents=True)
    (data / "state" / "anlz-cache").mkdir(parents=True)
    (data / "logs").mkdir(parents=True)
    db = data / "state" / "state.db"
    state_cli.main(["--db", str(db), "init"])
    return data


def _insert_track(db: Path, stable_id: str, *, deleted: bool = False, file_path: str | None = None) -> None:
    stamp = "2020-01-01T00:00:00+00:00"
    connection = sqlite3.connect(db)
    try:
        connection.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, file_path, created_at, updated_at, deleted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                stable_id,
                "inferred",
                f"title-{stable_id[:6]}",
                file_path,
                stamp,
                stamp,
                stamp if deleted else None,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _write_min_bundle(root: Path, stable_id: str) -> None:
    bundle = root / stable_id
    bundle.mkdir()
    (bundle / "vocals.mp3").write_bytes(b"mp3-stem-bytes")
    (bundle / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "stable_id": stable_id,
                "layout": "demucs4",
                "model": {"name": "hdemucs", "version": "1"},
                "source": {"path": "unknown", "sha256": "0" * 64},
                "files": {"vocals": "vocals.mp3"},
                "audio": {"sample_rate": 44100, "frame_count": 1, "channels": 2},
                "preset": {"tag": "test"},
            }
        )
    )


def test_trim_default_without_live_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """[if] --dry-run is omitted and --live is absent [then] nothing is written, [else stop]."""
    data = _init_store(tmp_path)
    db = data / "state" / "state.db"
    before = db.read_bytes()
    rc = state_cli.main(["--db", str(db), "trim"])
    assert rc == 0
    assert db.read_bytes() == before
    out = capsys.readouterr().out
    assert "STORE TRIM (dry-run" in out
    assert "denominator:" in out


def test_trim_lists_every_category_with_zero(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """[if] a category has no reclaimable bytes [then] it still appears with 0, [else stop]."""
    data = _init_store(tmp_path)
    db = data / "state" / "state.db"
    rc = state_cli.main(["--db", str(db), "trim", "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    for key in (
        "flac_stem_reencode",
        "orphan_or_duplicate_stem_bundles",
        "state_db_vacuum",
        "orphaned_anlz_cache",
        "rotated_logs",
    ):
        assert f"[{key}]" in out
        assert "reclaimable" in out


def test_trim_denominator_counts_live_rows_not_every_directory(tmp_path: Path) -> None:
    """[if] stem dirs exist but only some have live rows [then] denominator uses live rows, [else stop]."""
    data = _init_store(tmp_path)
    db = data / "state" / "state.db"
    stems = data / "state" / "stems"
    _insert_track(db, LIVE_ID)
    _insert_track(db, DELETED_ID, deleted=True)
    _write_min_bundle(stems, LIVE_ID)
    _write_min_bundle(stems, ORPHAN_ID)
    _write_min_bundle(stems, DELETED_ID)
    report = build_trim_report(data)
    assert report.denominator.stem_directories == 3
    assert report.denominator.live_row_bundles == 1
    orphans = category_map(report)["orphan_or_duplicate_stem_bundles"]
    assert orphans.reclaimable_bytes > 0
    assert orphans.items == 2


def test_trim_dry_run_fixture_prints_categories_and_denominator(
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
) -> None:
    """[if] --dry-run on a fixture with live rows and mp3 bundles [then] per-category bytes print, [else stop]."""
    data = _init_store(tmp_path)
    db = data / "state" / "state.db"
    stems = data / "state" / "stems"
    _insert_track(db, LIVE_ID)
    _write_min_bundle(stems, LIVE_ID)
    assert state_cli.main(["--db", str(db), "trim", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "1 stem bundle(s) with a live track row" in out
    assert "[flac_stem_reencode]" in out
    assert "[orphan_or_duplicate_stem_bundles]" in out
    assert "reclaimable" in out


@pytest.mark.requires_audio_stack
def test_trim_counts_flac_reencode_on_fixture(tmp_path: Path) -> None:
    """[if] a FLAC bundle of an on-disk MP3 has a live row [then] flac re-encode bytes are measured, [else stop]."""
    from tests.stems import recompress_support as fx

    data = fx._data_dir(tmp_path)
    db = data / "state" / "state.db"
    with sqlite3.connect(db) as connection:
        state_schema.apply_migrations(connection)
    source = fx._source(tmp_path, "src", kbps=192)
    stable_id = LIVE_ID
    _insert_track(db, stable_id, file_path=str(source))
    fx._flac_bundle(data, stable_id, source)
    report = build_trim_report(data)
    flac = category_map(report)["flac_stem_reencode"]
    assert flac.items == 1
    assert flac.reclaimable_bytes > 0
    assert report.denominator.live_row_bundles == 1
