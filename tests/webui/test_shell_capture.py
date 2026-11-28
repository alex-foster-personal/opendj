"""Window capture routes on the shell command bus (``opendj capture``).

Requirements: apps/webui/server/shell_capture.py docstring.

[if] the capture route queues a bad request, drops the shell's record, or lets an unclaimed capture fire later [then] fail, [else stop].
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server import shell_commands
from apps.webui.server.shell_capture import (
    SHELL_CAPTURE_PATH,
    add_shell_capture_routes,
)
from apps.webui.server.shell_commands import install_shell_command_broker

pytestmark = pytest.mark.requirement("AGENT-16000")


def _client() -> tuple[TestClient, shell_commands._ShellCommandBroker]:
    app = FastAPI()
    broker = install_shell_command_broker(app)
    add_shell_capture_routes(app)
    return TestClient(app), broker


def test_still_enqueues_one_capture_command() -> None:
    """[if] a still is requested with an absolute .png path [then] one capture-still
    shell command is enqueued with that path [else stop]"""
    client, broker = _client()
    response = client.post(SHELL_CAPTURE_PATH, json={"mode": "still", "out_path": "/Users/x/a.png", "scale": 2})
    assert response.status_code == 202, response.text
    command_id = response.json()["command_id"]
    claimed = broker.claim()
    assert claimed == (
        command_id,
        {"type": "capture-still", "mode": "still", "out_path": "/Users/x/a.png", "scale": 2.0},
    )


def test_frames_enqueue_carries_seconds_and_fps() -> None:
    """[if] frames are requested [then] the shell command carries dir, seconds and fps [else stop]"""
    client, broker = _client()
    response = client.post(
        SHELL_CAPTURE_PATH, json={"mode": "frames", "out_dir": "/Users/x/clip", "seconds": 12, "fps": 15}
    )
    assert response.status_code == 202, response.text
    claimed = broker.claim()
    assert claimed is not None
    assert claimed[1] == {
        "type": "capture-frames",
        "mode": "frames",
        "out_dir": "/Users/x/clip",
        "scale": None,
        "seconds": 12.0,
        "fps": 15,
    }


def test_bad_requests_are_refused_and_enqueue_nothing() -> None:
    """[if] the path is relative or not .png, or frames lack seconds [then] 422 and
    nothing is enqueued [else stop]"""
    client, broker = _client()
    bad = [
        {"mode": "still", "out_path": "shots/a.png"},
        {"mode": "still", "out_path": "/Users/x/a.jpg"},
        {"mode": "still", "out_path": "/Users/x/a.png", "scale": 9},
        {"mode": "frames", "out_dir": "/Users/x/clip", "fps": 15},
        {"mode": "frames", "out_dir": "/Users/x/clip", "seconds": 500, "fps": 15},
        {"mode": "frames", "out_dir": "/Users/x/clip", "seconds": 5, "fps": 60},
        {"mode": "video", "out_path": "/Users/x/a.png"},
    ]
    for body in bad:
        assert client.post(SHELL_CAPTURE_PATH, json=body).status_code == 422, body
    assert broker.pending_count() == 0


def test_status_returns_the_shell_capture_record() -> None:
    """[if] the shell posts a captured result [then] the status route returns it [else stop]"""
    client, broker = _client()
    command_id = client.post(SHELL_CAPTURE_PATH, json={"mode": "still", "out_path": "/Users/x/a.png"}).json()[
        "command_id"
    ]
    assert client.get(f"{SHELL_CAPTURE_PATH}/{command_id}").json()["state"] == "pending"
    broker.claim()
    record = {"kind": "captured", "mode": "still", "path": "/Users/x/a.png", "width": 3456, "height": 2234, "scale": 2}
    broker.complete(command_id, {"status": "succeeded", "outcome": "captured", "capture": record})
    body = client.get(f"{SHELL_CAPTURE_PATH}/{command_id}").json()
    assert body["state"] == "succeeded"
    assert body["outcome"] == "captured"
    assert body["capture"] == record
    assert client.get(f"{SHELL_CAPTURE_PATH}/nope").status_code == 404


def test_unclaimed_capture_expires_with_a_reason() -> None:
    """[if] no shell claims a capture within the TTL [then] it fails naming the app
    window and is never handed out later [else stop]"""
    client, broker = _client()
    command_id = client.post(SHELL_CAPTURE_PATH, json={"mode": "still", "out_path": "/Users/x/a.png"}).json()[
        "command_id"
    ]
    broker.pending[command_id].expires_monotonic = 0.0
    assert broker.claim() is None
    body = client.get(f"{SHELL_CAPTURE_PATH}/{command_id}").json()
    assert body["state"] == "failed"
    assert "app window" in body["error"]
