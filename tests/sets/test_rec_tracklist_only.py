"""SET-12: Tracklist only stays reachable; REC start takes source none.

[if] a tracklist-only start carries a device, is refused, or reports the master tap [then] Tracklist only is no real path, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.sets import rec_cli
from apps.sets.recorder_service import RecorderService
from tests.sets.conftest import mount_sets_router

pytestmark = pytest.mark.requirement("SET-12")


@pytest.fixture
def recorder_client(tmp_path: Path) -> Iterator[tuple[TestClient, RecorderService]]:
    service = RecorderService(
        sets_root=tmp_path / "sets",
        db_path=tmp_path / "sets" / "sets.db",
        capture_enabled=False,
    )
    app = FastAPI()
    app.state.sets_recorder_service = service
    mount_sets_router(app)
    with TestClient(app) as client:
        yield client, service


def test_a_tracklist_only_start_body_carries_no_device() -> None:
    """[if] start_body("none", None, []) runs [then] it returns source none, sources [] and no device_name, [else stop]."""
    assert rec_cli.start_body("none", None, []) == {"session_id": None, "source": "none", "sources": []}


def test_a_device_with_source_none_is_refused_before_http() -> None:
    """[if] start_body("none", "BlackHole 2ch", []) runs [then] it raises RecCommandFailed naming takes no --device-name, [else stop]."""
    with pytest.raises(rec_cli.RecCommandFailed, match="takes no --device-name"):
        rec_cli.start_body("none", "BlackHole 2ch", [])


def test_the_route_starts_tracklist_only_without_the_master_tap_or_audio(
    recorder_client: tuple[TestClient, RecorderService],
) -> None:
    """[if] the start route gets source none [then] it answers 201 active, never reports master, and stop leaves no audio, [else stop]."""
    client, service = recorder_client
    session_id = "2026-11-16T22-00-00"
    body = {"session_id": session_id, "source": "none", "sources": []}
    started = client.post("/api/sets/recorder/start", json=body)
    assert started.status_code == 201, started.text
    assert started.json()["active"] is True
    status = client.get("/api/sets/recorder")
    assert status.status_code == 200, status.text
    assert status.json().get("capture_source") != "master"
    stopped = client.post(f"/api/sets/recorder/{session_id}/stop")
    assert stopped.status_code == 200, stopped.text
    session_dir = service.sets_root / session_id
    assert session_dir.is_dir()
    assert sorted(p.name for p in session_dir.glob("audio_*")) == []
