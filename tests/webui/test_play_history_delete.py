"""DELETE /api/v1/history/{day} and play_log.history_day_bounds (PLAYS-10523).

[if] a history day delete runs [then] only plays in the 06:00 window go, [else stop].

Regression one-liners:
  - if plays before 06:00 on day D survive the delete then the boundary is wrong
  - if plays from the next night are removed then the window is too wide
  - if an empty day is 404 then valid empty days break
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.shared.state import play_log
from apps.shared.state.sync_stamp import canonical_from
from apps.webui.server.routes.play_history import router as history_router
from apps.webui.server.routes.track_plays import router as plays_router
from apps.webui.server.sqlite_backend import make_backend
from tests.webui.test_track_plays import MAPPED, RB_PLAYS, VENDOR_ID, _master, _state

pytestmark = pytest.mark.requirement("PLAYS-10523")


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
    app.include_router(plays_router, prefix="/api/v1")
    app.include_router(history_router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client


def _insert_play(conn: sqlite3.Connection, stable_id: str, play_id: str, ts: str) -> None:
    payload = play_log.play_payload(play_id=play_id, audible_s=75.0, deck=1, duration_ms=200_000)
    conn.execute(
        "INSERT INTO events(ts, kind, stable_id, payload_json, actor) VALUES (?, ?, ?, ?, ?)",
        (ts, play_log.PLAY_KIND, stable_id, json.dumps(payload, sort_keys=True, separators=(",", ":")), "test"),
    )


def test_history_day_bounds_london_winter() -> None:
    """[if] Europe/London winter day [then] bounds are 06:00Z to next 06:00Z, [else stop]."""
    day = date(2026, 1, 15)
    start, end = play_log.history_day_bounds(day, ZoneInfo("Europe/London"))
    assert start == "2026-01-15T06:00:00.000000+00:00"
    assert end == "2026-01-16T06:00:00.000000+00:00"


def test_history_day_bounds_dst_night_is_25_hours() -> None:
    """[if] DST fall-back night [then] the window spans 25 hours, [else stop]."""
    day = date(2026, 10, 24)
    start, end = play_log.history_day_bounds(day, ZoneInfo("Europe/London"))
    start_dt = datetime.fromisoformat(start)
    end_dt = datetime.fromisoformat(end)
    assert end_dt - start_dt == timedelta(hours=25)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset is POSIX-only")
def test_history_day_bounds_local_tz_dst_end_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] tz omitted on London DST night [then] end is 06:00Z not 05:00Z, [else stop]."""
    monkeypatch.setenv("TZ", "Europe/London")
    time.tzset()
    day = date(2026, 10, 24)
    _start, end = play_log.history_day_bounds(day)
    assert end == "2026-10-25T06:00:00.000000+00:00"


def test_delete_history_day_window(client: TestClient, paths: SimpleNamespace) -> None:
    """[if] DELETE /history/D?tz=Europe/London [then] four in-window plays go and edge plays stay, [else stop]."""
    tz = ZoneInfo("Europe/London")
    day = date(2026, 11, 7)
    next_day = day + timedelta(days=1)

    def local_ts(d: date, hour: int, minute: int) -> str:
        return canonical_from(datetime(d.year, d.month, d.day, hour, minute, tzinfo=tz))

    stamps = {
        "before": local_ts(day, 5, 59),
        "start": local_ts(day, 6, 0),
        "evening": local_ts(day, 23, 30),
        "after_midnight": local_ts(next_day, 2, 0),
        "almost_end": local_ts(next_day, 5, 59),
        "next_start": local_ts(next_day, 6, 0),
    }
    conn = state_db.open_rw(paths.state)
    try:
        for key, ts in stamps.items():
            _insert_play(conn, MAPPED, f"play-{key}", ts)
        conn.commit()
    finally:
        conn.close()
    resp = client.delete(f"/api/v1/history/{day.isoformat()}", params={"tz": "Europe/London"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["removed"] == 4
    assert body["stable_ids"] == [MAPPED]
    conn = sqlite3.connect(str(paths.state))
    try:
        remaining = {
            row[0]
            for row in conn.execute(
                "SELECT json_extract(payload_json, '$.play_id') FROM events WHERE kind = ?",
                (play_log.PLAY_KIND,),
            )
        }
    finally:
        conn.close()
    assert remaining == {"play-before", "play-next_start"}


def test_delete_empty_history_day(client: TestClient) -> None:
    """[if] the day has no plays [then] removed is 0 and status 200, [else stop]."""
    resp = client.delete("/api/v1/history/2099-01-01")
    assert resp.status_code == 200
    assert resp.json()["removed"] == 0


def test_delete_history_day_bad_tz(client: TestClient) -> None:
    """[if] tz is unknown [then] 422 BAD_TZ, [else stop]."""
    resp = client.delete("/api/v1/history/2026-11-07", params={"tz": "Not/AZone"})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "BAD_TZ"


def test_delete_history_day_leaves_rekordbox_count(
    client: TestClient, paths: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a day delete runs [then] rekordbox_play_count is unchanged, [else stop]."""
    ts = canonical_from(datetime(2026, 11, 7, 12, 0, tzinfo=UTC))
    conn = state_db.open_rw(paths.state)
    try:
        _insert_play(conn, MAPPED, "play-day-rb", ts)
        conn.commit()
    finally:
        conn.close()
    client.delete("/api/v1/history/2026-11-07", params={"tz": "UTC"})
    body = client.get(f"/api/v1/tracks/{MAPPED}/plays").json()
    assert body["rekordbox_play_count"] == RB_PLAYS
    rb = (
        sqlite3.connect(str(paths.master))
        .execute("SELECT DJPlayCount FROM djmdContent WHERE ID = ?", (VENDOR_ID,))
        .fetchone()[0]
    )
    assert rb == RB_PLAYS
