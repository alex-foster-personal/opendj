"""Hermetic tests for GET /api/v1/library/readiness (READY-01).

Path constants and a tmp state.db via real migrations are the seam
(same pattern as tests/webui/test_ingest_routes.py). Production readers
(load_stem_bundle, local_preview_strip, fs_residency.is_materialised,
apps.analysis.store) run for real.

Regression lines:
  - if a broken-link track appears in present or any count then broken
  - if a streaming URI row is counted as present then broken
  - if counts shrink when limit shrinks then broken
  - if a stems directory load_stem_bundle rejects is reported the same as
    a track with no stems directory then broken
  - if sync_compatible is absent on a validateBeatGrid-passing stored grid
    then broken
  - [if] readiness counts include broken-link or streaming tracks [then] fail, [else stop]
  - if unsupported or unparseable stored readiness data answers 500 or ok
    instead of a serializable invalid beatgrid then broken
"""
from __future__ import annotations

import json
import sqlite3
import wave
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.analysis.record import AnalysisRecord
from apps.analysis.store import upsert_record
from apps.analysis_waveform import local_waveform
from apps.cloud import stem_index
from apps.lyrics import cache as lyrics_cache
from apps.lyrics import fetch_verdicts
from apps.lyrics import store as lyric_store
from apps.shared.state.db import open_rw as open_state_rw
from apps.shared.state.writer import StateWriter
from apps.stems import artifacts as stem_artifacts
from apps.vocals import cache as vocal_cache
from apps.webui.server.routes import ingest as ingest_mod
from apps.webui.server.routes import library as library_mod

pytestmark = [pytest.mark.requirement("READY-01"), pytest.mark.requirement("LIBM-16759")]

DURATION_S = 60.0
BPM = 120.0
BAR_S = 240.0 / BPM


@pytest.fixture
def app(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    state_db = data_dir / "state" / "state.db"
    open_state_rw(state_db).close()
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))

    stems_dir = tmp_path / "stems"
    stems_dir.mkdir()
    monkeypatch.setattr(ingest_mod, "CONFIG_PATH", tmp_path / "ingest-config.json")
    monkeypatch.setattr(ingest_mod, "INGEST_INBOX", tmp_path / "_ingest")
    monkeypatch.setattr(ingest_mod, "VOCAL_CACHE_DIR", tmp_path / "vocal-cache")
    monkeypatch.setattr(ingest_mod, "LYRICS_CACHE_DIR", tmp_path / "lyrics-cache")
    monkeypatch.setattr(ingest_mod, "DEFAULT_STEMS_DIR", stems_dir)
    monkeypatch.setattr(ingest_mod, "open_ro", lambda: sqlite3.connect(state_db))
    monkeypatch.setattr(rb_config, "STATE_DB", state_db)
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "local-waveform-cache")
    monkeypatch.setattr(rb_config, "ANLZ_CACHE_DIR", tmp_path / "anlz-cache")

    app = FastAPI()
    app.include_router(ingest_mod.router, prefix="/api/v1")
    app.include_router(library_mod.router, prefix="/api/v1")
    app.state.state_db = state_db
    app.state.state_db_path = state_db
    app.state.stem_roots = (stems_dir,)
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


def _seed_track(app, sid, path, duration_ms=200_000):
    conn = sqlite3.connect(app.state.state_db)
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, "
        "duration_ms, file_path, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (sid, "inferred", f"t-{sid}", "[]", duration_ms, str(path),
         "2026-08-28T00:00:00Z", "2026-08-28T00:00:00Z"),
    )
    conn.commit()
    conn.close()


def _write_analysis(app, sid, *, downbeats: list[float], bpm: float = BPM) -> None:
    onsets = [round(0.25 + i * 1.9, 3) for i in range(30)]
    record = AnalysisRecord(
        stable_id=sid,
        backend="librosa+madmom",
        backend_version="test-1.0",
        analyzed_at=datetime(2026, 4, 17, tzinfo=UTC),
        duration_s=DURATION_S,
        sample_rate=44100,
        bpm=bpm,
        bpm_confidence=0.9,
        key_camelot="8A",
        key_openkey="8m",
        key_confidence=0.9,
        energy=6,
        onsets_s=onsets,
        downbeats_s=downbeats,
        features_blob={"rms": [0.1] * 400, "rms_hop": 512},
    )
    upsert_record(record, db_path=app.state.state_db)


def _write_roformer_bundle(root: Path, stable_id: str) -> None:
    bundle = root / stable_id
    bundle.mkdir(parents=True)
    for part in stem_artifacts.ROFORMER_PARTS:
        with wave.open(str(bundle / f"{part}.wav"), "wb") as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(44_100)
            output.writeframes(b"\x00\x00" * 24)
    (bundle / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "stable_id": stable_id,
                "layout": "roformer2",
                "model": {"name": "roformer", "version": "1"},
                "source": {"path": "/music/source.wav", "sha256": "a" * 64},
                "audio": {"sample_rate": 44_100, "frame_count": 12, "channels": 2},
                "files": {"vocals": "vocals.wav", "instrumental": "instrumental.wav"},
            }
        ),
        encoding="utf-8",
    )


def _write_corrupt_stems(root: Path, stable_id: str) -> None:
    bundle = root / stable_id
    bundle.mkdir(parents=True)
    (bundle / "manifest.json").write_text("{", encoding="utf-8")


def _write_local_strip(sid: str, audio: Path) -> None:
    peaks = np.ones((200, 3), dtype=np.uint8) * 40
    local_waveform._store_peaks(sid, local_waveform._decode_key(audio), peaks)


def _downbeats() -> list[float]:
    return [i * BAR_S for i in range(int(DURATION_S / BAR_S))]


def _assert_count_invariants(body: dict) -> None:
    present = body["present"]
    counts = body["counts"]
    assert body["denominator"] == "present"
    assert body["present"] + body["unreachable"] <= body["total_tracks"]
    assert counts["ready"] + counts["not_ready"] == present
    assert (
        counts["beatgrid_ok"]
        + counts["beatgrid_missing"]
        + counts["beatgrid_invalid"]
        == present
    )
    assert counts["waveform_ok"] + counts["waveform_missing"] == present
    assert (
        counts["stems_ready"] + counts["stems_missing"] + counts["stems_corrupt"]
        == present
    )
    assert counts["sync_compatible"] + counts["sync_incompatible"] == present
    assert counts["has_analysis"] + counts["missing_analysis"] == present
    completeness = body["completeness"]
    assert completeness["denominator"] == "present"
    assert completeness["present"] == present
    for axis in ("hq_stems", "lyric_match"):
        assert sum(completeness[axis].values()) == present
    assert completeness["complete"] + completeness["incomplete"] == present


def test_broken_link_is_absent_from_present_and_counts(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    other = tmp_path / "other.mp3"
    other.write_bytes(b"y" * 4096)
    _seed_track(app, "aaa", real)
    _seed_track(app, "bbb", other)
    _seed_track(app, "ccc", tmp_path / "gone.mp3")
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    assert body["present"] == 2
    assert body["unreachable"] == 1
    assert body["total_tracks"] == 3
    ids = {item["stable_id"] for item in body["items"]}
    assert ids == {"aaa", "bbb"}
    assert "ccc" not in ids


def test_streaming_uri_is_excluded_from_present(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _seed_track(app, "tid", "tidal:abc123")
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    assert body["present"] == 1
    assert body["total_tracks"] == 2
    assert body["items"][0]["stable_id"] == "aaa"


def test_present_with_no_artifacts_is_not_ready(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    body = client.get("/api/v1/library/readiness").json()
    _assert_count_invariants(body)
    assert body["counts"]["not_ready"] == 1
    assert body["counts"]["beatgrid_missing"] == 1
    item = body["items"][0]
    assert item["stable_id"] == "aaa"
    assert item["beatgrid"] == "missing"
    assert item["waveform_preview"] == "missing"
    assert item["stems"] == "missing"
    assert item["sync_compatible"] is False
    assert item["sync_reason"] == "no_beatgrid"
    assert item["has_analysis"] is False
    assert item["gaps"] == ["beatgrid", "waveform", "stems", "sync", "analysis"]
    beatgrid = client.get("/api/v1/library/readiness?axis=beatgrid").json()
    assert [row["stable_id"] for row in beatgrid["items"]] == ["aaa"]
    assert beatgrid["counts"]["beatgrid_missing"] == 1


def test_downbeats_yield_ok_beatgrid_and_sync_compatible(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _write_analysis(app, "aaa", downbeats=_downbeats())
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    item = body["items"][0]
    assert item["beatgrid"] == "ok"
    assert item["sync_compatible"] is True
    assert item["sync_reason"] is None
    assert item["has_analysis"] is True
    assert item["analysis_backend"] == "librosa+madmom"
    assert item["analysis_version"] == "test-1.0"
    assert "beatgrid" not in item["gaps"]
    assert "sync" not in item["gaps"]


def test_empty_downbeats_are_beatgrid_missing(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _write_analysis(app, "aaa", downbeats=[])
    body = client.get("/api/v1/library/readiness?axis=all").json()
    item = body["items"][0]
    assert item["has_analysis"] is True
    assert item["beatgrid"] == "missing"
    assert item["sync_compatible"] is False
    assert item["sync_reason"] == "no_beatgrid"


def test_valid_stem_bundle_is_ready(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _write_roformer_bundle(Path(app.state.stem_roots[0]), "aaa")
    body = client.get("/api/v1/library/readiness?axis=all").json()
    assert body["items"][0]["stems"] == "ready"
    assert body["counts"]["stems_ready"] == 1


def test_invalid_stems_dir_is_corrupt_on_readiness_and_coverage(
    client, app, tmp_path
):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _write_corrupt_stems(Path(app.state.stem_roots[0]), "aaa")
    body = client.get("/api/v1/library/readiness?axis=all").json()
    item = body["items"][0]
    assert item["stems"] == "corrupt"
    assert "stems" in item["gaps"]
    assert body["counts"]["stems_corrupt"] == 1
    assert body["counts"]["stems_missing"] == 0
    coverage = client.get("/api/v1/ingest/coverage").json()
    assert coverage["corrupt"]["stems"] == 1
    assert coverage["missing"]["stems"] == 1


def test_local_waveform_strip_is_ok(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _write_local_strip("aaa", real)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    assert body["items"][0]["waveform_preview"] == "ok"
    assert body["counts"]["waveform_ok"] == 1


def test_limit_caps_items_not_counts(client, app, tmp_path):
    for name in ("a", "b", "c"):
        path = tmp_path / f"{name}.mp3"
        path.write_bytes(b"x" * 4096)
        _seed_track(app, name, path)
    body = client.get("/api/v1/library/readiness?limit=1").json()
    _assert_count_invariants(body)
    assert len(body["items"]) == 1
    assert body["counts"]["not_ready"] == 3
    assert body["present"] == 3


def test_axis_stems_corrupt_lists_only_corrupt_tracks(client, app, tmp_path):
    good = tmp_path / "good.mp3"
    good.write_bytes(b"x" * 4096)
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"y" * 4096)
    _seed_track(app, "missing-stems", good)
    _seed_track(app, "corrupt-stems", bad)
    _write_corrupt_stems(Path(app.state.stem_roots[0]), "corrupt-stems")
    body = client.get("/api/v1/library/readiness?axis=stems_corrupt").json()
    _assert_count_invariants(body)
    assert [item["stable_id"] for item in body["items"]] == ["corrupt-stems"]
    assert body["counts"]["stems_corrupt"] == 1
    assert body["counts"]["stems_missing"] == 1


def test_axis_all_lists_every_present_track(client, app, tmp_path):
    for name in ("a", "b"):
        path = tmp_path / f"{name}.mp3"
        path.write_bytes(b"x" * 4096)
        _seed_track(app, name, path)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    assert len(body["items"]) == body["present"] == 2


def test_playable_ready_track_has_empty_gaps(client, app, tmp_path):
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _write_analysis(app, "aaa", downbeats=_downbeats())
    _write_roformer_bundle(Path(app.state.stem_roots[0]), "aaa")
    _write_local_strip("aaa", real)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    item = body["items"][0]
    assert item["beatgrid"] == "ok"
    assert item["waveform_preview"] == "ok"
    assert item["stems"] == "ready"
    assert item["sync_compatible"] is True
    assert item["has_analysis"] is True
    assert item["gaps"] == []
    assert body["counts"]["ready"] == 1
    not_ready = client.get("/api/v1/library/readiness").json()
    assert not_ready["items"] == []
    assert not_ready["counts"]["ready"] == 1


def test_unknown_axis_is_422(client):
    response = client.get("/api/v1/library/readiness?axis=stutter")
    assert response.status_code == 422


def test_present_when_only_track_location_is_materialised(client, app, tmp_path):
    real = tmp_path / "mirror.mp3"
    real.write_bytes(b"x" * 4096)
    foreign = str(tmp_path / "unmounted" / "ghost.mp3")
    sid = "f" * 40

    conn = open_state_rw(app.state.state_db)
    writer = StateWriter(conn, actor="test-readiness")
    try:
        writer.upsert_track(
            stable_id=sid,
            stable_id_tier="inferred",
            title="mirrored",
            artists=["X"],
            album=None,
            isrc=None,
            duration_ms=200_000,
            file_path=foreign,
        )
        writer.upsert_track_location(
            stable_id=sid,
            kind="local",
            role="primary",
            file_path=str(real),
        )
    finally:
        writer.close()
        conn.close()

    _write_roformer_bundle(Path(app.state.stem_roots[0]), sid)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    assert body["present"] == 1
    assert body["unreachable"] == 0
    item = body["items"][0]
    assert item["stable_id"] == sid
    assert item["file_path"] == str(real)
    assert item["stems"] == "ready"


def _point_canonical_beatgrid_at(app, sid: str, record_json: str) -> None:
    """Overwrite the stored record and point the beatgrid canonical lane at it."""
    conn = sqlite3.connect(app.state.state_db)
    conn.execute(
        "UPDATE analysis SET record_json = ? WHERE stable_id = ?", (record_json, sid)
    )
    conn.execute(
        "INSERT OR REPLACE INTO analysis_canonical "
        "(stable_id, lane, backend, backend_version, updated_at) "
        "VALUES (?, 'beatgrid', 'librosa+madmom', 'test-1.0', ?)",
        (sid, "2026-11-13T00:00:00Z"),
    )
    conn.commit()
    conn.close()


def _unsupported_status_record(sid: str) -> str:
    """A stored record whose beatgrid lane carries a status the contract never writes."""
    return json.dumps(
        {
            "stable_id": sid,
            "backend": "librosa+madmom",
            "backend_version": "test-1.0",
            "analyzed_at": "2026-04-17T00:00:00+00:00",
            "duration_s": DURATION_S,
            "sample_rate": 44100,
            "bpm": BPM,
            "bpm_confidence": 0.9,
            "key_camelot": "8A",
            "key_openkey": "8m",
            "key_confidence": 0.9,
            "energy": 6,
            "onsets_s": [],
            "downbeats_s": _downbeats(),
            "lanes": {
                "beatgrid": {
                    "status": "bogus",
                    "payload": {"beats": [{"n": 1, "bpm": BPM, "t": 0.0}]},
                }
            },
        }
    )


@pytest.mark.parametrize(
    "record_json",
    ["unsupported_status", "{not json"],
    ids=["unsupported-status", "malformed-json"],
)
def test_malformed_canonical_beatgrid_is_invalid_not_500(
    client, app, tmp_path, record_json: str
) -> None:
    """Unsupported or unparseable readiness data degrades to invalid, never 500 or ok."""
    real = tmp_path / "real.mp3"
    real.write_bytes(b"x" * 4096)
    _seed_track(app, "aaa", real)
    _write_analysis(app, "aaa", downbeats=_downbeats())
    raw = _unsupported_status_record("aaa") if record_json == "unsupported_status" else record_json
    _point_canonical_beatgrid_at(app, "aaa", raw)
    response = client.get("/api/v1/library/readiness?axis=all")
    assert response.status_code == 200
    body = response.json()
    _assert_count_invariants(body)
    item = body["items"][0]
    assert item["beatgrid"] == "invalid"
    assert item["sync_compatible"] is False
    assert item["sync_reason"] == "invalid_grid"
    assert "beatgrid" in item["gaps"]
    assert "sync" in item["gaps"]
    assert body["counts"]["beatgrid_invalid"] == 1
    assert body["counts"]["ready"] == 0
    json.dumps(body)


def _expect_completeness(app: FastAPI, enabled: bool = True) -> None:
    with sqlite3.connect(app.state.state_db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO library_completeness_config "
            "(id, expect_hq_stems_and_lyric_match, seeded_at) VALUES (1, ?, ?)",
            (int(enabled), "2026-11-22T00:00:00Z"),
        )


def _verdict(app: FastAPI, sid: str, verdict: str, override: str | None = None) -> None:
    conn = open_state_rw(app.state.state_db)
    try:
        lyric_store.upsert_verdict(
            conn, stable_id=sid, verdict=verdict, coverage_pct=None, source="test",
            language_iso3=None, n_words=None, n_lines=None, pct_witness_red=None,
            pipeline_version="test-1", words_content_hash=None,
            computed_at="2026-11-22T00:00:00Z", resurrect=False,
        )
        if override is not None:
            lyric_store.set_override(conn, stable_id=sid, override=override, note="test")
    finally:
        conn.close()


def _lyrics(app: FastAPI, sid: str, *, identity: str | None = None, source: str = "lrclib",
            text: str = "We are singing in the morning light") -> None:
    data_dir = app.state.state_db.parent.parent
    lyrics_cache.write(
        lyrics_cache.cache_path(data_dir, sid),
        lyrics_cache.Lyrics(identity or sid, source, (lyrics_cache.LyricLine(0, text),)),
    )


def _vocals(app: FastAPI, sid: str, audio: Path, coverage: float) -> Path:
    # Synthetic worker output exercises the real cache writer and signature reader.
    path = vocal_cache.cache_path(app.state.state_db.parent.parent, sid)
    vocal_cache.write_entry(path, {
        "schema": vocal_cache.VOCAL_CACHE_SCHEMA,
        "source": vocal_cache.VOCAL_CACHE_SOURCE,
        "fps": 2.0, "duration_s": 120.0, "coverage_pct": coverage,
        "regions": [], "params": {},
    }, audio)
    return path


def _present(app: FastAPI, tmp_path: Path, sid: str = "aaa") -> Path:
    audio = tmp_path / f"{sid}.mp3"
    audio.write_bytes(b"audio" * 1024)
    _seed_track(app, sid, audio)
    return audio


def test_completeness_done_and_live_flag_controls_readiness(client, app, tmp_path):
    """[if] both artifacts validate [then] both axes are done, [else stop]."""
    audio = _present(app, tmp_path)
    _write_analysis(app, "aaa", downbeats=_downbeats())
    _write_roformer_bundle(app.state.stem_roots[0], "aaa")
    _write_local_strip("aaa", audio)
    # The disabled flag preserves legacy readiness despite missing lyrics.
    body = client.get("/api/v1/library/readiness?axis=all").json()
    assert body["completeness"]["enabled"] is False
    assert body["counts"]["ready"] == 1
    _expect_completeness(app)
    body = client.get("/api/v1/library/readiness").json()
    assert body["counts"]["not_ready"] == 1
    assert body["items"][0]["gaps"] == ["lyric_match"]
    assert len(client.get("/api/v1/library/readiness?axis=lyric_match").json()["items"]) == 1
    _lyrics(app, "aaa")
    before = app.state.state_db.read_bytes()
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    assert body["items"][0]["completeness"] == {
        "hq_stems": {"state": "done", "reason": None},
        "lyric_match": {"state": "done", "reason": None},
    }
    assert body["items"][0]["gaps"] == []
    assert body["counts"]["ready"] == body["completeness"]["complete"] == 1
    assert client.get("/api/v1/library/readiness").json()["items"] == []
    assert app.state.state_db.read_bytes() == before


def test_completeness_na_axes_satisfy_enabled_readiness(client, app, tmp_path):
    """[if] both axes are NA [then] neither adds missing work to enabled readiness, [else stop]."""
    audio = _present(app, tmp_path)
    _write_analysis(app, "aaa", downbeats=_downbeats())
    _write_local_strip("aaa", audio)
    _verdict(app, "aaa", "no-lyrics")
    body = client.get("/api/v1/library/readiness?axis=all").json()
    assert body["counts"]["not_ready"] == 1
    assert body["items"][0]["gaps"] == ["stems"]
    _expect_completeness(app)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    assert body["items"][0]["gaps"] == []
    assert body["counts"]["ready"] == body["completeness"]["complete"] == 1
    assert body["counts"]["stems_missing"] == 1
    assert client.get("/api/v1/library/readiness?axis=stems").json()["items"] == []
    assert client.get("/api/v1/library/readiness").json()["items"] == []


@pytest.mark.parametrize("coverage, state", [(12.5, "na"), (12.51, "incomplete"),
                                            (25.0, "incomplete"), (25.01, "incomplete")])
def test_completeness_uses_canonical_coverage_bands(client, app, tmp_path, coverage, state):
    """[if] coverage exceeds the no-lyrics band [then] work stays incomplete, [else stop]."""
    audio = _present(app, tmp_path)
    _vocals(app, "aaa", audio, coverage)
    _expect_completeness(app)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    item = body["items"][0]
    assert item["completeness"]["hq_stems"]["state"] == state
    assert item["completeness"]["lyric_match"]["state"] == state
    assert ("stems" in item["gaps"]) == (state == "incomplete")
    assert ("lyric_match" in item["gaps"]) == (state == "incomplete")
    assert bool(client.get("/api/v1/library/readiness?axis=stems").json()["items"]) == (state == "incomplete")


@pytest.mark.parametrize("override, expected", [("no-lyrics", "na"), ("vocal", "incomplete"),
                                              ("sparse", "incomplete")])
def test_completeness_human_override_wins(client, app, tmp_path, override, expected):
    """[if] a human overrides applicability [then] weaker evidence cannot veto it, [else stop]."""
    audio = _present(app, tmp_path)
    _verdict(app, "aaa", "no-lyrics", override)
    _vocals(app, "aaa", audio, 0.0)
    data_dir = app.state.state_db.parent.parent
    fetch_verdicts.write_verdict(data_dir, fetch_verdicts.FetchVerdict(
        "aaa", "instrumental", "lrclib", None, None, None, None, "2026-11-22T00:00:00Z",
    ))
    if override == "no-lyrics":
        _lyrics(app, "aaa")
    _expect_completeness(app)
    item = client.get("/api/v1/library/readiness?axis=all").json()["items"][0]
    assert item["completeness"]["lyric_match"]["state"] == expected
    assert item["completeness"]["hq_stems"]["state"] == expected


@pytest.mark.parametrize("evidence, expected, reason", [
    ("absent", "incomplete", "missing_lyrics"),
    ("vocal", "incomplete", "missing_lyrics"),
    ("sparse", "incomplete", "missing_lyrics"),
    ("unknown", "incomplete", "missing_lyrics"),
    ("no-lyrics", "na", "no_lyrics"),
    ("tombstone", "incomplete", "missing_lyrics"),
    ("malformed", "incomplete", "corrupt_lyrics"),
    ("identity", "incomplete", "corrupt_lyrics"),
    ("stale_vocals", "incomplete", "missing_lyrics"),
    ("malformed_vocals", "incomplete", "corrupt_vocals"),
    ("hallucinations", "na", "lyrics_terminal"),
    ("instrumental", "na", "lyrics_terminal"),
    ("no_source", "na", "lyrics_terminal"),
    ("no_source_vocal_override", "na", "lyrics_terminal"),
    ("stale_no_source", "incomplete", "missing_lyrics"),
    ("cached", "incomplete", "missing_lyrics"),
])
def test_completeness_requires_real_current_evidence(client, app, tmp_path, evidence, expected, reason):
    """[if] evidence is absent or invalid [then] it never establishes done, [else stop]."""
    audio = _present(app, tmp_path)
    data_dir = app.state.state_db.parent.parent
    if evidence in ("vocal", "sparse", "unknown", "no-lyrics", "tombstone"):
        _verdict(app, "aaa", "no-lyrics" if evidence == "tombstone" else evidence)
        if evidence == "tombstone":
            with sqlite3.connect(app.state.state_db) as conn:
                conn.execute("UPDATE lyric_verdict SET deleted_at = '2026-11-22T00:00:00Z'")
    elif evidence == "malformed":
        path = lyrics_cache.cache_path(data_dir, "aaa")
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
    elif evidence == "identity":
        _lyrics(app, "aaa", identity="bbb")
    elif evidence == "hallucinations":
        _lyrics(app, "aaa", source="asr", text="Thank you for watching")
    elif evidence in ("stale_vocals", "malformed_vocals"):
        path = _vocals(app, "aaa", audio, 0.0)
        if evidence == "stale_vocals":
            audio.write_bytes(b"changed audio")
        else:
            path.write_text("{", encoding="utf-8")
    elif evidence in ("instrumental", "no_source", "no_source_vocal_override", "stale_no_source", "cached"):
        stem_index.save_cached_index(data_dir, {"aaa": {"vocals.flac": "a" * 64}})
        if evidence == "no_source_vocal_override":
            _verdict(app, "aaa", "vocal", "vocal")
        fetch_verdicts.write_verdict(data_dir, fetch_verdicts.FetchVerdict(
            "aaa", "no_source" if evidence in ("stale_no_source", "no_source_vocal_override") else evidence,
            "lrclib", "b" * 64 if evidence == "stale_no_source" else "a" * 64,
            None, None, None, "2026-11-22T00:00:00Z",
        ))
    _expect_completeness(app)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    item = body["items"][0]["completeness"]
    assert item["lyric_match"] == {"state": expected, "reason": reason}
    assert item["hq_stems"]["state"] == ("na" if evidence == "no-lyrics" else "incomplete")


def test_completeness_corruption_and_valid_alternate_bundle(client, app, tmp_path):
    """[if] a secondary bundle validates [then] it wins over a corrupt candidate, [else stop]."""
    _present(app, tmp_path)
    _verdict(app, "aaa", "no-lyrics")
    _expect_completeness(app)
    _write_corrupt_stems(app.state.stem_roots[0], "aaa")
    body = client.get("/api/v1/library/readiness?axis=stems_corrupt").json()
    assert body["items"][0]["completeness"]["hq_stems"] == {
        "state": "incomplete", "reason": "corrupt_bundle",
    }
    assert body["items"][0]["completeness"]["lyric_match"]["state"] == "na"
    alternate = tmp_path / "alternate-stems"
    _write_roformer_bundle(alternate, "aaa")
    app.state.stem_roots = (*app.state.stem_roots, alternate)
    body = client.get("/api/v1/library/readiness?axis=all").json()
    assert body["items"][0]["completeness"]["hq_stems"]["state"] == "done"
    assert body["counts"]["stems_corrupt"] == 0


def test_completeness_remeasures_population_before_limit_and_filters(client, app, tmp_path):
    """[if] audio disappears [then] numerator and named denominator shrink together, [else stop]."""
    first = _present(app, tmp_path, "aaa")
    _present(app, tmp_path, "bbb")
    _seed_track(app, "streaming", "spotify:track:123")
    _seed_track(app, "pathless", "")
    _seed_track(app, "gone", tmp_path / "gone.mp3")
    _present(app, tmp_path, "deleted")
    with sqlite3.connect(app.state.state_db) as conn:
        conn.execute("UPDATE tracks SET deleted_at = '2026-11-22T00:00:00Z' WHERE stable_id = 'deleted'")
    _verdict(app, "aaa", "no-lyrics")
    _expect_completeness(app)
    for axis in ("all", "not_ready", "stems", "lyric_match"):
        body = client.get(f"/api/v1/library/readiness?axis={axis}&limit=1").json()
        _assert_count_invariants(body)
        assert body["present"] == 2
        assert body["completeness"]["complete"] == 1
        assert len(body["items"]) == 1
    first.unlink()
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    assert body["present"] == 1
    assert body["completeness"]["complete"] == 0
    assert body["completeness"]["incomplete"] == 1


def test_empty_completeness_has_explicit_zero_partitions(client):
    """[if] no audio resolves [then] every completeness partition is zero, [else stop]."""
    body = client.get("/api/v1/library/readiness?axis=all").json()
    _assert_count_invariants(body)
    assert body["completeness"]["present"] == 0
