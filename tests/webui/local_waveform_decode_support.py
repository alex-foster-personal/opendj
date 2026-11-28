"""Shared fixtures and helpers for local waveform decode tests. Not a test module."""

from __future__ import annotations

import math
import struct
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.webui.server import rb_vendor
from apps.webui.server.backend import Track
from apps.webui.server.routes.rb_assets import router
from apps.webui.server.sqlite_backend import make_backend

LOCAL_SID = "e" * 40
BROKEN_SID = "f" * 40
GONE_SID = "9" * 40
UNKNOWN_SID = "0" * 40
SAMPLE_RATE_HZ = 44_100
# Deep in the low band, far from the 200 Hz crossover.
TONE_HZ = 60.0
LOUD_S = 2.0
SILENT_S = 2.0
DURATION_MS = int((LOUD_S + SILENT_S) * 1000)


def _write_wav(path: Path, *, loud_s: float, silent_s: float) -> None:
    """A real WAV: ``loud_s`` of a full-scale 60 Hz sine, then digital silence."""
    frames = bytearray()
    for i in range(int(SAMPLE_RATE_HZ * loud_s)):
        value = int(32000 * math.sin(2 * math.pi * TONE_HZ * i / SAMPLE_RATE_HZ))
        frames += struct.pack("<h", value)
    frames += b"\x00\x00" * int(SAMPLE_RATE_HZ * silent_s)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE_HZ)
        handle.writeframes(bytes(frames))


def _insert_local_track(path: Path, stable_id: str, file_path: str) -> None:
    conn = state_db.open_rw(path)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, "
            "file_path, created_at, updated_at) "
            "VALUES (?, 'inferred', ?, ?, '2026-01-01', '2026-01-01')",
            (stable_id, DURATION_MS, file_path),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def audio_file(tmp_path: Path) -> Path:
    path = tmp_path / "imported track.wav"
    _write_wav(path, loud_s=LOUD_S, silent_s=SILENT_S)
    return path


@pytest.fixture
def broken_audio_file(tmp_path: Path) -> Path:
    """Real bytes ffmpeg genuinely cannot decode - not a mocked failure."""
    path = tmp_path / "not really audio.wav"
    path.write_bytes(b"this is not a RIFF header" * 4096)
    return path


@pytest.fixture
def client(
    tmp_path: Path,
    audio_file: Path,
    broken_audio_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    state_path = tmp_path / "state.db"
    _insert_local_track(state_path, LOCAL_SID, str(audio_file))
    _insert_local_track(state_path, BROKEN_SID, str(broken_audio_file))
    _insert_local_track(state_path, GONE_SID, str(tmp_path / "moved away.wav"))
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "local-waveform-cache")
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")

    app = FastAPI()
    app.state.backend = make_backend(state_path)
    app.state.state_db_path = str(state_path)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client


def _anlz(client: TestClient, stable_id: str, points: int = 38400) -> dict:
    response = client.get(f"/api/v1/tracks/{stable_id}/anlz?points={points}")
    assert response.status_code == 200, response.text
    return response.json()


def _row(stable_id: str, file_path: str) -> dict:
    return rb_vendor.build_track_rows([Track(stable_id=stable_id, duration_ms=DURATION_MS, file_path=file_path)])[0]
