"""HTTP: the Set notes pad's on-screen state, GET/PUT /api/v1/set-notes-pad (SETNOTE-16252).

[if] an agent PUTs open/scope/size [then] GET answers it and the window is told (set_notes @pad), [else stop].
[if] the window reports its own state (source ui) [then] GET answers it and nothing is echoed back, [else stop].
[if] a scope is malformed, a size is under the pad minimum, or nothing is given [then] 422 and the state is unchanged, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.set_notes import pad
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.webui.set_notes_test_db import init_empty_state_db

pytestmark = pytest.mark.requirement("SETNOTE-16252")

PAD = "/api/v1/set-notes-pad"


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    seen: list[tuple[str, Any]] = []
    monkeypatch.setattr(pad, "publish", lambda topic, payload: seen.append((topic, payload)))
    return seen


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    db_path = tmp_path / "state.db"
    init_empty_state_db(db_path)
    app = create_app(
        backend=SqliteBackend(db_path),
        state_db_path=str(db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as c:
        yield c
    playlist_write.close_store(app)


def test_default_is_closed_scratch_not_reported(client: TestClient) -> None:
    """[if] nothing has written the pad since start [then] GET answers closed, scratch, reported_by_ui false, [else stop]."""
    body = client.get(PAD).json()
    assert (body["open"], body["scope"], body["reported_by_ui"]) == (False, "scratch", False)


def test_agent_show_scope_and_size_is_published(client: TestClient, published: list[tuple[str, Any]]) -> None:
    """[if] an agent opens playlist:42 at 500x400 [then] GET answers it and set_notes @pad is published once, [else stop]."""
    put = client.put(PAD, json={"open": True, "scope": "playlist:42", "w": 500, "h": 400})
    assert put.status_code == 200, put.text
    body = client.get(PAD).json()
    assert (body["open"], body["scope"], body["w"], body["h"]) == (True, "playlist:42", 500, 400)
    assert published == [("library.changed", {"kind": "set_notes", "ids": ["@pad"]})]


def test_partial_put_keeps_the_rest(client: TestClient, published: list[tuple[str, Any]]) -> None:
    """[if] a later PUT gives only x, y [then] open, scope and size stay as they were, [else stop]."""
    client.put(PAD, json={"open": True, "scope": "scratch", "w": 300, "h": 200})
    body = client.put(PAD, json={"x": 40, "y": 50}).json()
    assert (body["open"], body["scope"], body["x"], body["y"], body["w"], body["h"]) == (
        True,
        "scratch",
        40,
        50,
        300,
        200,
    )


def test_ui_report_is_kept_and_not_echoed(client: TestClient, published: list[tuple[str, Any]]) -> None:
    """[if] the window reports open with source ui [then] reported_by_ui turns true and nothing is published, [else stop]."""
    body = client.put(PAD, json={"open": True, "scope": "playlist_set:7", "source": "ui"}).json()
    assert body["reported_by_ui"] is True and body["scope"] == "playlist_set:7"
    assert published == []


@pytest.mark.parametrize(
    "payload",
    [{"scope": "nope:1"}, {"w": 100}, {"h": 10}, {}, {"source": "ui"}],
)
def test_bad_writes_are_422_and_change_nothing(
    client: TestClient, published: list[tuple[str, Any]], payload: dict[str, Any]
) -> None:
    """[if] the scope is malformed, w or h under the minimum, or no field is given [then] 422 and GET is unchanged, [else stop]."""
    before = client.get(PAD).json()
    assert client.put(PAD, json=payload).status_code == 422
    assert client.get(PAD).json() == before
    assert published == []


def test_notes_routes_still_answer(client: TestClient) -> None:
    """[if] the pad router is mounted beside the notes [then] GET /set-notes/scratch is still the notes route (404 unsaved), [else stop]."""
    assert client.get("/api/v1/set-notes/scratch").status_code == 404
