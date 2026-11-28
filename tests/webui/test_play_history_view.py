"""GET /api/v1/history, GET /api/v1/history/{day} and POST /history/{day}/playlist (issue #9745).

[if] plays are logged across nights [then] History lists them per 06:00 night and saves one as a playlist, [else stop].

Regression one-liners:
  - if the days list is not newest first then the History rail list is in the wrong order
  - if a 02:00 play lands on the next date then a set past midnight splits in two
  - if save-as-playlist drops a repeat or reorders plays then the saved set is not what was played
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.shared.state import play_log
from apps.shared.state.sync_stamp import canonical_from
from apps.webui.server.playlist_store import PlaylistStore
from apps.webui.server.routes import play_history
from apps.webui.server.routes.play_history import router as history_router
from apps.webui.server.sqlite_backend import make_backend
from tests.webui.test_track_plays import LOCAL, MAPPED, REMOVED, _master, _state

pytestmark = pytest.mark.requirement("PLAYS-14344")

LONDON = "Europe/London"


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    master, state = tmp_path / "master.plain.db", tmp_path / "state.db"
    _master(master)
    _state(state)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", master)
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    return SimpleNamespace(master=master, state=state)


@pytest.fixture
def client(paths: SimpleNamespace) -> Iterator[TestClient]:
    app = FastAPI()
    app.state.backend = make_backend()
    app.state.state_db_path = paths.state
    app.include_router(history_router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client
    store = getattr(app.state, "playlist_store", None)
    if store is not None:
        store.close()


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> str:
    return canonical_from(datetime(year, month, day, hour, minute, tzinfo=UTC))


def _seed(state: Path, plays: list[tuple[str, str, str]]) -> None:
    """Insert ``(stable_id, play_id, ts)`` plays (London is UTC+0 in January)."""
    conn = state_db.open_rw(state)
    try:
        for stable_id, play_id, ts in plays:
            payload = play_log.play_payload(play_id=play_id, audible_s=90.0, deck=1, duration_ms=200_000)
            conn.execute(
                "INSERT INTO events(ts, kind, stable_id, payload_json, actor) VALUES (?, ?, ?, ?, ?)",
                (ts, play_log.PLAY_KIND, stable_id, json.dumps(payload), "test"),
            )
        conn.commit()
    finally:
        conn.close()


def _friday_and_saturday(state: Path) -> None:
    _seed(
        state,
        [
            (MAPPED, "fri-1-play", _utc(2026, 1, 16, 22, 30)),
            (LOCAL, "fri-2-play", _utc(2026, 1, 17, 1, 15)),
            (MAPPED, "fri-3-play", _utc(2026, 1, 17, 5, 59)),
            (LOCAL, "sat-1-play", _utc(2026, 1, 17, 23, 0)),
        ],
    )


def test_history_lists_days_newest_first_with_counts(client: TestClient, paths: SimpleNamespace) -> None:
    """[if] two nights hold plays [then] GET /history lists both newest first with counts, [else stop]."""
    _friday_and_saturday(paths.state)
    response = client.get("/api/v1/history", params={"tz": LONDON})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rollover_hour"] == play_log.HISTORY_DAY_ROLLOVER_HOUR
    assert body["days"] == [{"date": "2026-01-17", "count": 1}, {"date": "2026-01-16", "count": 3}]


def test_history_day_returns_plays_in_order_with_played_at(client: TestClient, paths: SimpleNamespace) -> None:
    """[if] a night holds three plays [then] GET /history/{day} returns them in play order with played_at, [else stop]."""
    _friday_and_saturday(paths.state)
    response = client.get("/api/v1/history/2026-01-16", params={"tz": LONDON})
    assert response.status_code == 200, response.text
    plays = response.json()["plays"]
    assert [play["play_id"] for play in plays] == ["fri-1-play", "fri-2-play", "fri-3-play"]
    assert [play["position"] for play in plays] == [1, 2, 3]
    assert plays[0]["played_at"] == _utc(2026, 1, 16, 22, 30)
    assert plays[0]["source"] == play_log.OPENDJ_SOURCE


def test_history_day_boundary_is_six_local_not_midnight(client: TestClient, paths: SimpleNamespace) -> None:
    """[if] a set runs 22:30 to 05:59 then a play at 06:00 [then] the set is one day and 06:00 starts the next, [else stop]."""
    _friday_and_saturday(paths.state)
    _seed(paths.state, [(LOCAL, "sat-early-play", _utc(2026, 1, 17, 6, 0))])
    friday = client.get("/api/v1/history/2026-01-16", params={"tz": LONDON}).json()
    saturday = client.get("/api/v1/history/2026-01-17", params={"tz": LONDON}).json()
    assert len(friday["plays"]) == 3
    assert [play["play_id"] for play in saturday["plays"]] == ["sat-early-play", "sat-1-play"]
    assert "06:00" in (play_history.__doc__ or "") and "rekordbox splits History by session" in (
        play_history.__doc__ or ""
    )


def test_history_empty_day_is_empty_list_and_bad_tz_is_422(client: TestClient) -> None:
    """[if] a day has no plays or tz is unknown [then] empty list 200 and BAD_TZ 422, [else stop]."""
    empty = client.get("/api/v1/history/2026-01-16", params={"tz": LONDON})
    assert empty.status_code == 200 and empty.json()["plays"] == []
    assert client.get("/api/v1/history").json()["days"] == []
    bad = client.get("/api/v1/history", params={"tz": "Mars/Base"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "BAD_TZ"


def test_save_history_day_as_playlist_keeps_play_order(client: TestClient, paths: SimpleNamespace) -> None:
    """[if] a night is saved as a playlist [then] a normal playlist holds its tracks in play order, repeats kept, [else stop]."""
    _friday_and_saturday(paths.state)
    response = client.post("/api/v1/history/2026-01-16/playlist", params={"tz": LONDON}, json={})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "History 2026-01-16"
    assert body["track_count"] == 3 and body["skipped"] == []
    store = PlaylistStore(paths.state)
    try:
        row = store.get_playlist_row(body["playlist_id"])
    finally:
        store.close()
    assert list(row.items) == [MAPPED, LOCAL, MAPPED]
    assert row.forbid_duplicates is False


def test_save_history_day_skips_removed_tracks_and_takes_name(client: TestClient, paths: SimpleNamespace) -> None:
    """[if] a night holds a track since removed [then] the save leaves it out, reports it and uses the given name, [else stop]."""
    _seed(
        paths.state,
        [(REMOVED, "gone-1-play", _utc(2026, 1, 16, 21, 0)), (LOCAL, "kept-1-play", _utc(2026, 1, 16, 22, 0))],
    )
    response = client.post(
        "/api/v1/history/2026-01-16/playlist", params={"tz": LONDON}, json={"name": "Friday warm-up"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Friday warm-up"
    assert body["track_count"] == 1 and body["skipped"] == [REMOVED]


def test_save_empty_history_day_is_404_and_creates_nothing(client: TestClient, paths: SimpleNamespace) -> None:
    """[if] an empty night is saved [then] 404 NO_PLAYS and no playlist row appears, [else stop]."""
    response = client.post("/api/v1/history/2026-01-16/playlist", params={"tz": LONDON}, json={})
    assert response.status_code == 404 and response.json()["detail"]["code"] == "NO_PLAYS"
    conn = sqlite3.connect(str(paths.state))
    try:
        count = conn.execute("SELECT COUNT(*) FROM playlists").fetchone()[0]
    finally:
        conn.close()
    assert count == 0
