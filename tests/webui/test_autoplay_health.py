"""AUTOPLAY-16250: Auto DJ's health in one read, from what the page published (GET /dj/transition/autoplay-health).

[if] the page published Auto DJ state [then] the read says on or off, armed, the next track, whether the next
     transition is armed, the last error and the last fallback with its rung and why [else stop]
[if] the master deck is playing [then] its remaining time is its length minus its position [else stop]
[if] a deck stopped at the end of its track [then] it reads ended, and a paused deck does not [else stop]
[if] no page has published [then] the read refuses 409 no_performance_page [else stop]
[if] a page publishes a new fallback [then] one health.changed event names it, and a republish of the same one is
     silent [else stop]
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.ws import TOPIC_HEALTH_CHANGED as ENGINE_TOPIC
from apps.webui.server import autoplay_health
from apps.webui.server.routes import dj_transition

REQ = "AUTOPLAY-16250"
FALLBACK = {
    "seq": 3,
    "at": "2026-11-18T17:19:00.000Z",
    "rung": "plain_blend",
    "reason": "decide answered 422: no_analysis",
    "sentence": "Auto DJ could not plan this mix (decide answered 422: no_analysis), so it blends into the next track at the end of this one.",
}


def _mirror(**over: Any) -> dict[str, Any]:
    doc = {
        "master_deck": 1,
        "autoplay_enabled": True,
        "autoplay_armed": True,
        "autoplay_disarm_reason": None,
        "autoplay_stall": None,
        "autoplay_fallback": FALLBACK,
        "autoplay_decision": {"phase": "fallback", "track": None, "in_deck": 2, "reason": "decide answered 422"},
        "auto_play_next": {"armed": False, "incoming": None, "run": {"path": "none", "reason": "plan refused"}},
        "decks": {
            "1": {
                "stable_id": "trk-a",
                "playing": True,
                "duration_ms": 300_000,
                "position": {"ms": 250_000.0},
                "last_stop": None,
            },
            "2": {
                "stable_id": "trk-b",
                "playing": False,
                "duration_ms": 200_000,
                "position": {"ms": 199_990.0},
                "last_stop": {"cause": "end-of-track", "stable_id": "trk-b", "user_pause": False},
            },
            "3": {
                "stable_id": "trk-c",
                "playing": False,
                "duration_ms": 200_000,
                "position": {"ms": 50_000.0},
                "last_stop": {"cause": "user-pause", "stable_id": "trk-c", "user_pause": True},
            },
            "4": {"stable_id": None, "playing": False, "duration_ms": None, "position": {"ms": 0.0}, "last_stop": None},
        },
    }
    doc.update(over)
    return doc


@pytest.fixture
def app() -> FastAPI:
    served = FastAPI()
    served.include_router(dj_transition.router)
    served.state.ui_mirror = _mirror()
    return served


@pytest.mark.requirement(REQ)
def test_the_read_carries_everything_an_agent_needs(app: FastAPI) -> None:
    """[if] a page has published its mirror [then] the health read carries on, next track, armed, last error, last fallback and every deck, [else stop]."""
    answer = TestClient(app).get("/dj/transition/autoplay-health").json()
    assert answer["enabled"] is True and answer["armed"] is True and answer["disarm_reason"] is None
    assert answer["next_transition_armed"] is False
    assert answer["last_fallback"] == FALLBACK, "if the last fallback is not readable then an agent cannot say why"
    assert answer["last_error"] == "plan refused", answer
    assert answer["decision"]["phase"] == "fallback"
    assert answer["master"] == {
        "deck": 1,
        "stable_id": "trk-a",
        "playing": True,
        "duration_ms": 300_000,
        "position_ms": 250_000.0,
        "remaining_ms": 50_000.0,
        "ended": False,
    }


@pytest.mark.requirement(REQ)
def test_a_deck_at_its_end_reads_ended_and_a_paused_one_does_not() -> None:
    """[if] a deck stopped at the end of its track [then] it reads ended and a paused deck does not, [else stop]."""
    decks = {row["deck"]: row for row in autoplay_health.build(_mirror())["decks"]}
    assert decks[2]["ended"] is True and decks[2]["remaining_ms"] == pytest.approx(10.0)
    assert decks[3]["ended"] is False, "if a pause reads ended then an agent plays the next track over it, broken"
    assert decks[4]["remaining_ms"] is None and decks[4]["ended"] is False


@pytest.mark.requirement(REQ)
def test_the_stall_is_the_last_error_when_there_is_one() -> None:
    """[if] Auto DJ has a stall [then] the stall is the last error, [else stop]."""
    stall = {"reason": "no-deck-playing", "headline": "AutoPlay stopped: no deck has been playing for 30 seconds"}
    assert autoplay_health.build(_mirror(autoplay_stall=stall))["last_error"] == stall["headline"]


@pytest.mark.requirement(REQ)
def test_no_page_refuses_409() -> None:
    """[if] no page has published a mirror [then] the read refuses with 409, [else stop]."""
    served = FastAPI()
    served.include_router(dj_transition.router)
    response = TestClient(served).get("/dj/transition/autoplay-health")
    assert response.status_code == 409 and response.json()["error"] == "no_performance_page"


@pytest.mark.requirement(REQ)
def test_a_new_fallback_is_announced_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the fallback seq moves [then] health.changed is published once for it, [else stop]."""
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(autoplay_health.events, "publish", lambda topic, payload: sent.append((topic, payload)))
    autoplay_health.announce_new_fallback(_mirror(autoplay_fallback=None), _mirror())
    autoplay_health.announce_new_fallback(_mirror(), _mirror())
    assert sent == [("health.changed", {"source": "autoplay", "autoplay_fallback": FALLBACK})], sent


@pytest.mark.requirement(REQ)
def test_the_cli_and_mcp_twins_read_the_same_route() -> None:
    """[if] the CLI or MCP twin is called [then] it reads the same route, [else stop]."""
    import httpx

    from apps.opendj_cli import dj_cli
    from apps.opendj_cli.dj_service import AUTOPLAY_HEALTH_PATH, DjService
    from apps.opendj_cli.origin import EngineOrigin

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"enabled": True})

    origin = EngineOrigin(
        host="127.0.0.1", port=1, lock_path=Path("/nonexistent/.engine.lock"), pid=None, role=None, boot_id=None
    )
    service = DjService(origin=origin, transport=httpx.MockTransport(handler))
    assert service.autoplay_health() == {"enabled": True}
    assert seen == [AUTOPLAY_HEALTH_PATH] == ["/api/v1/dj/transition/autoplay-health"]
    assert dj_cli._NO_ARGUMENT_CALLS["autoplay-health"] is DjService.autoplay_health


@pytest.mark.requirement(REQ)
def test_the_topic_is_the_engine_health_topic() -> None:
    """[if] the health read announces a fallback [then] it uses the engine health topic string, [else stop]."""
    assert autoplay_health.TOPIC_HEALTH_CHANGED == ENGINE_TOPIC
