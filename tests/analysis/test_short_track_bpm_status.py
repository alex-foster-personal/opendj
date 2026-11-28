"""STANDALONE-09: a short track with no measurable tempo never reports BPM 0 (issue #5986).

[if] cues.mp3 analyzes to no tempo [then] bpm_status too_short, never BPM 0, [else stop].

Runs the real portable analyzer (`librosa`) over the real conformance fixture,
stores the record through the production store, and reads the listing row
through the production state backend and row builder. No mocks.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.analysis import selection
from apps.analysis.backends import default_backend_installed
from apps.analysis.bpm_status import TEMPO_WINDOW_S, unmeasured_bpm_status
from apps.analysis.record import AnalysisRecord
from apps.analysis.store import upsert_record
from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.backend import Provenance, Track
from apps.webui.server.rb_vendor_pkg.track_rows import _scalar_lane_display, build_track_rows
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("STANDALONE-09")

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests/fixtures/conformance/03-8-hot-cues/audio/cues.mp3"
FIXTURE_SHA256 = "922d6cfa0886ef5a6ae195af01d992782d2680bc40244940254934c9aee7c4d0"
STABLE_ID = "5986" + "a" * 36


@pytest.fixture(scope="module")
def cues_record() -> AnalysisRecord:
    """The real librosa record for the real, checksum-verified fixture."""
    if not default_backend_installed():
        pytest.fail(
            "UNAVAILABLE: the librosa analyzer is not installed; "
            "`uv sync --extra analysis` is required for this acceptance test"
        )
    digest = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert digest == FIXTURE_SHA256, f"canonical fixture changed: {digest}"
    from apps.analysis.backends.librosa import LibrosaBackend

    return LibrosaBackend.analyze(FIXTURE, STABLE_ID)


def test_cues_fixture_record_names_too_short(cues_record: AnalysisRecord) -> None:
    """[if] cues.mp3 analyzes to no tempo [then] record bpm_status too_short, [else stop]."""
    blob = cues_record.features_blob
    print(
        f"cues.mp3: duration_s={cues_record.duration_s:.2f} "
        f"bpm_status={blob.get('bpm_status')!r} bpm_reason={blob.get('bpm_reason')!r}"
    )
    assert cues_record.duration_s < TEMPO_WINDOW_S
    if cues_record.bpm > 0:
        assert blob["bpm_status"] == "ok"
        return
    assert blob["bpm_status"] == "too_short"
    assert f"{cues_record.duration_s:.1f} s" in blob["bpm_reason"]


def test_cues_fixture_listing_row_never_shows_zero(
    cues_record: AnalysisRecord, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] cues.mp3 is analyzed on a fresh library [then] row bpm>0 or too_short, [else stop]."""
    selection.reset_toggles()
    state_path = tmp_path / "state.db"
    conn = state_db.open_rw(state_path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        writer.upsert_track(
            stable_id=STABLE_ID,
            stable_id_tier="inferred",
            title="Four Hot Cues",
            artists=["DJ Fixture"],
            album="Cue Test",
            isrc=None,
            duration_ms=int(cues_record.duration_s * 1000),
            file_path=str(FIXTURE),
        )
    finally:
        writer.close()
        conn.close()
    upsert_record(cues_record, db_path=state_path)
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)

    track = SqliteBackend(state_path).get_track(STABLE_ID)
    row = build_track_rows([track])[0]
    print(
        f"listing row: bpm={row['bpm']!r} bpm_status={row['bpm_status']!r} "
        f"bpm_reason={row['bpm_reason']!r}"
    )
    assert row["bpm"] != 0
    if row["bpm"] is not None:
        assert row["bpm"] > 0
        assert row["bpm_status"] == "ok"
    else:
        assert row["bpm_status"] == "too_short"
        assert "too short" in row["bpm_reason"]


def _legacy_analysis_db(duration_s: object) -> sqlite3.Connection:
    """One librosa row with bpm 0 and no stored status (a pre-#5986 record).

    The real ``analysis`` table declares ``duration_s REAL NOT NULL``, so a
    NULL cannot be written there; this table drops that one constraint to
    hold the corrupt row the reader must refuse.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE analysis (stable_id TEXT, backend TEXT, bpm REAL, "
        "duration_s REAL, record_json TEXT, analyzed_at TEXT)"
    )
    conn.execute(
        "INSERT INTO analysis VALUES (?, 'librosa', 0.0, ?, '{}', '2026-10-08T00:00:00Z')",
        (STABLE_ID, duration_s),
    )
    return conn


def test_legacy_row_is_classified_from_its_stored_duration() -> None:
    """[if] a legacy bpm-0 row holds 3.0 s [then] too_short naming 3.0 s, [else stop]."""
    conn = _legacy_analysis_db(3.0)
    status, reason = unmeasured_bpm_status(conn, [STABLE_ID])[STABLE_ID]
    assert status == "too_short"
    assert "3.0 s" in reason


@pytest.mark.parametrize("duration_s", [None, -1.0, "abc"])
def test_legacy_row_without_a_valid_duration_is_refused(duration_s: object) -> None:
    """[if] a bpm-0 row has no usable duration [then] refuse, never a fabricated 0.0 s too_short."""
    conn = _legacy_analysis_db(duration_s)
    with pytest.raises(ValueError, match=STABLE_ID):
        unmeasured_bpm_status(conn, [STABLE_ID])


@pytest.mark.parametrize("status", ["too_short", "no_pulse"])
@pytest.mark.parametrize("reason", [None, ""])
def test_unmeasured_status_without_its_reason_is_refused(
    status: Literal["too_short", "no_pulse"], reason: str | None
) -> None:
    """[if] a too_short/no_pulse field reaches the listing with no reason [then] refuse, no generic text."""
    stamp = "2026-10-08T00:00:00Z"
    track = Track(
        stable_id=STABLE_ID,
        created_at=stamp,
        updated_at=stamp,
        provenance={"bpm": Provenance(None, "librosa", None, stamp, status, reason)},
    )
    with pytest.raises(ValueError, match="without its duration reason"):
        _scalar_lane_display(track, "bpm")


def _too_short_record() -> AnalysisRecord:
    """The record #5986 stores for a 3 s track whose tracker found no tempo."""
    return AnalysisRecord(
        stable_id=STABLE_ID,
        backend="librosa",
        backend_version="0.10.2",
        analyzed_at=datetime(2026, 10, 21, tzinfo=UTC),
        duration_s=3.0,
        sample_rate=22050,
        bpm=0.0,
        bpm_confidence=0.0,
        key_camelot="8A",
        key_openkey="8m",
        key_confidence=0.0,
        energy=4,
        features_blob={
            "bpm_status": "too_short",
            "bpm_reason": "too short for a tempo: 3.0 s of audio, the tempo estimator needs at least 8 s",
        },
    )


def test_analyze_event_carries_the_named_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] an unmeasured record is upserted [then] its analyze event names the status, not bpm 0 alone."""
    path = tmp_path / "state.db"
    upsert_record(_too_short_record(), db_path=path)
    conn = sqlite3.connect(path)
    try:
        (payload_json,) = conn.execute(
            "SELECT payload_json FROM analysis_events WHERE event_type = 'analyze'"
        ).fetchone()
        (mirrored,) = conn.execute(
            "SELECT payload_json FROM events WHERE kind = 'analyze'"
        ).fetchone()
    finally:
        conn.close()
    payload = json.loads(payload_json)
    assert payload["bpm"] == 0.0
    assert payload["bpm_status"] == "too_short"
    assert "3.0 s" in payload["bpm_reason"]
    assert json.loads(mirrored) == payload


def test_tracks_listing_accepts_the_named_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a too_short track is listed [then] GET /tracks and /tracks/index serve it, not 500."""
    from fastapi.testclient import TestClient

    from apps.webui.server.app import create_app
    from apps.webui.server.sqlite_backend import SqliteBackend

    state_path = tmp_path / "state.db"
    conn = state_db.open_rw(state_path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        writer.upsert_track(
            stable_id=STABLE_ID,
            stable_id_tier="inferred",
            title="Three Second Loop",
            artists=["DJ Fixture"],
            album=None,
            isrc=None,
            duration_ms=3000,
            file_path=str(tmp_path / "absent.wav"),
        )
    finally:
        writer.close()
        conn.close()
    upsert_record(_too_short_record(), db_path=state_path)
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent-master.db")
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "wf-cache")

    app = create_app()
    app.state.backend = SqliteBackend(state_path)
    app.state.state_db_path = str(state_path)
    app.state.analysis_db_path = str(state_path)
    with TestClient(app) as client:
        listed = client.get("/api/v1/tracks")
        indexed = client.get("/api/v1/tracks/index")

    assert listed.status_code == 200, listed.text
    (item,) = [row for row in listed.json()["items"] if row["stable_id"] == STABLE_ID]
    assert item["bpm_status"] == "too_short"
    assert indexed.status_code == 200, indexed.text
    (index_row,) = [row for row in indexed.json()["items"] if row["stable_id"] == STABLE_ID]
    assert index_row["bpm_status"] == "too_short"
