"""STANDALONE-03: empty analysis cells state why they are empty.

[if] no track_fields bpm and no own beatgrid [then] bpm_status+reason, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.analysis import selection
from apps.analysis.lanes import LaneResult
from apps.analysis.record import AnalysisRecord
from apps.analysis.store import upsert_record
from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.app import create_app
from apps.webui.server.rb_vendor_pkg.track_rows import build_track_rows
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("STANDALONE-03")

STABLE_ID = "b" * 40
MAPPED_SID = "c" * 40
BPM = 121.0
FINGERPRINT = "sha256:" + "cd" * 32


def _beatgrid_record(stable_id: str) -> AnalysisRecord:
    beats = [{"t": round(index * 0.5, 5), "n": (index % 4) + 1, "bpm": BPM} for index in range(8)]
    payload = {
        "beats": beats,
        "bpm": BPM,
        "bpm_confidence": 0.9,
        "octave_reason": "in_band",
        "first_downbeat_s": 0.0,
        "tempo_changes": [],
        "static_grid_untrusted": False,
        "beats_per_bar": 4,
        "beats_per_bar_status": "unmeasured",
    }
    return AnalysisRecord(
        stable_id=stable_id,
        backend="own_beatgrid.backfill",
        backend_version="1.0.0",
        analyzed_at=datetime.now(UTC),
        duration_s=32.0,
        sample_rate=44100,
        bpm=BPM,
        bpm_confidence=0.9,
        key_camelot="",
        key_openkey="",
        key_confidence=0.0,
        energy=0,
        producer="backfill",
        producer_version="1.0.0",
        uses_model=False,
        model_sha256=None,
        decode_fingerprint=FINGERPRINT,
        lanes={"beatgrid": LaneResult(status="ok", payload=payload)},
    )


@pytest.fixture(autouse=True)
def _reset_toggles() -> Iterator[None]:
    selection.reset_toggles()
    yield
    selection.reset_toggles()


def _seed_unmapped_track(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state_path = tmp_path / "state.db"
    conn = state_db.open_rw(state_path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        writer.upsert_track(
            stable_id=STABLE_ID,
            stable_id_tier="inferred",
            title="Empty BPM",
            artists=[],
            album=None,
            isrc=None,
            duration_ms=60_000,
            file_path=str(tmp_path / "t.wav"),
        )
    finally:
        writer.close()
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent-master.db")
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "wf-cache")
    return state_path


def test_empty_bpm_row_carries_status_and_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] no track_fields bpm and no own beatgrid [then] bpm_status+reason, [else stop]."""
    state_path = _seed_unmapped_track(tmp_path, monkeypatch)
    track = SqliteBackend(state_path).get_track(STABLE_ID)
    row = build_track_rows([track])[0]
    assert row["bpm"] is None
    assert row["bpm_status"] == "missing"
    assert row["bpm_reason"]


def test_get_tracks_serves_bpm_status_for_unmapped_empty_cell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] GET /tracks omits bpm_status for an empty cell [then] fail, [else stop].

    Mutation check: drop bpm_status from TrackListItemOut assembly in
    ``routes/tracks._listing_items`` and this test goes red. Playlist rows
    already carried the field via TrackRowOut; All Tracks did not.
    """
    state_path = _seed_unmapped_track(tmp_path, monkeypatch)
    app = create_app()
    app.state.backend = SqliteBackend(state_path)
    app.state.state_db_path = str(state_path)
    app.state.analysis_db_path = str(state_path)
    with TestClient(app) as client:
        response = client.get("/api/v1/tracks")
    assert response.status_code == 200, response.text
    (item,) = [row for row in response.json()["items"] if row["stable_id"] == STABLE_ID]
    assert item["bpm"] is None
    assert item["bpm_status"] == "missing"
    assert item["bpm_reason"]
    assert item["key_status"] == "missing"
    assert item["key_reason"]
    assert item["loudness_status"] == "missing"


def test_own_record_with_rbx_effective_reports_available_not_selected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] own ok record exists but rbx effective [then] available-not-selected, [else stop]."""
    state_path = tmp_path / "state.db"
    conn = state_db.open_rw(state_path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        writer.upsert_track(
            stable_id=STABLE_ID,
            stable_id_tier="inferred",
            title="Own not selected",
            artists=[],
            album=None,
            isrc=None,
            duration_ms=60_000,
            file_path=str(tmp_path / "t.wav"),
        )
    finally:
        writer.close()
        conn.close()
    upsert_record(_beatgrid_record(STABLE_ID), db_path=state_path)
    selection.set_toggle("beatgrid", "rbx")
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    track = SqliteBackend(state_path).get_track(STABLE_ID)
    row = build_track_rows([track])[0]
    assert row["bpm_status"] == "available-not-selected"
    assert row["bpm_reason"] is not None
    assert "beatgrid" in row["bpm_reason"].lower()


def test_compact_listing_wire_omits_ok_and_stock_missing_reason() -> None:
    """[if] listing status is ok or a stock reason [then] JSON omits it, [else stop]."""
    from apps.webui.server.models import compact_listing_analysis_wire

    out = compact_listing_analysis_wire(
        {
            "bpm": 128.0,
            "bpm_status": "ok",
            "bpm_reason": None,
            "key_status": "missing",
            "key_reason": "key not analyzed",
            "loudness_status": "missing",
            "loudness_reason": "no own analysis record for this lane yet",
            "title": "keep",
        }
    )
    assert "bpm_status" not in out
    assert "bpm_reason" not in out
    assert out["key_status"] == "missing"
    assert "key_reason" not in out
    assert out["loudness_status"] == "missing"
    assert out["loudness_reason"] == "no own analysis record for this lane yet"
    assert out["title"] == "keep"


def test_compact_listing_wire_keeps_ok_the_value_cannot_prove() -> None:
    """[if] ok is omitted where no served value proves it [then] fail, [else stop].

    Mutation check: restore the unconditional ``status == "ok"`` pop in
    ``compact_listing_analysis_wire`` and this goes red. An omitted status
    beside an empty value reads the same as a server that dropped the field.
    """
    from apps.webui.server.models import compact_listing_analysis_wire

    out = compact_listing_analysis_wire(
        {
            "bpm": None,
            "bpm_status": "ok",
            "key": "8A",
            "key_status": "ok",
            "loudness_status": "ok",
        }
    )
    assert out["bpm_status"] == "ok"
    assert "key_status" not in out
    assert out["loudness_status"] == "ok"


def test_compact_listing_wire_keeps_ok_beside_an_empty_string() -> None:
    """[if] ok is omitted beside an empty-string value [then] fail, [else stop].

    Mutation check: test the value with ``is not None`` alone and this goes
    red. The browser counts an empty string as no value, so an omitted status
    there would be rebuilt as failed.
    """
    from apps.webui.server.models import compact_listing_analysis_wire

    out = compact_listing_analysis_wire({"key": "", "key_status": "ok", "bpm": 0.0, "bpm_status": "ok"})
    assert out["key_status"] == "ok"
    assert "bpm_status" not in out
