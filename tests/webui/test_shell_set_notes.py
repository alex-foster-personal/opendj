"""Typed Set notes pad commands on the desktop shell broker."""

from __future__ import annotations

from fastapi.testclient import TestClient

from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server import shell_commands
from apps.webui.server.shell_set_notes import SHELL_SET_NOTES_PATH


def _client() -> tuple[TestClient, shell_commands._ShellCommandBroker]:
    app = create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        enable_cors=False,
        mount_frontend=False,
    )
    broker = app.state.shell_command_broker
    return TestClient(app), broker


def test_typed_pad_command_is_claimed_and_reports_applied_state() -> None:
    """[if] an agent requests pad open [then] the shell applies it through the typed broker, [else stop]"""
    client, broker = _client()
    response = client.post(SHELL_SET_NOTES_PATH, json={"type": "set-notes-pad-open", "open": True})
    assert response.status_code == 202, response.text
    command_id = response.json()["command_id"]
    pending = client.get(f"{SHELL_SET_NOTES_PATH}/{command_id}").json()
    assert pending["state"] == "pending"
    claimed = client.get("/api/v1/commands/next", params={"consumer": "shell"})
    assert claimed.json() == {
        "id": command_id,
        "kind": "shell",
        "command": {"type": "set-notes-pad-open", "open": True},
    }
    assert client.get(f"{SHELL_SET_NOTES_PATH}/{command_id}").json()["state"] == "claimed"
    result = client.post(
        f"/api/v1/commands/{command_id}/result",
        json={"status": "succeeded", "outcome": "applied", "applied": {"open": True, "dark": False}},
    )
    assert result.status_code == 202, result.text
    completed = client.get(f"{SHELL_SET_NOTES_PATH}/{command_id}").json()
    assert completed == {
        "command_id": command_id,
        "state": "succeeded",
        "outcome": "applied",
        "error": None,
        "enqueued_at_utc": completed["enqueued_at_utc"],
        "claimed_at_utc": completed["claimed_at_utc"],
        "completed_at_utc": completed["completed_at_utc"],
        "applied": {"open": True, "dark": False},
    }


def test_pad_command_validation_is_strict_and_unknown_family_ids_are_hidden() -> None:
    """[if] a pad command is malformed or from another shell family [then] it is refused, [else stop]"""
    client, broker = _client()
    for body in (
        {"type": "set-notes-pad-open", "open": "true"},
        {"type": "set-notes-dark-paper", "dark": False, "extra": True},
        {"type": "unknown", "open": True},
    ):
        assert client.post(SHELL_SET_NOTES_PATH, json=body).status_code == 422
    capture_id = broker.enqueue_capture({"type": "capture-still"})
    assert client.get(f"{SHELL_SET_NOTES_PATH}/{capture_id}").status_code == 404


def test_unclaimed_pad_command_expires_and_is_not_replayed() -> None:
    """[if] no shell claims a pad command before its deadline [then] status fails and replay is refused, [else stop]"""
    client, broker = _client()
    command_id = client.post(SHELL_SET_NOTES_PATH, json={"type": "set-notes-dark-paper", "dark": True}).json()[
        "command_id"
    ]
    broker.pending[command_id].expires_monotonic = 0.0
    body = client.get(f"{SHELL_SET_NOTES_PATH}/{command_id}").json()
    assert body["state"] == "failed"
    assert body["outcome"] == "refused"
    assert client.get("/api/v1/commands/next", params={"consumer": "shell"}).json() is None


def test_failed_pad_command_is_visible_through_the_real_status_route() -> None:
    """[if] the shell refuses a typed pad command [then] status reports failed, [else stop]"""
    client, _ = _client()
    command_id = client.post(SHELL_SET_NOTES_PATH, json={"type": "set-notes-dark-paper", "dark": True}).json()[
        "command_id"
    ]
    claimed = client.get("/api/v1/commands/next", params={"consumer": "shell"}).json()
    assert claimed["id"] == command_id
    assert (
        client.post(
            f"/api/v1/commands/{command_id}/result",
            json={"status": "failed", "outcome": "refused", "error": "localStorage denied"},
        ).status_code
        == 202
    )
    status = client.get(f"{SHELL_SET_NOTES_PATH}/{command_id}").json()
    assert status["state"] == "failed"
    assert status["outcome"] == "refused"
    assert status["error"] == "localStorage denied"
