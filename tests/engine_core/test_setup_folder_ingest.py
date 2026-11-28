"""Folder ingest writes tracks without faking analysis."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.engine_core.setup import detect
from apps.shared.state import db as state_db
from apps.shared.state.ingest import folder as folder_ingest
from apps.shared.state.writer import StateWriter
from tests.engine_core.availability_test_support import data_dir  # noqa: F401
from tests.engine_core.setup_folder_test_support import (  # noqa: F401
    _CAN_TEST_PERMISSION_DENIAL,
    library,
    unreadable,
)

# ----- the folder ingest --------------------------------------------------


def test_the_folder_ingest_writes_every_audio_file(library: Path, data_dir: Path) -> None:
    conn = state_db.open_rw(data_dir / "state" / detect.STATE_DB_NAME)
    writer = StateWriter(conn, actor="test")
    try:
        report = folder_ingest.ingest_folder(writer, [library], dry_run=False)
    finally:
        writer.close()
        conn.close()
    assert report.files_seen == 3  # the .txt is not audio
    assert report.tracks_inserted == 3
    assert detect.library_counts(data_dir).tracks == 3


def test_the_folder_ingest_writes_no_analysed_field_and_says_so(library: Path, data_dir: Path) -> None:
    """The honest part. A tag-only import must not look like an analysed one."""
    state_path = data_dir / "state" / detect.STATE_DB_NAME
    conn = state_db.open_rw(state_path)
    writer = StateWriter(conn, actor="test")
    try:
        report = folder_ingest.ingest_folder(writer, [library], dry_run=False)
        analysed = conn.execute(
            "SELECT COUNT(*) FROM track_fields WHERE field_name IN ('bpm', 'key', 'rating')"
        ).fetchone()[0]
    finally:
        writer.close()
        conn.close()
    assert analysed == 0
    assert report.tracks_without_analysis == report.tracks_inserted


def test_a_dry_run_writes_nothing(library: Path, data_dir: Path) -> None:
    conn = state_db.open_rw(data_dir / "state" / detect.STATE_DB_NAME)
    writer = StateWriter(conn, actor="test")
    try:
        report = folder_ingest.ingest_folder(writer, [library], dry_run=True)
    finally:
        writer.close()
        conn.close()
    assert report.files_seen == 3
    assert detect.library_counts(data_dir).tracks == 0


def test_a_second_run_over_the_same_folder_changes_nothing(library: Path, data_dir: Path) -> None:
    state_path = data_dir / "state" / detect.STATE_DB_NAME
    for _ in range(2):
        conn = state_db.open_rw(state_path)
        writer = StateWriter(conn, actor="test")
        try:
            folder_ingest.ingest_folder(writer, [library], dry_run=False)
        finally:
            writer.close()
            conn.close()
    assert detect.library_counts(data_dir).tracks == 3


@pytest.mark.skipif(
    not _CAN_TEST_PERMISSION_DENIAL,
    reason="platform cannot create a real chmod-based permission denial",
)
def test_an_unreadable_root_is_reported_beside_the_count(library: Path, unreadable: Path, data_dir: Path) -> None:
    """HONEST DENOMINATORS: the count and its caveat travel together."""
    conn = state_db.open_rw(data_dir / "state" / detect.STATE_DB_NAME)
    writer = StateWriter(conn, actor="test")
    try:
        report = folder_ingest.ingest_folder(writer, [library, unreadable], dry_run=False)
    finally:
        writer.close()
        conn.close()
    assert report.files_seen == 3
    assert report.unreadable_roots == [str(unreadable)]


def test_limit_caps_the_walk(library: Path, data_dir: Path) -> None:
    conn = state_db.open_rw(data_dir / "state" / detect.STATE_DB_NAME)
    writer = StateWriter(conn, actor="test")
    try:
        report = folder_ingest.ingest_folder(writer, [library], dry_run=False, limit=2)
    finally:
        writer.close()
        conn.close()
    assert report.files_seen == 3  # what is there
    assert report.tracks_inserted == 2  # what was taken
