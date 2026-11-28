"""A hub that ANSWERED with a non-2xx is a refusal, never "unreachable".

Regression (Sun 8 Nov 2026): more than 102 sync rounds on silver were reported
as "hub is unreachable" although the hub had answered HTTP 409, which sent the
user to check the network instead of the refused rows.

[if] the hub answered the sync with a non-2xx [then] the feedback sync route says it refused, naming the status and code, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn

import pytest
from fastapi.testclient import TestClient

from apps.sync_hub import client as sync_client
from apps.sync_hub import maintenance as sync_maintenance
from apps.sync_hub import status as sync_status
from apps.sync_hub.transport import SyncTransportError, refused
from apps.webui.server.app import create_app

pytestmark = pytest.mark.requirement("CLOUDSYNC-15441")

_HUB = "http://127.0.0.1:9"


def _post_sync_raising(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> Any:
    monkeypatch.delenv("MDT_IS_HUB", raising=False)
    monkeypatch.delenv(sync_status.SCHEDULER_ENV, raising=False)
    monkeypatch.setenv(sync_status.ENDPOINT_ENV, _HUB)

    def _raise(*_args: object, **_kwargs: object) -> NoReturn:
        raise error

    monkeypatch.setattr(sync_maintenance, "sync", _raise)
    data_dir = tmp_path / "data"
    app = create_app(
        state_db_path=str(sync_client.state_db_path(data_dir)),
        hostname="refused-host",
        version="9.9.9-test",
        mount_frontend=False,
        enable_cors=False,
    )
    app.state.data_dir = data_dir
    with TestClient(app) as http:
        return http.post("/api/v1/feedback/sync")


def test_a_hub_answering_409_is_refused_not_unreachable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the hub answers HTTP 409 with a detail.code [then] the route answers 502 FEEDBACK_SYNC_HUB_REFUSED naming 409 and the code, never "unreachable", [else stop]."""
    error = refused("push", 409, '{"detail": {"code": "SYNC_ROW_REJECTED"}}')
    response = _post_sync_raising(tmp_path, monkeypatch, error)
    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "FEEDBACK_SYNC_HUB_REFUSED"
    assert "409" in detail["message"]
    assert "SYNC_ROW_REJECTED" in detail["message"]
    assert "unreachable" not in detail["message"].lower()


def test_a_hub_that_cannot_be_reached_is_still_unreachable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the hub cannot be reached at all (status_code None) [then] the route still answers 503 FEEDBACK_SYNC_HUB_UNREACHABLE, [else stop]."""
    error = SyncTransportError("hello -> connection refused")
    response = _post_sync_raising(tmp_path, monkeypatch, error)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "FEEDBACK_SYNC_HUB_UNREACHABLE"


def test_a_wire_version_refusal_is_still_a_version_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the hub refuses the wire version [then] the route still answers 502 SyncVersionMismatch, [else stop]."""
    error = refused("hello", 409, '{"detail": {"code": "SYNC_WIRE_VERSION"}}')
    response = _post_sync_raising(tmp_path, monkeypatch, error)
    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "FEEDBACK_SYNC_FAILED"
    assert detail["message"].startswith("SyncVersionMismatch")
