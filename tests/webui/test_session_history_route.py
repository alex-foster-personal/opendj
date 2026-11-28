"""Real session stores feed the History rail without inventing track rows.

[if] history stores contain plays [then] session routes expose retained plays, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.sets.record_timeline import TimelineJsonl
from apps.sets.state import Event, SetsState
from apps.webui.server.routes.play_history import router
from apps.webui.server.session_played import SessionPlayedStore
from apps.webui.server.sqlite_backend import make_backend

pytestmark = pytest.mark.requirement("NAV-16618")


@pytest.fixture
def history(tmp_path: Path) -> Iterator[SimpleNamespace]:
    app = FastAPI()
    app.state.backend = make_backend()
    app.state.session_played_data_dir = tmp_path / "data"
    app.state.sets_root = tmp_path / "sets"
    app.include_router(router, prefix="/api/v1")
    with TestClient(app, raise_server_exceptions=False) as client:
        yield SimpleNamespace(
            app=app,
            client=client,
            tracker=SessionPlayedStore(app.state.session_played_data_dir),
            sets=SetsState(db_path=app.state.sets_root / "sets.db"),
            root=app.state.sets_root,
        )


def _set(history: SimpleNamespace, sid: str, started: str, ids: list[tuple[str | None, float]]) -> None:
    history.sets.open_session(sid, capture_device="test", started_at=started)
    for index, (stable_id, audible) in enumerate(ids):
        history.sets.record_event(
            Event(
                session_id=sid,
                timestamp_s=index * 60.0,
                wall_clock=(datetime.fromisoformat(started) + timedelta(minutes=index)).isoformat(),
                action="track_loaded",
                source="opendj_decks",
                deck="2",
                track_stable_id=stable_id,
                value={"title": "Recorded track", "audible_s": audible, "threshold_s": 30.0},
            )
        )


def test_current_session_uses_durable_order_and_utc_times(history: SimpleNamespace) -> None:
    now = int(datetime.now(UTC).timestamp() * 1000)
    history.tracker.add("b", now_ms=now)
    doc = history.tracker.add("a", now_ms=now + 1000)
    response = history.client.get("/api/v1/history/sessions/current")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["session_id"] == doc["session_id"]
    assert body["summary"]["source"] == "current"
    assert body["summary"]["count"] == 2
    assert [(p["position"], p["stable_id"]) for p in body["plays"]] == [(1, "b"), (2, "a")]
    assert datetime.fromisoformat(body["plays"][1]["played_at"]).timestamp() == (now + 1000) / 1000
    assert body["plays"][0]["deck"] is None and body["plays"][0]["source"] is None
    assert history.client.get("/api/v1/history/sessions").json()["current"] == body["summary"]


def test_missing_history_is_empty_without_creating_stores(history: SimpleNamespace) -> None:
    response = history.client.get("/api/v1/history/sessions")
    assert response.status_code == 200, response.text
    assert response.json() == {"current": None, "sessions": []}
    detail = history.client.get("/api/v1/history/sessions/current").json()
    assert detail["plays"] == [] and detail["summary"]["session_id"] is None
    assert detail["summary"]["started_at"] is None
    assert not history.tracker.path.exists() and not history.sets.db_path.exists()


def test_expired_current_session_is_retained_without_resuming(history: SimpleNamespace) -> None:
    history.tracker.add("old", now_ms=1_700_000_000_000)
    before = history.tracker.path.read_bytes()
    response = history.client.get("/api/v1/history/sessions/current")
    assert response.status_code == 200
    assert response.json()["summary"]["expired"] is True
    assert response.json()["plays"][0]["stable_id"] == "old"
    assert history.tracker.path.read_bytes() == before


def test_recorded_sessions_use_kept_rule_and_need_no_manifest(history: SimpleNamespace) -> None:
    _set(history, "older", "2026-11-01T20:00:00+00:00", [("a", 100)])
    _set(
        history,
        "newer",
        "2026-11-02T20:00:00+00:00",
        [
            ("short", 5),
            ("a", 100),
            ("a", 100),
            ("b", 100),
            ("a", 100),
            (None, 100),
        ],
    )
    _set(history, "empty", "2026-11-03T20:00:00+00:00", [("short", 5)])
    response = history.client.get("/api/v1/history/sessions")
    assert response.status_code == 200, response.text
    assert [(s["session_id"], s["count"]) for s in response.json()["sessions"]] == [("newer", 3), ("older", 1)]
    detail = history.client.get("/api/v1/history/sessions/sets/newer")
    assert detail.status_code == 200, detail.text
    assert [p["stable_id"] for p in detail.json()["plays"]] == ["a", "b", "a"]
    assert [p["position"] for p in detail.json()["plays"]] == [1, 2, 3]
    assert detail.json()["plays"][0]["played_at"] == "2026-11-02T20:01:00+00:00"
    assert not (history.root / "newer" / "manifest.json").exists()


def test_empty_and_unknown_recorded_details_are_distinct(history: SimpleNamespace) -> None:
    _set(history, "empty", "2026-11-01T20:00:00+00:00", [])
    response = history.client.get("/api/v1/history/sessions/sets/empty")
    assert response.status_code == 200 and response.json()["plays"] == []
    assert history.client.get("/api/v1/history/sessions/sets/missing").status_code == 404
    assert history.client.get("/api/v1/history/sessions/sets/bad:id").status_code == 400


def test_request_uses_only_configured_roots(history: SimpleNamespace, tmp_path: Path) -> None:
    foreign = tmp_path / "foreign"
    SessionPlayedStore(foreign).add("foreign", now_ms=1_700_000_000_000)
    SetsState(db_path=foreign / "sets.db").open_session("foreign", capture_device="test")
    assert history.client.get("/api/v1/history/sessions").json() == {"current": None, "sessions": []}
    del history.app.state.session_played_data_dir
    assert history.client.get("/api/v1/history/sessions/current").status_code == 503


def test_corrupt_tracker_is_failure_and_retry_can_recover(history: SimpleNamespace) -> None:
    history.tracker.path.parent.mkdir(parents=True)
    history.tracker.path.write_text("corrupt", encoding="utf-8")
    response = history.client.get("/api/v1/history/sessions")
    assert response.status_code == 500 and "unreadable" in response.json()["detail"]
    history.tracker.path.unlink()
    assert history.client.get("/api/v1/history/sessions").status_code == 200


def test_corrupt_sets_database_is_failure(history: SimpleNamespace) -> None:
    history.root.mkdir(parents=True)
    history.sets.db_path.write_bytes(b"not sqlite")
    assert history.client.get("/api/v1/history/sessions").status_code == 500


def test_corrupt_timeline_is_failure(history: SimpleNamespace) -> None:
    _set(history, "broken", "2026-11-01T20:00:00+00:00", [])
    directory = history.root / "broken"
    directory.mkdir()
    (directory / "timeline.jsonl").write_text("broken\n{}\n", encoding="utf-8")
    response = history.client.get("/api/v1/history/sessions/sets/broken")
    assert response.status_code == 500 and "timeline corruption" in response.json()["detail"]


def test_invalid_recorded_wall_clock_is_failure(history: SimpleNamespace) -> None:
    _set(history, "broken", "2026-11-01T20:00:00+00:00", [])
    history.sets.record_event(
        Event(
            session_id="broken",
            timestamp_s=0,
            wall_clock="not a timestamp",
            action="track_loaded",
            source="test",
            track_stable_id="a",
            value={"audible_s": 100, "threshold_s": 30},
        )
    )
    assert history.client.get("/api/v1/history/sessions/sets/broken").status_code == 500


def test_recorded_order_uses_instants_and_deterministic_session_ties(history: SimpleNamespace) -> None:
    _set(history, "early", "2026-11-01T22:00:00+02:00", [("a", 100)])
    _set(history, "a", "2026-11-01T21:00:00+00:00", [("a", 100)])
    _set(history, "z", "2026-11-01T21:00:00+00:00", [("a", 100)])
    response = history.client.get("/api/v1/history/sessions")
    assert response.status_code == 200, response.text
    assert [s["session_id"] for s in response.json()["sessions"]] == ["z", "a", "early"]


def test_recorded_jsonl_fallback_uses_real_kept_events(history: SimpleNamespace) -> None:
    _set(history, "jsonl", "2026-11-01T20:00:00+00:00", [])
    TimelineJsonl(history.root / "jsonl" / "timeline.jsonl").append(
        Event(
            session_id="jsonl",
            timestamp_s=10,
            wall_clock="2026-11-01T20:00:10+00:00",
            action="track_loaded",
            source="recorded",
            track_stable_id="a",
            value={"audible_s": 100, "threshold_s": 30},
        )
    )
    response = history.client.get("/api/v1/history/sessions/sets/jsonl")
    assert response.status_code == 200, response.text
    assert response.json()["plays"][0]["stable_id"] == "a"


def test_tracker_directory_is_not_reported_as_empty(history: SimpleNamespace) -> None:
    history.tracker.path.mkdir(parents=True)
    response = history.client.get("/api/v1/history/sessions/current")
    assert response.status_code == 500 and "regular file" in response.json()["detail"]
