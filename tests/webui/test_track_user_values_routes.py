"""HTTP set, list and revert of your own track field values (issue #7880).

[if] a value is set via HTTP [then] list and revert reach it, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.deps import get_read_state, get_write_state
from apps.webui.server.routes import library_org, track_user_values

pytestmark = pytest.mark.requirement("LIBM-16964")

HEADERS = {"X-Undo-Session": "route-test"}
PATH = "/tracks/track-1/user-values"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    path = tmp_path / "state.db"
    conn = state_db.open_rw(path)
    (tmp_path / "machine-id").write_text("a" * 32, encoding="utf-8")
    writer = StateWriter(conn, FakeEventBus(), actor="seed")
    writer.upsert_track(
        stable_id="track-1",
        stable_id_tier="inferred",
        title="Imported",
        artists=["Artist"],
        album=None,
        isrc=None,
        duration_ms=10_000,
        file_path=None,
    )
    writer.set_field("track-1", "bpm", 124.0, source="rekordbox", modified_at="2026-11-25T10:00:00+00:00")
    writer.close()
    conn.close()
    app = FastAPI()
    app.state.state_db_path = path
    app.include_router(library_org.router)
    app.include_router(track_user_values.router)
    app.dependency_overrides[get_read_state] = lambda: None
    app.dependency_overrides[get_write_state] = lambda: None
    yield TestClient(app)


def test_set_list_and_revert_round_trip(client: TestClient) -> None:
    made = client.put(f"{PATH}/bpm", headers=HEADERS, json={"value": 128})
    assert made.status_code == 200, made.text
    assert made.json()["row"]["value"] == 128.0
    assert made.json()["row"]["set_by"] == "route-test"
    assert made.json()["undo_id"]

    listed = client.get(PATH).json()["rows"]
    assert [(row["field"], row["value"], row["stored_value"]) for row in listed] == [("bpm", 128.0, 124.0)]

    reverted = client.delete(f"{PATH}/bpm", headers=HEADERS)
    assert reverted.status_code == 200, reverted.text
    assert client.get(PATH).json()["rows"] == []


def test_a_key_in_any_notation_is_stored_as_camelot(client: TestClient) -> None:
    made = client.put(f"{PATH}/key", headers=HEADERS, json={"value": "Am"})
    assert made.status_code == 200, made.text
    assert made.json()["row"]["value"] == "8A"


@pytest.mark.parametrize(("field", "value"), [("rating", 5), ("bpm", "fast"), ("key", "not a key")])
def test_a_bad_field_or_value_is_422(client: TestClient, field: str, value: object) -> None:
    response = client.put(f"{PATH}/{field}", headers=HEADERS, json={"value": value})
    assert response.status_code == 422, f"if {field}={value!r} is accepted then broken"
    assert response.json()["detail"]["error"] == "VALIDATION"


def test_an_unknown_track_or_missing_value_is_404(client: TestClient) -> None:
    unknown = client.put("/tracks/nope/user-values/bpm", headers=HEADERS, json={"value": 120})
    assert unknown.status_code == 404
    missing = client.delete(f"{PATH}/genre", headers=HEADERS)
    assert missing.status_code == 404


def test_writes_require_an_undo_session(client: TestClient) -> None:
    assert client.put(f"{PATH}/bpm", json={"value": 128}).status_code == 422
