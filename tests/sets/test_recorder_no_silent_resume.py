"""SETREC-15677: a recording never resumes by itself after a restart.

[if] the engine restarts while REC runs [then ⛔️] audio is written before the owner answers.
[if] the owner answers continue [then ⛔️] a new set is opened or the gap goes unmarked.
[if] the owner answers stop [then ⛔️] the set stays open or REC stays blocked.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.sets import capture, recording_quality
from apps.sets.master_tap import MASTER_TAP_CHANNEL_STATE
from apps.sets.recorder_service import RecorderConflict, RecorderService
from tests.sets.conftest import mount_sets_router
from tests.sets.test_master_recording_stop import _FakePage, _wav_frames_total

RATE = 48_000
SESSION = "2026-11-16T22-40-09"
REQ = "SETREC-15677"


@pytest.fixture(autouse=True)
def _wav_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    # These tests count WAV segment frames; main's default quality is AAC 192.
    monkeypatch.setattr(recording_quality, "DEFAULT_QUALITY", "wav")


def _tone(frames: int) -> bytes:
    return b"".join(struct.pack("<hh", v, v) for v in (int(9000 * math.sin(i / 7)) for i in range(frames)))


def _service(root: Path) -> RecorderService:
    return RecorderService(
        sets_root=root / "sets",
        db_path=root / "sets" / "sets.db",
        capture_enabled=False,
        list_devices=lambda: [capture.InputDevice(1, "BlackHole 2ch", True)],
    )


@contextmanager
def _engine(root: Path) -> Iterator[tuple[TestClient, RecorderService, _FakePage]]:
    """One engine process: a fresh service read from disk, shut down on exit."""
    service = _service(root)
    app = FastAPI()
    app.state.sets_recorder_service = service
    page = _FakePage(service)
    setattr(app.state, MASTER_TAP_CHANNEL_STATE, page)
    mount_sets_router(app)
    with TestClient(app) as client:
        yield client, service, page


def _pcm(client: TestClient, seq: int, frames: int, stream: str):
    return client.post(
        f"/api/sets/recorder/{SESSION}/master-pcm",
        params={"stream": stream, "seq": seq, "sample_rate": RATE},
        content=_tone(frames),
        headers={"content-type": "application/octet-stream"},
    )


def _record_then_restart(root: Path) -> int:
    with _engine(root) as (client, _service_, _page):
        started = client.post(
            "/api/sets/recorder/start", json={"session_id": SESSION, "source": "master", "sources": []}
        )
        assert started.status_code == 201, started.text
        assert _pcm(client, 0, 4_800, "tab-1").status_code == 204
    return 4_800


def _events(root: Path) -> list[dict]:
    lines = (root / "sets" / SESSION / "timeline.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


@pytest.mark.requirement(REQ)
def test_restart_with_running_recording_writes_nothing_until_answered(tmp_path: Path) -> None:
    """[if] the engine restarts mid-REC and nobody answers [then] no audio is written and REC refuses to start, [else stop]."""
    sent = _record_then_restart(tmp_path)
    session_dir = tmp_path / "sets" / SESSION
    with _engine(tmp_path) as (client, service, page):
        status = client.get("/api/sets/recorder").json()
        assert status["active"] is False
        assert status["continue_pending"]["session_id"] == SESSION
        refused = client.post("/api/sets/recorder/start", json={"source": "master", "sources": []})
        assert refused.status_code == 409
        assert "answer continue or stop" in refused.json()["detail"]
        assert _pcm(client, 1, 4_800, "tab-2").status_code == 409
        assert page.attached == []
        assert _wav_frames_total(session_dir) == sent
        assert [p.name for p in (tmp_path / "sets").iterdir() if p.is_dir()] == [SESSION]
    with _engine(tmp_path) as (client, _service_, _page):
        assert client.get("/api/sets/recorder").json()["continue_pending"]["session_id"] == SESSION


@pytest.mark.requirement(REQ)
def test_continue_appends_to_the_same_set_and_marks_the_gap(tmp_path: Path) -> None:
    """[if] the owner answers continue [then] audio appends to the same set and the timeline marks the gap, [else stop]."""
    sent = _record_then_restart(tmp_path)
    with _engine(tmp_path) as (client, service, page):
        answered = client.post("/api/sets/recorder/continue", json={"answer": "continue"})
        assert answered.status_code == 200, answered.text
        body = answered.json()
        assert (body["active"], body["session_id"], body["continue_pending"]) == (True, SESSION, None)
        assert page.attached == [SESSION]
        assert _pcm(client, 0, 2_400, "tab-2").status_code == 204
        stopped = client.post(f"/api/sets/recorder/{SESSION}/stop")
        assert stopped.status_code == 200, stopped.text
    assert _wav_frames_total(tmp_path / "sets" / SESSION) == sent + 2_400
    [resumed] = [e for e in _events(tmp_path) if e["action"] == "session_resume"]
    gap = resumed["value"]["gap"]
    assert set(gap) == {"interrupted_at", "resumed_at", "gap_s"}
    assert gap["gap_s"] >= 0
    assert not (tmp_path / "sets" / "recorder-interrupted.json").exists()


@pytest.mark.requirement(REQ)
def test_stop_closes_the_set_and_frees_rec(tmp_path: Path) -> None:
    """[if] the owner answers stop [then] the set stays closed with its manifest and REC can start a new set, [else stop]."""
    sent = _record_then_restart(tmp_path)
    with _engine(tmp_path) as (client, service, _page):
        answered = client.post("/api/sets/recorder/continue", json={"answer": "stop"})
        assert answered.status_code == 200, answered.text
        assert (answered.json()["active"], answered.json()["continue_pending"]) == (False, None)
        assert client.post("/api/sets/recorder/continue", json={"answer": "stop"}).status_code == 409
        assert (tmp_path / "sets" / SESSION / "manifest.json").exists()
        assert not [e for e in _events(tmp_path) if e["action"] == "session_resume"]
        assert _wav_frames_total(tmp_path / "sets" / SESSION) == sent
        started = client.post(
            "/api/sets/recorder/start", json={"session_id": "2026-11-16T23-30-00", "source": "none", "sources": []}
        )
        assert started.status_code == 201, started.text


@pytest.mark.requirement(REQ)
def test_answer_is_refused_with_nothing_waiting(tmp_path: Path) -> None:
    """[if] nothing was recording at shutdown [then] the continue answer is refused and nothing is pending, [else stop]."""
    service = _service(tmp_path)
    assert service.continue_pending() is None
    with pytest.raises(RecorderConflict):
        service.answer_continue("continue")


@pytest.mark.requirement(REQ)
def test_auto_start_switch_round_trips(tmp_path: Path) -> None:
    """[if] an agent switches first-play auto REC off [then] the route and a new engine both read it off, [else stop]."""
    with _engine(tmp_path) as (client, _service_, _page):
        assert client.get("/api/sets/recorder/auto-start").json() == {"enabled": True}
        assert client.put("/api/sets/recorder/auto-start", json={"enabled": False}).json() == {"enabled": False}
    with _engine(tmp_path) as (client, _service_, _page):
        assert client.get("/api/sets/recorder/auto-start").json() == {"enabled": False}
