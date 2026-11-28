"""HTTP tests for set notes (SETNOTE-6340c), mounted by the web UI from apps.set_notes.http.

[if] a set note is read or written over HTTP [then] 404/rev/409/422 hold, [else stop].
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.set_notes.routes import create_router
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend

from tests.webui.set_notes_test_db import init_empty_state_db

pytestmark = pytest.mark.requirement("SETNOTE-6340c")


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


def _put(client: TestClient, scope: str, base_rev: int, body: str = "# Set"):
    return client.put(
        f"/api/v1/set-notes/{scope}",
        json={"body_md": body, "x": 10, "y": 20, "w": 300, "h": 200, "visible": True, "base_rev": base_rev},
    )


def test_get_missing_is_404(client: TestClient) -> None:
    """[if] no note was saved for a scope [then] GET is 404, [else stop]."""
    r = client.get("/api/v1/set-notes/scratch")
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == {"error": "not_found"}


def test_create_then_get(client: TestClient) -> None:
    """[if] PUT base_rev 0 creates a note [then] GET returns it at rev 1, [else stop]."""
    created = _put(client, "playlist:abc", 0, "hello [[track:T1|A - B]]")
    assert created.status_code == 200, created.text
    assert created.json()["rev"] == 1
    got = client.get("/api/v1/set-notes/playlist:abc")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["body_md"] == "hello [[track:T1|A - B]]"
    assert (body["x"], body["y"], body["w"], body["h"]) == (10, 20, 300, 200)
    assert body["visible"] is True
    assert body["updated_at"].endswith("+00:00")


def test_stale_rev_is_409(client: TestClient) -> None:
    """[if] PUT carries a stale base_rev [then] 409 names the current rev, [else stop]."""
    assert _put(client, "scratch", 0).status_code == 200
    assert _put(client, "scratch", 1, "v2").json()["rev"] == 2
    stale = _put(client, "scratch", 1, "lost")
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == {"error": "stale_rev", "current_rev": 2}
    recreate = _put(client, "scratch", 0, "dup")
    assert recreate.status_code == 409, recreate.text
    assert client.get("/api/v1/set-notes/scratch").json()["body_md"] == "v2"


@pytest.mark.parametrize("scope", ["nope", "playlist_set:abc", "playlist:"])
def test_invalid_scope_is_422(client: TestClient, scope: str) -> None:
    """[if] the scope is not scratch/playlist/playlist_set [then] 422, [else stop]."""
    assert client.get(f"/api/v1/set-notes/{scope}").status_code == 422
    assert _put(client, scope, 0).status_code == 422


def _barrier_calls(calls: list) -> list:
    barrier = threading.Barrier(len(calls))

    def _run(fn):
        barrier.wait()
        return fn()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(_run, fn) for fn in calls]
        return [f.result() for f in futures]


@pytest.mark.requirement("SETNOTE-15019")
def test_concurrent_create_base_rev_zero_is_409(client: TestClient) -> None:
    """[if] two PUTs race on a new scope at base_rev 0 [then] one 409 stale_rev, [else stop]."""
    scope = "playlist:race-create"

    def _create(body: str):
        return _put(client, scope, 0, body)

    first, second = _barrier_calls([lambda: _create("first"), lambda: _create("second")])
    statuses = sorted([first.status_code, second.status_code])
    assert statuses == [200, 409], (first.text, second.text)
    conflict = first if first.status_code == 409 else second
    assert conflict.json()["detail"] == {"error": "stale_rev", "current_rev": 1}
    assert client.get(f"/api/v1/set-notes/{scope}").status_code == 200


@pytest.mark.requirement("SETNOTE-15019")
def test_put_returned_rev_matches_row_after_save(client: TestClient) -> None:
    """[if] PUT saves a note [then] the response rev matches GET, [else stop]."""
    created = _put(client, "scratch", 0, "atomic-readback")
    assert created.status_code == 200, created.text
    assert created.json()["rev"] == 1
    got = client.get("/api/v1/set-notes/scratch")
    assert got.json()["rev"] == created.json()["rev"]
    assert got.json()["body_md"] == "atomic-readback"


def _noop_write_guard() -> None:
    return None


@pytest.fixture
def client_without_state_db() -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(create_router(_noop_write_guard), prefix="/api/v1")
    with TestClient(app) as c:
        yield c


@pytest.mark.requirement("SETNOTE-15019")
def test_missing_state_db_path_is_503(client_without_state_db: TestClient) -> None:
    """[if] state_db_path is unset on GET or PUT [then] 503 STATE_DB_UNAVAILABLE, [else stop]."""
    detail = {"code": "STATE_DB_UNAVAILABLE", "message": "no state database to read"}
    missing_get = client_without_state_db.get("/api/v1/set-notes/scratch")
    assert missing_get.status_code == 503, missing_get.text
    assert missing_get.json()["detail"] == detail
    missing_put = client_without_state_db.put(
        "/api/v1/set-notes/scratch",
        json={"body_md": "x", "visible": True, "base_rev": 0},
    )
    assert missing_put.status_code == 503, missing_put.text
    assert missing_put.json()["detail"] == detail
