"""PLAY-5884: per-member beat-grid presence for the playlist-tracks listing.

Regression lines:
  - [if] a member has usable downbeats [then] beatgrid_presence says True, [else stop].
  - [if] a member has empty downbeats or no analysis row [then] it says False, [else stop].
  - [if] a member of the library is not in the asked set [then] it is not read, [else stop].
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.analysis.record import AnalysisRecord
from apps.analysis.store import upsert_record
from apps.shared.state.db import open_rw as open_state_rw
from apps.webui.server.library_readiness import beatgrid_presence

pytestmark = pytest.mark.requirement("PLAY-5884")


def _seed(state_db: Path, sid: str, downbeats: list[float] | None) -> None:
    """Insert one tracks row and, unless ``downbeats`` is None, one legacy analysis record."""
    conn = sqlite3.connect(state_db)
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, "
        "duration_ms, file_path, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (sid, "inferred", sid, "[]", 60_000, f"/Users/dev/{sid}.mp3", "2026-08-28T00:00:00Z", "2026-08-28T00:00:00Z"),
    )
    conn.commit()
    conn.close()
    if downbeats is None:
        return
    upsert_record(
        AnalysisRecord(
            stable_id=sid,
            backend="librosa+madmom",
            backend_version="test-1.0",
            analyzed_at=datetime(2026, 4, 17, tzinfo=UTC),
            duration_s=60.0,
            sample_rate=44100,
            bpm=120.0,
            bpm_confidence=0.9,
            key_camelot="8A",
            key_openkey="8m",
            key_confidence=0.9,
            energy=6,
            onsets_s=[0.25 + i * 1.9 for i in range(30)],
            downbeats_s=downbeats,
            features_blob={"rms": [0.1] * 400, "rms_hop": 512},
        ),
        db_path=state_db,
    )


def test_beatgrid_presence_marks_gridless_members(tmp_path: Path, monkeypatch) -> None:
    """A gridded member is True, empty-downbeat and unanalysed members are False, others unread."""
    state_db = tmp_path / "state.db"
    open_state_rw(state_db).close()
    monkeypatch.setattr(rb_config, "STATE_DB", state_db)
    monkeypatch.setattr(rb_config, "ANLZ_CACHE_DIR", tmp_path / "anlz-cache")
    _seed(state_db, "gridded", [i * 2.0 for i in range(30)])
    _seed(state_db, "empty", [])
    _seed(state_db, "unanalysed", None)
    _seed(state_db, "outside", [i * 2.0 for i in range(30)])

    presence = beatgrid_presence(state_db, ["gridded", "empty", "unanalysed", "gridded"])

    assert presence == {"gridded": True, "empty": False, "unanalysed": False}
    assert beatgrid_presence(tmp_path / "absent.db", ["gridded"]) == {}
