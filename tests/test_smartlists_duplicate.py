"""LIBMX-04: POST /api/v1/smartlists/{id}/duplicate regression tests (issue #2445)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from tests.test_smartlists_route import (
    _BPM_RULE,
    _create_smartlist,
    _make_client,
)

pytest_plugins = ["tests.test_smartlists_route"]


def _events_after(path, cursor=0):
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute("SELECT id, kind, payload_json FROM events WHERE id > ? ORDER BY id", (cursor,)).fetchall()
        return [(event_id, kind, json.loads(payload)) for event_id, kind, payload in rows]
    finally:
        conn.close()


@pytest.mark.requirement("LIBMX-04")
def test_duplicate_smartlist_default_name(client, state_db_path):
    """[if] POST duplicate [then] 201 with same rule and '(copy)' name, [else stop]."""
    sid = _create_smartlist(state_db_path, "source", _BPM_RULE)
    cursor = _events_after(state_db_path)[-1][0]
    r = client.post(f"/api/v1/smartlists/{sid}/duplicate")
    assert r.status_code == 201
    body = r.json()
    assert body["id"] != sid
    assert body["name"] == "source (copy)"
    assert body["rule"] == _BPM_RULE
    events = _events_after(state_db_path, cursor)
    assert [(kind, payload) for _, kind, payload in events] == [
        ("smartlist.create", {"id": body["id"], "name": "source (copy)"})
    ]

    listed = client.get("/api/v1/smartlists")
    ids = {row["id"] for row in listed.json()}
    assert ids == {sid, body["id"]}


@pytest.mark.requirement("LIBMX-04")
def test_duplicate_smartlist_custom_name(client, state_db_path):
    """[if] POST duplicate with name override [then] override is honored, [else stop]."""
    sid = _create_smartlist(state_db_path, "src", _BPM_RULE)
    r = client.post(
        f"/api/v1/smartlists/{sid}/duplicate",
        json={"name": "custom copy"},
    )
    assert r.status_code == 201
    assert r.json()["name"] == "custom copy"


@pytest.mark.requirement("LIBMX-04")
def test_duplicate_unknown_id_404(client):
    """[if] unknown source id [then] 404 SMARTLIST_NOT_FOUND, [else stop]."""
    r = client.post("/api/v1/smartlists/nope/duplicate")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "SMARTLIST_NOT_FOUND"


@pytest.mark.requirement("LIBMX-04")
def test_duplicate_tombstoned_source_404(client, state_db_path):
    """[if] source is tombstoned [then] 404 SMARTLIST_NOT_FOUND, [else stop]."""
    sid = _create_smartlist(state_db_path, "gone", _BPM_RULE)
    assert client.delete(f"/api/v1/smartlists/{sid}").status_code == 204
    r = client.post(f"/api/v1/smartlists/{sid}/duplicate")
    assert r.status_code == 404


@pytest.mark.requirement("LIBMX-04")
def test_duplicate_peer_lock_503(client, state_db_path):
    """[if] peer lock held [then] 503 and no extra row, [else stop]."""
    sid = _create_smartlist(state_db_path, "locked-src", _BPM_RULE)
    before = client.get("/api/v1/smartlists").json()
    with _make_client(
        state_db_path,
        lock_status_fn=lambda: {"holder": "other-host"},
    ) as locked_client:
        r = locked_client.post(f"/api/v1/smartlists/{sid}/duplicate")
    assert r.status_code == 503
    after = client.get("/api/v1/smartlists").json()
    assert len(after) == len(before)


@pytest.mark.requirement("LIBMX-04")
def test_duplicate_openapi_documents_route(client):
    """[if] OpenAPI is dumped [then] duplicate route returns 201, [else stop]."""
    spec = client.get("/openapi.json").json()
    op = spec["paths"]["/api/v1/smartlists/{smartlist_id}/duplicate"]["post"]
    assert "201" in op["responses"]
