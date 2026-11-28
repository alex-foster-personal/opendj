"""A logged play can carry the recording's session_id (issue #10389).

[if] a posted session_id is lost, a play without one gains the key, or a bad one is stored [then] History cannot open the recording, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.shared.state import play_log
from apps.webui.server.routes.track_plays import router
from apps.webui.server.sqlite_backend import make_backend

pytestmark = pytest.mark.requirement("PLAYS-15907")

SID = "e" * 40


@pytest.fixture
def state_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "state.db"
    conn = state_db.open_rw(path)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, created_at, updated_at) "
            "VALUES (?, 'inferred', 'track', '2026-01-01', '2026-01-01')",
            (SID,),
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    return path


@pytest.fixture
def client(state_path: Path) -> Iterator[TestClient]:
    app = FastAPI()
    app.state.backend = make_backend()
    app.state.state_db_path = state_path
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client


def _post(client: TestClient, play_id: str, **extra: object):
    body = {"play_id": play_id, "audible_s": 75.0, "deck": 1, "duration_ms": 200_000, **extra}
    return client.post(f"/api/v1/tracks/{SID}/plays", json=body)


def _payloads(state_path: Path) -> dict[str, dict]:
    conn = state_db.open_ro(state_path)
    try:
        rows = conn.execute("SELECT payload_json FROM events WHERE kind = ?", (play_log.PLAY_KIND,)).fetchall()
    finally:
        conn.close()
    return {payload["play_id"]: payload for payload in (json.loads(r[0]) for r in rows)}


def test_a_play_posted_with_a_session_id_stores_and_reports_it(client: TestClient, state_path: Path) -> None:
    """[if] a play is posted with session_id S1 [then] the stored payload has S1 and GET plays reports it on that play, [else stop]."""
    posted = _post(client, "load-0001", session_id="S1")
    assert posted.status_code == 200, posted.text
    assert _payloads(state_path)["load-0001"]["session_id"] == "S1"
    listed = client.get(f"/api/v1/tracks/{SID}/plays", params={"with_plays": "true"}).json()["plays"]
    assert [(p["play_id"], p["session_id"]) for p in listed] == [("load-0001", "S1")]


def test_a_play_without_a_session_id_stores_no_key(client: TestClient, state_path: Path) -> None:
    """[if] no session_id is sent [then] the payload has no session_id key and the default GET body is unchanged, [else stop]."""
    assert _post(client, "load-0002").status_code == 200
    assert "session_id" not in _payloads(state_path)["load-0002"]
    assert "plays" not in client.get(f"/api/v1/tracks/{SID}/plays").json()
    listed = client.get(f"/api/v1/tracks/{SID}/plays", params={"with_plays": "true"}).json()["plays"]
    assert [(p["play_id"], p["session_id"]) for p in listed] == [("load-0002", None)]


@pytest.mark.parametrize(
    "bad",
    ["", " ", "S 1", "x" * 129, 42, ["S1"]],
    ids=["empty", "space", "inner-space", "too-long", "number", "list"],
)
def test_an_invalid_session_id_is_refused(client: TestClient, state_path: Path, bad: object) -> None:
    """[if] session_id is empty, contains whitespace, is longer than 128 characters or is not a string
    [then] the route answers 422 and stores nothing, [else stop]."""
    assert _post(client, "load-0003", session_id=bad).status_code == 422
    assert _payloads(state_path) == {}
    assert _post(client, "load-0004", session_id="2026-11-16T22-00-00").status_code == 200, "a real session id is taken"
    assert _post(client, "load-0005", session_id="x" * 128).status_code == 200, (
        "128 characters is the limit, not past it"
    )


def test_with_plays_lists_every_play_oldest_first(client: TestClient) -> None:
    """[if] two plays are logged [then] the default GET body has no plays key
    and GET with with_plays=true lists both oldest first, each with its session_id or null, [else stop]."""
    assert _post(client, "load-0010", session_id="S1").status_code == 200
    assert _post(client, "load-0011").status_code == 200
    assert "plays" not in client.get(f"/api/v1/tracks/{SID}/plays").json()
    listed = client.get(f"/api/v1/tracks/{SID}/plays", params={"with_plays": "true"}).json()["plays"]
    assert [(p["play_id"], p["session_id"]) for p in listed] == [("load-0010", "S1"), ("load-0011", None)]
