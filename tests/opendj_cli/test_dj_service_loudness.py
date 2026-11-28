"""AGENT-31 end to end: a live propose reads each track's LUFS from state.db and returns a numeric trim_db.

The single-track read is the REAL webui route (``create_app``) over a real
``state.db`` whose loudness rows are written by the analysis store the way
``apps/loudness`` backfill lands them. Only ``/anlz`` (the beat grid) is served
from fixtures, and the page is the fake from ``test_dj_service``.

[if] both tracks have loudness in state.db [then] trim_db = out - in, numeric [else stop].
[if] one track has no loudness row [then] trim_db is null with a reason naming it [else stop].
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.analysis import store as analysis_store
from apps.analysis.lanes import LaneResult
from apps.analysis.record import AnalysisRecord
from apps.opendj_cli.dj_service import DjService
from apps.webui.server import rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, Track
from tests.autodj.fixtures import anlz_payload
from tests.opendj_cli.test_dj_service import ORIGIN, FakePage
from tests.webui.testclient_host import TEST_HOST_BASE_URL

STAMP = "2026-10-27T00:00:00Z"
DECODE_FINGERPRINT = "sha256:" + "66" * 32


def _loudness_record(stable_id: str, lufs: float) -> AnalysisRecord:
    return AnalysisRecord(
        stable_id=stable_id, backend="own_loudness.backfill", backend_version="1.0.0",
        analyzed_at=datetime(2026, 10, 27, tzinfo=UTC), duration_s=240.0, sample_rate=44100,
        bpm=128.0, bpm_confidence=0.9, key_camelot="8A", key_openkey="1m", key_confidence=0.8,
        energy=5, energy_source="inferred", producer="backfill", producer_version="1.0.0",
        uses_model=False, model_sha256=None, decode_fingerprint=DECODE_FINGERPRINT,
        lanes={"loudness": LaneResult(status="ok", payload={
            "integrated_lufs": lufs, "true_peak_dbtp": -0.3, "loudness_range_lu": 6.0, "rms_db": -12.0,
        })},
    )


def _state_db(tmp_path: Path, lufs: dict[str, float]) -> Path:
    path = tmp_path / "state" / "state.db"
    path.parent.mkdir(parents=True)
    conn = analysis_store.open_conn(path)
    for sid in ("trk-out", "trk-in"):
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, created_at, updated_at) VALUES (?, 'inferred', ?, ?, ?)",
            (sid, sid, STAMP, STAMP),
        )
    for sid, value in lufs.items():
        analysis_store.upsert_record(_loudness_record(sid, value), conn=conn)
    conn.commit()
    conn.close()
    return path


def _service(tmp_path: Path, lufs: dict[str, float], monkeypatch: pytest.MonkeyPatch) -> DjService:
    monkeypatch.setattr(rb_vendor, "playlist_order_index", dict)
    backend = InMemoryBackend()
    for sid in ("trk-out", "trk-in"):
        backend.seed_track(Track(stable_id=sid, title=sid, artist="Fixture", bpm=128.0, key="8A", created_at=STAMP, updated_at=STAMP))
    app = create_app(backend=backend, state_db_path=str(_state_db(tmp_path, lufs)), hostname="test-host")
    client = TestClient(app, base_url=TEST_HOST_BASE_URL)

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/anlz"):
            return httpx.Response(200, json=anlz_payload(path.split("/")[4], bpm=128.0))
        real = client.get(path)  # the real single-track route over the fixture state.db
        return httpx.Response(real.status_code, content=real.content, headers={"content-type": "application/json"})

    return DjService(origin=ORIGIN, client_factory=FakePage(out_bar=100.0), transport=httpx.MockTransport(handle))  # type: ignore[arg-type]


def test_a_live_propose_returns_a_numeric_trim_from_state_db_loudness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proposals = _service(tmp_path, {"trk-out": -9.9, "trk-in": -8.7}, monkeypatch).propose("trk-in")["proposals"]
    assert proposals
    for row in proposals:
        assert row["plan"]["in"]["trim_db"] == pytest.approx(-1.2)
        assert row["plan"]["in"]["trim_reason"] == (
            "match -8.7 to -9.9 LUFS: -1.2 dB; true peak unknown; the live mirror carries no auto_gain, so the match assumes 0 dB"
        )


def test_a_track_without_loudness_gives_no_trim_and_names_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proposals = _service(tmp_path, {"trk-out": -9.9}, monkeypatch).propose("trk-in")["proposals"]
    assert proposals
    for row in proposals:
        assert row["plan"]["in"]["trim_db"] is None
        assert "trk-in loudness unknown (no loudness analysis for this track" in row["plan"]["in"]["trim_reason"]
