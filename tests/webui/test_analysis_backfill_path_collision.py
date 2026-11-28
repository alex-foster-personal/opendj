"""Backfill enqueue names a path-collision refusal by its own code (issue #13358, #15568).

[if] the enqueue route answers a path collision as generic queue_refused, or writes a batch [then] these fail, [else stop].
"""

from __future__ import annotations

import sqlite3
import struct
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from apps.analysis import queue_store
from apps.analysis.store import open_conn
from apps.webui.server import app as app_mod

ENQUEUE = "/api/v1/analysis/backfill/enqueue"


def _body(stable_ids: list[str]) -> dict[str, object]:
    """A plan-only enqueue (`drain: false`), so no analysis process ever starts."""
    return {"stable_ids": stable_ids, "lane": "waveform", "backend": "own_waveform.backfill", "drain": False}


def _wav(path: Path) -> Path:
    """A short silent mono WAV, so the path resolves as a real local file."""
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(22_050)
        out.writeframes(struct.pack("<" + "h" * 2205, *([0] * 2205)))
    return path


def _track(conn: sqlite3.Connection, stable_id: str, file_path: str) -> None:
    """One live track row with a stored duration, so no probe runs."""
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, duration_ms, "
        "file_path, created_at, updated_at) VALUES (?, 'inferred', ?, 100, ?, "
        "'2026-11-16T00:00:00Z', '2026-11-16T00:00:00Z')",
        (stable_id, stable_id, file_path),
    )
    conn.commit()


def _client(db: Path) -> TestClient:
    app = app_mod.create_app()
    app.state.analysis_db_path = db
    return TestClient(app)


def _batch_rows(db: Path) -> int:
    conn = open_conn(db)
    try:
        queue_store.ensure_queue_tables(conn)
        return conn.execute("SELECT COUNT(*) FROM analysis_queue_batch").fetchone()[0]
    finally:
        conn.close()


def test_two_ids_on_one_normalized_path_answer_path_collision(tmp_path: Path) -> None:
    """[if] two stable ids resolve to one NFC case-folded path [then] 422 path_collision names both paths, no batch, [else stop]."""
    db = tmp_path / "state.db"
    upper = str(_wav(tmp_path / "Song.wav"))
    lower = str(_wav(tmp_path / "song.wav"))
    conn = open_conn(db)
    _track(conn, "sid_a", upper)
    _track(conn, "sid_b", lower)
    conn.close()

    resp = _client(db).post(ENQUEUE, json=_body(["sid_a", "sid_b"]))

    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "path_collision"
    assert "sid_a" in detail["message"] and "sid_b" in detail["message"]
    for path in {upper, lower}:
        assert path in detail["message"]
    assert _batch_rows(db) == 0


def test_an_unknown_stable_id_stays_queue_refused(tmp_path: Path) -> None:
    """[if] the enqueue is refused for another reason, an unknown stable id [then] the code stays queue_refused, [else stop]."""
    db = tmp_path / "state.db"
    conn = open_conn(db)
    _track(conn, "sid_a", str(_wav(tmp_path / "one.wav")))
    conn.close()

    resp = _client(db).post(ENQUEUE, json=_body(["sid_a", "sid_missing"]))

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "queue_refused"
    assert _batch_rows(db) == 0
