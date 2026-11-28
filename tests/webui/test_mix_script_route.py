"""MIXSCRIPT-16451: the /mix-script routes and their runner, against a stand-in page."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import mix_script

MIRROR = {"master_deck": 1, "decks": {"1": {"playing": True, "effective_bpm": 6000.0}}, "mixer": {"crossfader": 0.5}}


def _app(monkeypatch: pytest.MonkeyPatch, sent: list[dict[str, Any]], fail: bool = False) -> FastAPI:
    async def page(app: Any, order: dict[str, Any]) -> dict[str, Any]:
        sent.append(order)
        status = "failed" if fail else "succeeded"
        return {"steps": [{"status": status, "error": "nope"} for _ in order["payload"]]}

    monkeypatch.setattr(mix_script, "submit_order_to_app", page)
    monkeypatch.setattr(mix_script, "TICK_S", 0.005)
    app = FastAPI()
    app.include_router(mix_script.router, prefix="/api/v1")
    app.state.ui_mirror = MIRROR
    return app


def _wait(client: TestClient, done: Any) -> dict[str, Any]:
    for _ in range(400):
        status = client.get("/api/v1/mix-script").json()["status"]
        if done(status):
            return status
        time.sleep(0.005)
    raise AssertionError(f"run never reached the state: {status}")


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_a_forever_script_loops_on_the_page_until_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a forever script sends parallel orders pass after pass and stop ends it [then] the loop is controllable, [else stop]."""
    sent: list[dict[str, Any]] = []
    with TestClient(_app(monkeypatch, sent)) as client:
        text = "script t\nclock D1\n@0 repeat forever every 1\n@0 D1 eq_low kill\n@0.5 D1 eq_low flat\nend\n"
        assert client.post("/api/v1/mix-script/run", json={"text": text}).json()["status"]["running"] is True
        status = _wait(client, lambda s: s["pass"] >= 3)
        assert status["name"] == "t" and status["loop_bars"] == 1.0
        stopped = client.post("/api/v1/mix-script/stop", json={}).json()["status"]
        assert (stopped["running"], stopped["stopped_reason"]) == (False, "stopped")
    assert all(order["kind"] == "parallel" for order in sent)
    assert {"type": "eq", "deck": 1, "value": 0.0, "band": "low"} in sent[0]["payload"]


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_a_bad_script_is_422_and_a_refused_step_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a bad line answers 422 and a page refusal stops the run with last_error [then] failures are loud, [else stop]."""
    sent: list[dict[str, Any]] = []
    with TestClient(_app(monkeypatch, sent, fail=True)) as client:
        bad = client.post("/api/v1/mix-script/run", json={"text": "script t\n@0 D1 wobble 1\n"})
        assert bad.status_code == 422 and "unknown control 'wobble'" in bad.json()["detail"]
        client.post("/api/v1/mix-script/run", json={"text": "script t\n@0 D1 fader 0\n"})
        status = _wait(client, lambda s: not s["running"])
        assert status["stopped_reason"] == "failed" and "nope" in status["last_error"]


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_no_page_answers_409(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] no performance page is on record the run answers 409 client_open false [then] agents learn why, [else stop]."""
    app = _app(monkeypatch, [])
    app.state.ui_mirror = None
    with TestClient(app) as client:
        response = client.post("/api/v1/mix-script/run", json={"text": "script t\n"})
    assert response.status_code == 409 and response.json() == {"client_open": False}


@pytest.mark.requirement("MIXSCRIPT-16561")
@pytest.mark.parametrize(
    ("deck_state", "expected"),
    [
        ({"playing": False, "stable_id": None, "title": None}, "the clock deck (1) has no track; load a track first"),
        (
            {"playing": True, "stable_id": "abc", "title": "Song", "bpm": None, "effective_bpm": None},
            "the track on the clock deck (1) has no BPM yet; analyse it or name another clock",
        ),
    ],
)
def test_a_clock_deck_with_no_tempo_says_whether_a_track_is_loaded(
    monkeypatch: pytest.MonkeyPatch, deck_state: dict[str, Any], expected: str
) -> None:
    """[if] the clock deck is empty or holds a track with no BPM [then] the 422 names which, [else stop]."""
    app = _app(monkeypatch, [])
    app.state.ui_mirror = {"master_deck": 1, "decks": {"1": deck_state}}
    with TestClient(app) as client:
        response = client.post("/api/v1/mix-script/run", json={"text": "script t\n@0 D1 fader 0\n"})
    assert (response.status_code, response.json()["detail"]) == (422, expected)
