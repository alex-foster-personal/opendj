"""Shell navigation HTTP contract (issue #2866, AGENT-12)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes.shell import router as shell_router
from apps.webui.server.routes.state import router as state_router


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(shell_router, prefix="/api/v1")
    app.include_router(state_router, prefix="/api/v1")
    return TestClient(app)


@pytest.mark.requirement("PLATFORM-14737")
def test_post_navigate_accepts_performance_route() -> None:
    """[if] a supported performance route is requested [then] navigate accepts 202 with an id, [else stop]."""
    with _client() as client:
        response = client.post("/api/v1/shell/navigate", json={"route": "/performance"})

    assert response.status_code == 202
    body = response.json()
    assert body["accepted"] is True
    assert body["route"] == "/performance"
    assert isinstance(body["id"], str) and body["id"]


def test_post_navigate_logs_the_request(caplog: pytest.LogCaptureFixture) -> None:
    """issue #2879: agent-native parity - the toast has a log counterpart."""
    with caplog.at_level("INFO", logger="apps.webui.server.routes.shell"):
        with _client() as client:
            posted = client.post("/api/v1/shell/navigate", json={"route": "/performance"})

    navigate_id = posted.json()["id"]
    assert any("/performance" in record.message and navigate_id in record.message for record in caplog.records)


def test_pending_poll_does_not_consume() -> None:
    with _client() as client:
        posted = client.post("/api/v1/shell/navigate", json={"route": "/performance"})
        first = client.get("/api/v1/shell/navigate/pending")
        second = client.get("/api/v1/shell/navigate/pending")

    pending = posted.json()
    assert first.json() == {"pending": {"id": pending["id"], "route": "/performance"}}
    assert second.json() == first.json()


def test_ack_clears_pending_when_id_matches() -> None:
    with _client() as client:
        posted = client.post("/api/v1/shell/navigate", json={"route": "/performance"})
        navigate_id = posted.json()["id"]
        acked = client.post("/api/v1/shell/navigate/ack", json={"id": navigate_id})
        pending = client.get("/api/v1/shell/navigate/pending")

    assert acked.status_code == 200
    assert acked.json() == {"acknowledged": True}
    assert pending.json() == {"pending": None}


def test_ack_returns_404_on_id_mismatch() -> None:
    with _client() as client:
        client.post("/api/v1/shell/navigate", json={"route": "/performance"})
        response = client.post("/api/v1/shell/navigate/ack", json={"id": "wrong-id"})

    assert response.status_code == 404


def test_last_post_wins_pending_slot() -> None:
    with _client() as client:
        first = client.post("/api/v1/shell/navigate", json={"route": "/performance"})
        second = client.post("/api/v1/shell/navigate", json={"route": "/performance/preload1"})
        pending = client.get("/api/v1/shell/navigate/pending")

    assert first.json()["id"] != second.json()["id"]
    assert pending.json()["pending"]["route"] == "/performance/preload1"


@pytest.mark.requirement("PLATFORM-14737")
def test_unsupported_shell_route_returns_typed_refusal() -> None:
    """[if] a caller requests an unsupported shell route [then] the API returns typed 422 refusal, [else stop]."""
    with _client() as client:
        response = client.post("/api/v1/shell/navigate", json={"route": "/library"})
        pending = client.get("/api/v1/shell/navigate/pending")

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail
    assert "performance" in detail
    assert pending.json() == {"pending": None}


@pytest.mark.parametrize(
    "route",
    [
        "",
        "performance",
        "//evil.example/performance",
        "https://evil.example/performance",
        "/library",
    ],
)
def test_disallowed_routes_return_422(route: str) -> None:
    with _client() as client:
        response = client.post("/api/v1/shell/navigate", json={"route": route})

    assert response.status_code == 422


def test_shell_navigate_then_mirror_open_integration() -> None:
    """POST navigate -> shell poll -> performance mirror registration."""
    with _client() as client:
        posted = client.post("/api/v1/shell/navigate", json={"route": "/performance"})
        navigate_id = posted.json()["id"]
        pending = client.get("/api/v1/shell/navigate/pending").json()["pending"]
        assert pending["id"] == navigate_id
        client.put(
            "/api/v1/state/ui-mirror",
            json={"client_open": True, "context_state": "running"},
        )
        acked = client.post("/api/v1/shell/navigate/ack", json={"id": navigate_id})
        mirror = client.get("/api/v1/state/ui-mirror")

    assert acked.status_code == 200
    assert mirror.status_code == 200
    assert mirror.json()["client_open"] is True


@pytest.mark.requirement("PLATFORM-14738")
def test_shell_poll_emits_pending_route_for_attached_consumer() -> None:
    """[if] route posted with shell polling [then] pending event carries that route, [else stop]."""
    route = "/performance/preload1"
    with _client() as client:
        posted = client.post("/api/v1/shell/navigate", json={"route": route})
        event = client.get("/api/v1/shell/navigate/pending")

    assert posted.status_code == 202
    body = posted.json()
    assert body["accepted"] is True
    pending = event.json()
    assert pending == {
        "pending": {"id": body["id"], "route": route},
    }


@pytest.mark.requirement("PLATFORM-14738")
def test_pending_poll_reports_null_when_no_navigation_queued() -> None:
    """[if] no shell client is attached [then] pending poll reports pending null, [else stop]."""
    with _client() as client:
        response = client.get("/api/v1/shell/navigate/pending")

    assert response.status_code == 200
    assert response.json() == {"pending": None}


@pytest.mark.requirement("PLATFORM-14738")
def test_second_navigate_post_emits_new_pending_event() -> None:
    """[if] a second route request follows [then] pending event is new not a replay, [else stop]."""
    with _client() as client:
        first = client.post("/api/v1/shell/navigate", json={"route": "/performance"})
        first_event = client.get("/api/v1/shell/navigate/pending").json()["pending"]
        second = client.post(
            "/api/v1/shell/navigate",
            json={"route": "/performance/preload1"},
        )
        second_event = client.get("/api/v1/shell/navigate/pending").json()["pending"]

    assert first.status_code == second.status_code == 202
    assert first_event["id"] == first.json()["id"]
    assert second_event["id"] == second.json()["id"]
    assert first_event["id"] != second_event["id"]
    assert second_event == {
        "id": second.json()["id"],
        "route": "/performance/preload1",
    }
    assert first_event["route"] != second_event["route"]
