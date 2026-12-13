"""B2BDEMO-01..05: the B2B demo partner drives the REAL peer, shout and Link paths.

One real FastAPI engine (link_tempo, b2b_peer, b2b_shout, b2b_demo routers) served by
uvicorn on loopback; the demo's door and virtual Link are real sockets and the engine's real
``CarabinerClient`` dials the virtual Link. Nothing of the system under test is mocked; the
track store is a small in-test backend (the demo only lists and reads tracks).

[if] the demo is off [then] the PEER proxy answers no_peer_url and GET /b2b/demo active false (control), [else stop].
[if] link.tempo_sync is off [then] GET and POST /b2b/demo answer 403, [else stop].
[if] the demo starts [then] the peer proxy shows "Demo DJ (DEMO)" playing the library track, its playhead moving, [else stop].
[if] the demo starts [then] /link/clock is connected with 1 peer at the demo track's BPM through the real Carabiner client, [else stop].
[if] the script reaches 15 s [then] the shout feed shows "I'll take the next one?" from the demo DJ, [else stop].
[if] the user shouts [then] the demo DJ answers within REPLY_DELAY_S + 1.5 s, [else stop].
[if] the script reaches the drop [then] Link peers 0 and the peer proxy fails, then both come back, [else stop].
[if] the demo stops [then] peer config, shout cache, role and the previous Link join are restored exactly, [else stop].
[if] Link is joined with a real peer [then] start is refused 409 live_session, [else stop].
[if] that refusal does not name what is active (Link peers, partner) [then] the modal cannot say what it leaves, [else stop].
[if] start with leave_active does not start, or Exit does not re-join that live Link [then] fail, [else stop].
"""

from __future__ import annotations

import socket
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from apps.ableton_link.link_clock import link_now_us
from apps.b2b_session.b2b_demo import (
    BACK_S,
    DEMO_MACHINE,
    DROP_S,
    REPLY_DELAY_S,
    VirtualLink,
    demo_cue_at,
    demo_mix_at,
)
from apps.b2b_session.b2b_shout import ShoutOutbox
from apps.webui.server import errors as server_errors
from apps.webui.server.backend import NotFoundError, Page, Track
from apps.webui.server.deps import get_read_state
from apps.webui.server.routes import b2b_demo, b2b_peer, b2b_shout, link_tempo
from tests.waits import serve_on_loopback

pytestmark = [pytest.mark.requirement(f"B2BDEMO-0{n}") for n in range(1, 6)]

TRACKS = {
    "sid-a": Track(
        stable_id="sid-a", title="Alpha Groove", artist="Fixture A", bpm=124.0, key="8A", duration_ms=300_000
    ),
    "sid-b": Track(
        stable_id="sid-b", title="Bravo Roller", artist="Fixture B", bpm=125.0, key="9A", duration_ms=280_000
    ),
    "sid-short": Track(stable_id="sid-short", title="Too Short", artist="X", bpm=124.5, key="1A", duration_ms=20_000),
}


class _Flags:
    def __init__(self, on: bool) -> None:
        self.on = on

    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return self.on


class _Tracks:
    def get_track(self, stable_id: str) -> Track:
        if stable_id not in TRACKS:
            raise NotFoundError(f"track {stable_id} not found")
        return TRACKS[stable_id]

    def list_tracks(self, flt: Any) -> Page:
        return Page(items=list(TRACKS.values()), next_cursor=None)


def _app(flag_on: bool = True) -> FastAPI:
    app = FastAPI()
    for module in (link_tempo, b2b_peer, b2b_shout, b2b_demo):
        app.include_router(module.router, prefix="/api/v1")
    app.add_exception_handler(NotFoundError, server_errors.handle_not_found)  # type: ignore[arg-type]
    app.dependency_overrides[get_read_state] = _Tracks
    app.state.feature_flags = _Flags(flag_on)
    app.state.b2b_shout_outbox = ShoutOutbox(machine="maintainer")
    return app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def served() -> Iterator[Callable[[FastAPI], str]]:
    servers: list[tuple[uvicorn.Server, FastAPI]] = []

    def start(app: FastAPI) -> str:
        url, server, _thread = serve_on_loopback(app, what="a b2b test app", log_level="warning")
        servers.append((server, app))
        return url

    yield start
    for server, app in servers:
        httpx.post(f"http://127.0.0.1:{server.config.port}/api/v1/b2b/demo", json={"action": "stop"})
        b2b_demo.shutdown(app)
        server.should_exit = True


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for env in (b2b_peer.PEER_URL_ENV, b2b_peer.PEER_TOKEN_ENV, "MDT_CARABINER_PORT"):
        monkeypatch.delenv(env, raising=False)


def _get(url: str, path: str) -> httpx.Response:
    return httpx.get(f"{url}{path}", timeout=5)


def _start(url: str, **body: Any) -> dict[str, Any]:
    response = httpx.post(f"{url}/api/v1/b2b/demo", json={"action": "start", **body}, timeout=10)
    assert response.status_code == 200, response.text
    return response.json()


def _wait_for(predicate: Callable[[], Any], timeout_s: float, what: str) -> Any:
    deadline = time.monotonic() + timeout_s
    last: Any = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(0.1)
    raise AssertionError(f"timed out after {timeout_s} s waiting for {what}; last={last!r}")


# ---------------------------------------------------------------- control + flag


def test_control_demo_off_peer_row_has_nothing(served: Any) -> None:
    url = served(_app())
    assert _get(url, "/api/v1/b2b/demo").json()["active"] is False
    response = _get(url, "/api/v1/b2b/peer/now-playing")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "no_peer_url"


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_demo_routes_are_403_with_the_flag_off(served: Any, method: str) -> None:
    url = served(_app(flag_on=False))
    response = httpx.request(method, f"{url}/api/v1/b2b/demo", json={"action": "start"})
    assert response.status_code == 403


# ---------------------------------------------------------------- peer, link, shouts


def test_demo_peer_shows_through_the_real_proxy_with_a_moving_playhead(served: Any) -> None:
    url = served(_app())
    status = _start(url)
    assert status["active"] is True and status["link"] == "simulated" and status["machine"] == DEMO_MACHINE
    assert _get(url, "/api/v1/b2b/peer").json()["source"] == "demo"
    first = _get(url, "/api/v1/b2b/peer/now-playing").json()["peer"]
    assert first["machine"] == DEMO_MACHINE and first["demo"] is True
    deck1 = next(d for d in first["decks"] if d["deck"] == 1)
    # Closest-BPM pair of the tracks 30 s or longer; the 20 s track is never picked.
    assert {t["stable_id"] for t in status["tracks"]} == {"sid-a", "sid-b"}
    assert deck1["title"] == "Alpha Groove" and deck1["playing"] is True and deck1["fader"] == pytest.approx(0.85)
    time.sleep(0.6)
    second = next(d for d in _get(url, "/api/v1/b2b/peer/now-playing").json()["peer"]["decks"] if d["deck"] == 1)
    assert second["position_s"] > deck1["position_s"] + 0.3


def test_demo_joins_link_on_the_virtual_link_through_the_real_client(served: Any) -> None:
    url = served(_app())
    _start(url)
    clock = _wait_for(
        lambda: (c := _get(url, "/api/v1/link/clock")).status_code == 200 and c.json()["connected"] and c.json(),
        4,
        "link clock",
    )
    assert clock["peers"] == 1 and clock["bpm"] == pytest.approx(124.0)
    assert clock["role"] == "following"
    # A tempo proposal from this laptop wins, as in Link; the demo DJ's decks follow it.
    assert httpx.post(f"{url}/api/v1/link/tempo", json={"bpm": 126.0}).status_code == 200
    _wait_for(lambda: _get(url, "/api/v1/link/clock").json()["bpm"] == pytest.approx(126.0), 3, "session tempo 126")
    deck1 = next(d for d in _get(url, "/api/v1/b2b/peer/now-playing").json()["peer"]["decks"] if d["deck"] == 1)
    assert deck1["current_bpm"] == pytest.approx(126.0)


def test_demo_shout_arrives_and_the_demo_answers_the_users_shout(served: Any) -> None:
    url = served(_app())
    _start(url, start_at_s=14.0, speed=4.0)

    def incoming() -> list[dict[str, Any]]:
        return _get(url, "/api/v1/b2b/shouts").json()["incoming"]

    shouts = _wait_for(incoming, 3, "the demo's shout")
    assert shouts[0]["text"] == "I'll take the next one?" and shouts[0]["from"] == DEMO_MACHINE
    sent = httpx.post(f"{url}/api/v1/b2b/shout", json={"preset_id": "sick"}).json()

    def reply() -> str | None:
        outgoing = _get(url, "/api/v1/b2b/shouts").json()["outgoing"]
        return next((o["reply"] for o in outgoing if o["id"] == sent["id"]), None)

    assert _wait_for(reply, REPLY_DELAY_S + 1.5, "the demo's reply") == "up"


def test_demo_drop_takes_link_peers_and_the_peer_channel_down_then_back(served: Any) -> None:
    url = served(_app())
    # Real speed, not 4x: every read below must land INSIDE the drop, and at speed 4 the
    # drop lasted 2.5 s. On a loaded nightly runner (windows-box-wsl-7, run 47733228254, Mon 7
    # Dec 2026) one GET took longer than that, the poll never saw the drop and the test
    # failed with "last=False". At speed 1 the drop lasts BACK_S - DROP_S = 10 s.
    speed = 1.0
    drop_s = (BACK_S - DROP_S) / speed
    _start(url, start_at_s=DROP_S - 1.0, speed=speed)
    _wait_for(lambda: _get(url, "/api/v1/link/clock").json().get("peers") == 0, 1.0 / speed + drop_s, "Link peers 0")
    down = _get(url, "/api/v1/b2b/peer/now-playing")
    assert down.status_code == 502 and down.json()["detail"]["code"] == "peer_error"
    assert _get(url, "/api/v1/b2b/demo").json()["dropped"] is True
    _wait_for(lambda: _get(url, "/api/v1/link/clock").json().get("peers") == 1, drop_s + 3, "Link peer back")
    assert _get(url, "/api/v1/b2b/peer/now-playing").status_code == 200


# ---------------------------------------------------------------- exit restores


def test_stop_restores_peer_config_cache_role_and_link_join_exactly(served: Any) -> None:
    app = _app()
    url = served(app)
    stand_in = VirtualLink(bpm=120.0)  # speaks Carabiner's protocol; no peer, so not a live set
    stand_in.set_peer_visible(False)
    try:
        before_peer = {"url": "http://127.0.0.1:9", "token": "tok-123", "source": "runtime"}
        app.state.b2b_peer_config = dict(before_peer)
        before_cache = b2b_shout._peer_cache(_Req(app))
        link_tempo.role_authority(app).take_over()
        before_authority = app.state.link_b2b_role
        app.state.link_tempo_client = b2b_demo._join(_Req(app), stand_in.port)  # type: ignore[arg-type]
        _start(url)
        assert app.state.b2b_peer_config["source"] == "demo"
        stopped = httpx.post(f"{url}/api/v1/b2b/demo", json={"action": "stop"}).json()
        assert stopped["active"] is False and stopped["restore_error"] is None
        assert stopped["restored"] == {
            "link_joined": True,
            "link_port": stand_in.port,
            "peer_source": "runtime",
            "role": "on_air",
        }
        assert app.state.b2b_peer_config == before_peer
        assert b2b_shout._peer_cache(_Req(app)) is before_cache
        assert app.state.link_b2b_role is before_authority and before_authority.role == "on_air"
        assert app.state.link_tempo_client.port == stand_in.port
        assert not hasattr(app.state, link_tempo.LINK_PORT_OVERRIDE_KEY)
    finally:
        app.state.link_tempo_client.stop()
        stand_in.stop()


def test_stop_with_nothing_before_leaves_nothing_behind(served: Any) -> None:
    app = _app()
    url = served(app)
    _start(url)
    stopped = httpx.post(f"{url}/api/v1/b2b/demo", json={"action": "stop"}).json()
    assert stopped["restored"]["link_joined"] is False and stopped["restored"]["peer_source"] == "env or unset"
    assert not hasattr(app.state, "b2b_peer_config")
    assert app.state.link_tempo_client is None
    assert _get(url, "/api/v1/b2b/peer/now-playing").json()["detail"]["code"] == "no_peer_url"


@pytest.mark.requirement("B2BDEMO-06")
def test_start_is_refused_during_a_live_session_with_a_real_peer(served: Any) -> None:
    app = _app()
    url = served(app)
    live = VirtualLink(bpm=128.0)  # one visible peer: stands in for a live B2B session
    try:
        app.state.link_tempo_client = b2b_demo._join(_Req(app), live.port)  # type: ignore[arg-type]
        _wait_for(lambda: app.state.link_tempo_client.snapshot().connected, 3, "stand-in Carabiner")
        response = httpx.post(f"{url}/api/v1/b2b/demo", json={"action": "start"})
        assert response.status_code == 409 and response.json()["detail"]["code"] == "live_session"
        # B2BDEMO-06: the refusal names what is active, so the modal can say exactly what it leaves.
        assert response.json()["detail"]["active"] == {
            "link_joined": True,
            "link_peers": 1,
            "paired_with": None,
            "session_with": None,
        }
        assert _get(url, "/api/v1/b2b/demo").json()["active"] is False
        # "Leave and start demo": the demo disconnects the live Link, and Exit re-joins it.
        left = httpx.post(f"{url}/api/v1/b2b/demo", json={"action": "start", "leave_active": True}, timeout=10)
        if left.status_code == 409 and left.json()["detail"]["code"] == "no_tracks":
            pytest.skip("UNAVAILABLE: this fixture library has no demo tracks. Not a pass.")
        assert left.status_code == 200 and left.json()["active"] is True, left.text
        assert left.json()["left_active"]["link_peers"] == 1
        stopped = httpx.post(f"{url}/api/v1/b2b/demo", json={"action": "stop"}).json()
        assert stopped["restored"]["link_joined"] is True and stopped["restored"]["link_port"] == live.port
        assert app.state.link_tempo_client.port == live.port
    finally:
        app.state.link_tempo_client.stop()
        live.stop()


class _Req:
    """The one attribute the route helpers read from a request."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app


# ---------------------------------------------------------------- script + virtual Link (pure-ish)


def test_script_shape() -> None:
    assert demo_mix_at(0)["1"]["playing"] and not demo_mix_at(0)["2"]["loaded"]
    assert demo_mix_at(10)["2"]["loaded"] and not demo_mix_at(10)["2"]["playing"]
    mid = demo_mix_at(50)
    assert mid["2"]["playing"] and mid["master_deck"] == 2 and mid["1"]["eq_low"] == 0.0 and mid["2"]["eq_low"] == 0.5
    assert demo_mix_at(95)["link_up"] is False and demo_mix_at(101)["link_up"] is True
    assert demo_cue_at(16).detail == "take_next" and "I'll take the next one?" in demo_cue_at(16).line


def test_virtual_link_keeps_the_beat_on_a_tempo_change_and_phase_on_a_request() -> None:
    link = VirtualLink(bpm=120.0)
    try:
        before = link.beat_now()
        link.set_bpm(130.0)
        assert link.beat_now() == pytest.approx(before, abs=0.05)
        phase = link.beat_now() % 4
        link.request_beat_at_time(link.beat_now() + 9.0, float(link_now_us()), 4.0)
        assert link.beat_now() % 4 == pytest.approx(phase, abs=0.05)
        assert link.answer("nonsense") == "unsupported nonsense"
        assert link.answer("bpm 5").startswith("bad-bpm")
    finally:
        link.stop()
