"""#15612: POST /api/v1/play-it/{playlist_id}/score scores a given order without solving.

[if] score edges differ from the solver's, a non-member order passes, or no key scores 0.5 [then] fail, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from apps.dj_copilot.set_goal import SetGoal
from apps.dj_copilot.solver import suggest_order
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, Playlist, Track
from apps.webui.server.track_features import track_to_feature

pytestmark = pytest.mark.requirement("PLAY-15961")

STAMP = "2026-11-17T09:00:00.000000Z"
TRACKS = {
    "a": ("A", 124.0, "8A"),
    "b": ("B", 126.0, "9A"),
    "c": ("C", 122.0, "3B"),
    "d": ("A", 128.0, "8B"),
    "e": ("E", 140.0, "12A"),
}


def _backend(order: list[str], *, keyless: str | None = None) -> InMemoryBackend:
    backend = InMemoryBackend()
    for sid, (artist, bpm, key) in TRACKS.items():
        backend.seed_track(
            Track(
                stable_id=sid,
                title=sid,
                artist=artist,
                bpm=bpm,
                key=None if sid == keyless else key,
                created_at=STAMP,
                updated_at=STAMP,
            )
        )
    backend.seed_playlist(Playlist(playlist_id="pl", name="Set", items=order, created_at=STAMP, updated_at=STAMP))
    return backend


@pytest.fixture
def make_client() -> Iterator:
    clients: list[TestClient] = []

    def make(backend: InMemoryBackend) -> TestClient:
        client = TestClient(create_app(backend=backend, bind_host="127.0.0.1", hostname="test-host"))
        clients.append(client.__enter__())
        return clients[-1]

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def test_score_of_the_current_order_matches_the_solver_trace_for_that_order(make_client) -> None:
    seeded = _backend(list(TRACKS))
    tracks = seeded.get_tracks_bulk(list(TRACKS))
    solved = suggest_order(tracks=[track_to_feature(tracks[sid]) for sid in TRACKS], goal=SetGoal(duration_min=60))
    client = make_client(_backend(list(solved.order)))

    r = client.post("/api/v1/play-it/pl/score", json={"order": solved.order, "duration_min": 60})

    assert r.status_code == 200, r.text
    body = r.json()
    trace = solved.per_step_trace[1:]
    assert [(e["from_id"], e["to_id"]) for e in body["edges"]] == list(
        zip(solved.order, solved.order[1:], strict=False)
    )
    assert [e["score"] for e in body["edges"]] == pytest.approx([t.score for t in trace])
    assert [e["transition_hint"] for e in body["edges"]] == [t.transition_hint for t in trace]
    assert body["objective"] == pytest.approx(sum(t.score for t in trace) / len(trace))
    assert body["abrupt_edges"] == sum(1 for t in trace if t.score < 0.5)
    assert body["unscored_edges"] == solved.unscored_edges
    assert body["order"] == solved.order and body["etag"]


def test_an_order_that_is_not_the_playlist_answers_422_naming_missing_and_extra(make_client) -> None:
    client = make_client(_backend(list(TRACKS)))

    r = client.post("/api/v1/play-it/pl/score", json={"order": ["a", "b", "c", "d", "ghost"]})

    assert r.status_code == 422, r.text
    body = r.json()
    assert body["error"] == "order_mismatch"
    assert body["details"] == {"missing": ["e"], "extra": ["ghost"]}
    assert "'e'" in body["message"] and "'ghost'" in body["message"]


def test_a_track_with_no_key_lists_key_unscored_and_is_counted(make_client) -> None:
    order = list(TRACKS)
    client = make_client(_backend(order, keyless="c"))

    r = client.post("/api/v1/play-it/pl/score", json={"order": order})

    assert r.status_code == 200, r.text
    edges = r.json()["edges"]
    touching = [e for e in edges if "c" in (e["from_id"], e["to_id"])]
    assert len(touching) == 2
    assert all("key" in e["unscored"] and e["camelot_distance"] is None for e in touching)
    assert all("key" not in e["unscored"] for e in edges if e not in touching)
    assert r.json()["unscored_edges"] == sum(1 for e in edges if e["unscored"])
    assert r.json()["unscored_edges"] >= 2
