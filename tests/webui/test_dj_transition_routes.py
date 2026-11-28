"""AGENT-48: POST /api/v1/dj/transition/plan over a double of the planner (``plan_live`` has its own tests)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.shared.state import schema as state_schema
from apps.transition_score.contract import SCORER_VERSION, Candidate, Measured
from apps.transition_score.live import DeckNotPlannable, LiveAnswer, LiveRequest, PlanCache
from apps.webui.server.deps import get_library_data_dir, get_library_state_db
from apps.webui.server.routes import dj_transition, pair_transition
from tests.autodj.test_pair_memory import plan_document

URL = "/api/v1/dj/transition/plan"
BODY = {"out_deck": 1, "in_deck": 2, "intent": "energy_up", "recent_styles": ["wave", "melt"]}


def _candidate() -> Candidate:
    return Candidate(
        id="c2",
        plan_json=json.dumps(
            {
                "style": "long_blend",
                "out": {"deck": 1, "track": "out", "window": {"start_bar": 97, "bars": 32}},
                "in": {
                    "deck": 2,
                    "track": "in",
                    "window": {"start_bar": 40, "bars": 32},
                    "trim_db": -1.0,
                    "trim_reason": "save-on-run match",
                },
                "rationale": "leave at bar 97",
            }
        ),
        plan_sha256="sha",
        style="long_blend",
        bars=32,
        metrics_json=json.dumps({}),
        factors_json=json.dumps({}),
        vetoes=(),
        measured=Measured(k=5, n=7),
        unknown_json=json.dumps({}),
        score=0.41,
        scorer_version=SCORER_VERSION,
        render_ms=1.0,
        score_ms=1.0,
    )


@pytest.fixture
def app(tmp_path: Path) -> FastAPI:
    application = FastAPI()
    application.include_router(dj_transition.router, prefix="/api/v1")
    application.dependency_overrides[get_library_state_db] = lambda: tmp_path / "state" / "state.db"
    application.dependency_overrides[get_library_data_dir] = lambda: tmp_path
    application.state.ui_mirror = {"decks": {}}
    return application


def _planner(monkeypatch: pytest.MonkeyPatch, answer: LiveAnswer) -> list[LiveRequest]:
    calls: list[LiveRequest] = []

    def fake(request: LiveRequest, *, autodj: Any, mirror: Any, source: Any, cache: Any, saved_for: Any) -> LiveAnswer:
        mirror()  # the route's own reader runs: a closed page must surface as its 409
        calls.append(request)
        return answer

    monkeypatch.setattr(dj_transition, "plan_live", fake)
    return calls


@pytest.mark.requirement("AGENT-48")
def test_an_order_comes_back_with_the_pick(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the planner picks [then] the page gets the order, the style and M, and the request's variety memory arrived, [else stop]."""
    answer = LiveAnswer(
        {"plan": {"id": "plan-1"}}, "intent energy_up", "energy_up", _candidate(), 40.2, 42, 9, 11.0, 22.0, scored=True
    )
    calls = _planner(monkeypatch, answer)
    response = TestClient(app, base_url="http://127.0.0.1:8685").post(URL, json=BODY)
    assert response.status_code == 200, response.text
    document = response.json()
    assert document["order"] == {"plan": {"id": "plan-1"}}
    assert document["pick"]["style"] == "long_blend" and document["pick"]["out_start_bar"] == 97
    assert calls == [LiveRequest(1, 2, "energy_up", ("wave", "melt"), None, False)]


@pytest.mark.requirement("TRANSITION-15038")
@pytest.mark.requirement("MEMORY-03")
def test_plan_response_carries_candidate_plan_for_played(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the planner returns a scored pick [then] plan matches candidate.plan for save-on-run, [else stop]."""
    cand = _candidate()
    answer = LiveAnswer(
        {"plan": {"id": "plan-1"}}, "intent energy_up", "energy_up", cand, 40.2, 42, 9, 11.0, 22.0, scored=True
    )
    _planner(monkeypatch, answer)
    response = TestClient(app, base_url="http://127.0.0.1:8685").post(URL, json=BODY)
    assert response.status_code == 200
    body = response.json()
    assert body["plan"] == cand.plan


@pytest.mark.requirement("TRANSITION-15038")
def test_played_stores_the_plan_field_from_plan_response(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[if] AutoPlay POSTs /played with the plan from /plan [then] pair memory keeps that live-trimmed document, [else stop]."""
    db_path = tmp_path / "state" / "state.db"
    db_path.parent.mkdir(parents=True)
    conn = state_db.open_rw(db_path)
    try:
        state_schema.apply_migrations(conn)
    finally:
        conn.close()
    app.dependency_overrides[get_library_state_db] = lambda: db_path
    app.include_router(pair_transition.router, prefix="/api/v1")
    live_trim = plan_document()
    live_trim["in"]["trim_db"] = -6.5
    live_trim["in"]["trim_reason"] = "live trim at press"
    cand = Candidate(
        id="c-live",
        plan_json=json.dumps(live_trim),
        plan_sha256="sha-live",
        style=str(live_trim["style"]),
        bars=int(live_trim["out"]["window"]["bars"]),
        metrics_json=json.dumps({}),
        factors_json=json.dumps({}),
        vetoes=(),
        measured=Measured(k=5, n=7),
        unknown_json=json.dumps({}),
        score=0.41,
        scorer_version=SCORER_VERSION,
        render_ms=1.0,
        score_ms=1.0,
    )
    answer = LiveAnswer(
        {"plan": {"id": "plan-1"}}, "intent energy_up", "energy_up", cand, 40.2, 42, 9, 11.0, 22.0, scored=True
    )
    _planner(monkeypatch, answer)
    client = TestClient(app, base_url="http://127.0.0.1:8685")
    plan_body = client.post(URL, json=BODY).json()
    assert plan_body["plan"]["in"]["trim_db"] == pytest.approx(-6.5)
    played = client.post(
        "/api/v1/autodj/pair-transition/played",
        json={
            "out": "out-track",
            "in": "in-track",
            "plan": plan_body["plan"],
            "source": "planner",
            "style": plan_body["pick"]["style"],
        },
    )
    assert played.status_code == 200, played.text
    stored = client.get("/api/v1/autodj/pair-transition", params={"out": "out-track", "in": "in-track"}).json()
    assert stored["plan"]["in"]["trim_db"] == pytest.approx(-6.5)


@pytest.mark.requirement("AGENT-48")
def test_no_pick_is_a_200_with_the_reason(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the planner has no pick [then] 200 with a null order and the reason, so the page can fall back, [else stop]."""
    _planner(monkeypatch, LiveAnswer(None, "nothing eligible", "smooth"))
    response = TestClient(app, base_url="http://127.0.0.1:8685").post(URL, json=BODY)
    assert response.status_code == 200
    assert response.json()["order"] is None and response.json()["reason"] == "nothing eligible"


@pytest.mark.requirement("AGENT-48")
@pytest.mark.requirement("WEBUI-16681")
def test_refusals_are_named(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the decks match, no page is open, or a deck is empty [then] each refusal has its own code, [else stop]."""
    client = TestClient(app, base_url="http://127.0.0.1:8685")
    assert client.post(URL, json={**BODY, "in_deck": 1}).json()["error"] == "same_deck"
    assert client.post(URL, json={**BODY, "out_deck": 9}).status_code == 422
    app.state.ui_mirror = None
    _planner(monkeypatch, LiveAnswer(None, "unused", "smooth"))
    closed = client.post(URL, json=BODY)
    assert closed.status_code == 409 and closed.json()["error"] == "no_performance_page"

    def empty(*_args: Any, **_kwargs: Any) -> LiveAnswer:
        raise DeckNotPlannable("deck 2 holds no track")

    app.state.ui_mirror = {"decks": {}}
    monkeypatch.setattr(dj_transition, "plan_live", empty)
    refused = client.post(URL, json=BODY)
    assert refused.status_code == 422 and refused.json()["error"] == "deck_empty"


@pytest.mark.requirement("AGENT-50")
@pytest.mark.requirement("WEBUI-16681")
def test_a_corrupt_mirror_is_not_reported_as_an_empty_deck(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the planner hits a malformed mirror [then] the failure surfaces as a 500, never as deck_empty, [else stop]."""

    def corrupt(*_args: Any, **_kwargs: Any) -> LiveAnswer:
        raise ValueError("live mirror decks is null, not an object")

    monkeypatch.setattr(dj_transition, "plan_live", corrupt)
    client = TestClient(app, base_url="http://127.0.0.1:8685", raise_server_exceptions=False)
    response = client.post(URL, json=BODY)
    assert response.status_code == 500
    assert "deck_empty" not in response.text


@pytest.mark.requirement("WEBUI-16681")
@pytest.mark.parametrize("deck", ["1", "2"])
def test_prepare_missing_track_is_deck_empty(app: FastAPI, deck: str) -> None:
    """[if] either named deck has no track [then] prepare returns deck_empty 422, [else stop]."""
    app.state.ui_mirror = {"decks": {"1": {"stable_id": "a"}, "2": {"stable_id": "b"}}}
    app.state.ui_mirror["decks"][deck]["stable_id"] = None
    response = TestClient(app).post("/api/v1/dj/transition/prepare", json={"out_deck": 1, "in_deck": 2})
    assert (response.status_code, response.json()["error"]) == (422, "deck_empty")


@pytest.mark.requirement("WEBUI-16681")
def test_prepare_corrupt_mirror_is_not_deck_empty(app: FastAPI) -> None:
    """[if] prepare reads a corrupt mirror [then] 500 without deck_empty, [else stop]."""
    app.state.ui_mirror = {"decks": None}
    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/dj/transition/prepare", json={"out_deck": 1, "in_deck": 2}
    )
    assert response.status_code == 500
    assert "deck_empty" not in response.text


@pytest.mark.requirement("AGENT-52")
def test_prepare_runs_once_per_pair_and_reports_progress(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] prepare is called twice for a pair [then] one job runs and the answer says how far it got, [else stop]."""
    app.state.ui_mirror = {"decks": {"1": {"stable_id": "a"}, "2": {"stable_id": "b"}}}
    jobs: list[LiveRequest] = []

    def fake(request: LiveRequest, key: Any, *, autodj: Any, mirror: Any, source: Any, cache: PlanCache) -> None:
        jobs.append(request)
        cache.finish(key, "ready")

    monkeypatch.setattr(dj_transition, "prepare_live", fake)
    client = TestClient(app, base_url="http://127.0.0.1:8685")
    body = {"out_deck": 1, "in_deck": 2, "intent": "smooth"}
    assert client.post("/api/v1/dj/transition/prepare", json=body).status_code == 200
    dj_transition._PREPARE_POOL.submit(lambda: None).result()  # the job above has run
    again = client.post("/api/v1/dj/transition/prepare", json=body).json()
    assert again["state"] == "ready" and len(jobs) == 1
    app.state.ui_mirror = {"decks": {"1": {"stable_id": "a"}, "2": {"stable_id": None}}}
    assert client.post("/api/v1/dj/transition/prepare", json=body).json()["error"] == "deck_empty"
