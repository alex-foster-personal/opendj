"""B2BCURSOR-01..B2BCURSOR-03: the other DJ's cursor between two engines (pull-only, latest-only slot).

Real HTTP: "dj-one" and "dj-two" are two FastAPI apps on loopback ports, each pointed at
the other with PUT /api/v1/b2b/peer; the listener case uses the real
``ThreadingHTTPServer`` from ``peer_listener``.

[if] link.tempo_sync is off [then] every cursor route answers 403, [else stop].
[if] dj-one posts a cursor [then] dj-two's /cursor/peer shows that anchor and fraction with a small age, [else stop].
[if] dj-one posts twice [then] dj-two sees only the second (overwrite, no queue), [else stop].
[if] a send arrives within 40 ms of the last [then] 429 rate_limited and the slot keeps the earlier one, [else stop].
[if] the anchor is unknown or a fraction is outside [0, 1] or not finite [then] 422, [else stop].
[if] visible is missing or a fraction is a string or bool [then] 422, [else stop].
[if] the peer answers a malformed page (e.g. a cursor with no matching seq) [then] 502 peer_error, [else stop].
[if] the peer is unset or down [then] /cursor/peer answers 200 with peer.reachable false and the code, [else stop].
[if] the token listener forwards /cursor/latest [then] the cursor crosses it; a bad token is peer_refused, [else stop].
[if] the CLI runs b2b_cursor peer [then] it prints the peer's anchor; send posts a position, [else stop].
"""

from __future__ import annotations

import json
import threading
import time
from http.server import ThreadingHTTPServer
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from apps.b2b_pairing import peer_listener
from apps.b2b_session.b2b_cursor import CURSOR_ANCHORS, MIN_SEND_INTERVAL_MS, CursorSlot, parse_peer_latest
from apps.webui.server.routes import b2b_cursor, b2b_peer
from tests.webui.test_b2b_shout import _clean_env, _Flags, _free_port, served  # noqa: F401  # fixtures

pytestmark = [
    pytest.mark.requirement("B2BCURSOR-01"),
    pytest.mark.requirement("B2BCURSOR-02"),
    pytest.mark.requirement("B2BCURSOR-03"),
]


def _app(machine: str, flag_on: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.include_router(b2b_cursor.router, prefix="/api/v1")
    app.state.feature_flags = _Flags(flag_on)
    app.state.b2b_cursor_slot = CursorSlot(machine=machine)
    return app


@pytest.fixture
def pair(served: Any) -> tuple[str, str]:  # noqa: F811  # imported fixture
    one_url, two_url = served(_app("dj-one")), served(_app("dj-two"))
    assert httpx.put(f"{one_url}/api/v1/b2b/peer", json={"url": two_url}).status_code == 200
    assert httpx.put(f"{two_url}/api/v1/b2b/peer", json={"url": one_url}).status_code == 200
    return one_url, two_url


def _peer_cursor(url: str) -> dict[str, Any]:
    response = httpx.get(f"{url}/api/v1/b2b/cursor/peer")
    assert response.status_code == 200, response.text
    return response.json()


def _post(url: str, **body: Any) -> httpx.Response:
    return httpx.post(f"{url}/api/v1/b2b/cursor", json={"vx": 0.5, "vy": 0.5, "visible": True, **body})


def _wait_out_rate_limit() -> None:
    time.sleep((MIN_SEND_INTERVAL_MS + 5) / 1000)


# ---------------------------------------------------------------- flag


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/b2b/cursor"),
        ("GET", "/api/v1/b2b/cursor/latest"),
        ("GET", "/api/v1/b2b/cursor/peer"),
    ],
)
def test_every_cursor_route_is_403_with_the_flag_off(method: str, path: str) -> None:
    body = {"anchor": "mixer", "fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True}
    response = TestClient(_app("dj-one", flag_on=False)).request(method, path, json=body)
    assert response.status_code == 403, response.text


def test_a_malformed_post_is_403_not_422_with_the_flag_off() -> None:
    client = TestClient(_app("dj-one", flag_on=False))
    assert client.post("/api/v1/b2b/cursor", json={"anchor": "nowhere"}).status_code == 403
    # Control: the same body with the flag on is a 422, so the 403 above is the gate, not the body.
    assert TestClient(_app("dj-one")).post("/api/v1/b2b/cursor", json={"anchor": "nowhere"}).status_code == 422


def test_flag_on_control_latest_is_empty_and_peer_unset_is_named() -> None:
    client = TestClient(_app("dj-one"))
    assert client.get("/api/v1/b2b/cursor/latest").json()["cursor"] is None
    body = client.get("/api/v1/b2b/cursor/peer").json()
    assert body["peer"]["reachable"] is False and body["peer"]["code"] == "no_peer_url" and body["cursor"] is None


# ---------------------------------------------------------------- round trip


def test_cursor_crosses_and_is_latest_only(pair: tuple[str, str]) -> None:
    dj_one, dj_two = pair
    assert _post(dj_one, anchor="deck-1", fx=0.25, fy=0.75).status_code == 200
    seen = _peer_cursor(dj_two)
    assert seen["peer"]["reachable"] is True and seen["machine"] == "dj-one"
    cursor = seen["cursor"]
    assert (cursor["anchor"], cursor["fx"], cursor["fy"], cursor["vx"], cursor["visible"]) == (
        "deck-1",
        0.25,
        0.75,
        0.5,
        True,
    )
    assert 0 <= cursor["age_ms"] < 2000 and isinstance(seen["rtt_ms"], int)

    _wait_out_rate_limit()
    assert _post(dj_one, anchor="mixer", fx=0.5, fy=0.1, visible=False).status_code == 200
    second = _peer_cursor(dj_two)["cursor"]
    assert (second["anchor"], second["visible"], second["seq"]) == ("mixer", False, cursor["seq"] + 1)
    # The other direction is independent: dj_two has sent nothing.
    assert _peer_cursor(dj_one)["cursor"] is None


def test_sends_faster_than_the_cap_are_429_and_do_not_overwrite(
    pair: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    dj_one, dj_two = pair
    # Widen the window so a slow CI host cannot let the burst slip past a 40 ms cap.
    monkeypatch.setattr("apps.b2b_session.b2b_cursor.MIN_SEND_INTERVAL_MS", 5000)
    assert _post(dj_one, anchor="deck-2", fx=0.1, fy=0.1).status_code == 200
    burst = _post(dj_one, anchor="deck-2", fx=0.9, fy=0.9)
    assert burst.status_code == 429 and burst.json()["detail"]["code"] == "rate_limited"
    assert _peer_cursor(dj_two)["cursor"]["fx"] == 0.1
    monkeypatch.setattr("apps.b2b_session.b2b_cursor.MIN_SEND_INTERVAL_MS", MIN_SEND_INTERVAL_MS)
    _wait_out_rate_limit()  # control: the cap is a rate, not a lock
    assert _post(dj_one, anchor="deck-2", fx=0.9, fy=0.9).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"anchor": "deck-9", "fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": 1.5, "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": 0.5, "fy": -0.1, "vx": 0.5, "vy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": "nan", "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": "0.5", "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": True, "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": 0.5, "fy": 0.5, "vx": 1.01, "vy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": 0.5, "fy": 0.5, "visible": True},
        {"anchor": "mixer", "fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5},
        {"anchor": "mixer", "fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": "yes"},
        {"anchor": "mixer", "fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True, "fz": 0.5},
    ],
)
def test_bad_positions_are_422(body: dict[str, Any]) -> None:
    assert TestClient(_app("dj-one")).post("/api/v1/b2b/cursor", json=body).status_code == 422


def test_a_complete_strict_body_is_accepted() -> None:
    """Control for the 422 table: integer 0 and 1 are fractions too, visible may be false."""
    body = {"anchor": "mixer", "fx": 0, "fy": 1, "vx": 0.5, "vy": 0.5, "visible": False}
    assert TestClient(_app("dj-one")).post("/api/v1/b2b/cursor", json=body).status_code == 200


def test_every_declared_anchor_is_accepted() -> None:
    slot = CursorSlot(machine="dj-one")
    for anchor in CURSOR_ANCHORS:
        slot._at_mono = 0.0  # step past the rate cap without sleeping
        slot.post(anchor, {"fx": 0.0, "fy": 1.0, "vx": 0.5, "vy": 0.5}, True)
    assert slot.latest()["cursor"]["anchor"] == CURSOR_ANCHORS[-1]


def test_a_malformed_peer_page_is_rejected() -> None:
    with pytest.raises(TypeError):
        parse_peer_latest({"seq": 1})
    with pytest.raises(ValueError):
        parse_peer_latest(
            {
                "machine": "m",
                "epoch": "e",
                "seq": 1,
                "cursor": {
                    "anchor": "deck-1",
                    "fx": 2,
                    "fy": 0,
                    "vx": 0,
                    "vy": 0,
                    "visible": True,
                    "age_ms": 1,
                    "seq": 1,
                },
            }
        )
    assert parse_peer_latest({"machine": "m", "epoch": "e", "seq": 0, "cursor": None})["cursor"] is None


_GOOD_CURSOR = {"anchor": "deck-1", "fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5, "visible": True, "age_ms": 1, "seq": 3}


@pytest.mark.parametrize(
    "page",
    [
        {"machine": "m", "epoch": "e", "seq": 3, "cursor": {k: v for k, v in _GOOD_CURSOR.items() if k != "seq"}},
        {"machine": "m", "epoch": "e", "seq": 3, "cursor": {**_GOOD_CURSOR, "seq": True}},
        {"machine": "m", "epoch": "e", "seq": 3, "cursor": {**_GOOD_CURSOR, "seq": 2}},
        {"machine": "m", "epoch": "e", "seq": 0, "cursor": {**_GOOD_CURSOR, "seq": 0}},
        {"machine": "m", "epoch": "e", "seq": -1, "cursor": None},
        {"machine": "m", "epoch": "e", "seq": True, "cursor": None},
        {"machine": "m", "epoch": "e", "seq": 3, "cursor": None},
        {"machine": "m", "epoch": "e", "seq": 3, "cursor": {**_GOOD_CURSOR, "age_ms": -1}},
        {"machine": "m", "epoch": "e", "seq": 3, "cursor": {**_GOOD_CURSOR, "age_ms": True}},
        {"machine": "m", "epoch": "e", "seq": 3, "cursor": {**_GOOD_CURSOR, "fx": True}},
        {"epoch": "e", "seq": 3, "cursor": _GOOD_CURSOR},
        {"machine": 7, "epoch": "e", "seq": 3, "cursor": _GOOD_CURSOR},
        {"machine": "", "epoch": "e", "seq": 3, "cursor": _GOOD_CURSOR},
        {"machine": "m", "epoch": "e", "seq": 0},
    ],
)
def test_a_peer_cursor_without_a_matching_seq_is_rejected(page: dict[str, Any]) -> None:
    with pytest.raises((TypeError, ValueError)):
        parse_peer_latest(page)


def test_a_peer_cursor_with_its_page_seq_is_accepted() -> None:
    """Control: the shape CursorSlot.latest() really sends passes."""
    assert parse_peer_latest({"machine": "m", "epoch": "e", "seq": 3, "cursor": _GOOD_CURSOR})["cursor"]["seq"] == 3
    slot = CursorSlot(machine="dj-one")
    slot.post("mixer", {"fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5}, True)
    assert parse_peer_latest(slot.latest())["seq"] == 1


@pytest.mark.parametrize(
    "bad_cursor",
    [
        {k: v for k, v in _GOOD_CURSOR.items() if k != "seq"},
        {**_GOOD_CURSOR, "fx": 10**400},  # float() overflows: still a malformed page, never a 500
    ],
)
def test_a_malformed_peer_page_is_502_not_an_absent_peer(served: Any, bad_cursor: dict[str, Any]) -> None:  # noqa: F811
    broken = FastAPI()

    @broken.get("/api/v1/b2b/cursor/latest")
    def _latest() -> Response:
        page = {"machine": "m", "epoch": "e", "seq": 3, "cursor": bad_cursor}
        return Response(json.dumps(page), media_type="application/json")

    dj_one = served(_app("dj-one"))
    assert httpx.put(f"{dj_one}/api/v1/b2b/peer", json={"url": served(broken)}).status_code == 200
    response = httpx.get(f"{dj_one}/api/v1/b2b/cursor/peer")
    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "peer_error"


def test_a_peer_that_errors_is_502_not_unreachable(served: Any) -> None:  # noqa: F811
    """A 500 from the peer engine is a broken peer, not an absent one (control: down peer below is 200)."""
    broken = FastAPI()

    @broken.get("/api/v1/b2b/cursor/latest")
    def _latest() -> Response:
        return Response("boom", status_code=500)

    dj_one = served(_app("dj-one"))
    assert httpx.put(f"{dj_one}/api/v1/b2b/peer", json={"url": served(broken)}).status_code == 200
    response = httpx.get(f"{dj_one}/api/v1/b2b/cursor/peer")
    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "peer_error"


def test_a_down_peer_is_named_not_hidden(served: Any) -> None:  # noqa: F811
    dj_one = served(_app("dj-one"))
    dead = f"http://127.0.0.1:{_free_port()}"
    assert httpx.put(f"{dj_one}/api/v1/b2b/peer", json={"url": dead}).status_code == 200
    body = _peer_cursor(dj_one)
    assert body["peer"]["reachable"] is False and body["peer"]["code"] == "peer_unreachable"


# ---------------------------------------------------------------- listener


def test_cursor_crosses_the_token_listener(served: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    dj_one, dj_two = served(_app("dj-one")), served(_app("dj-two"))
    token = "s3cret-token-0123456789"
    listener = ThreadingHTTPServer(("127.0.0.1", 0), peer_listener.make_handler(dj_one, token))
    threading.Thread(target=listener.serve_forever, daemon=True).start()
    try:
        door = f"http://127.0.0.1:{listener.server_address[1]}"
        assert _post(dj_one, anchor="browser", fx=0.3, fy=0.6).status_code == 200
        assert httpx.put(f"{dj_two}/api/v1/b2b/peer", json={"url": door, "token": token}).status_code == 200
        assert _peer_cursor(dj_two)["cursor"]["anchor"] == "browser"
        assert (
            httpx.put(f"{dj_two}/api/v1/b2b/peer", json={"url": door, "token": "wrong-token-0123456789"}).status_code
            == 200
        )
        assert _peer_cursor(dj_two)["peer"]["code"] == "peer_refused"
        assert httpx.post(f"{door}/api/v1/b2b/cursor", headers={"Authorization": f"Bearer {token}"}).status_code == 405
    finally:
        listener.shutdown()


def test_the_demo_partner_door_serves_an_empty_cursor_slot() -> None:
    """[if] "Try a demo" points the peer at the demo door and it 404s the cursor route [then] the overlay reads a broken contract."""
    from apps.b2b_session.b2b_demo import DEMO_MACHINE, DemoPeerDoor
    from apps.b2b_session.b2b_shout import ShoutOutbox

    door = DemoPeerDoor(lambda _with_overview: {}, ShoutOutbox(machine=DEMO_MACHINE), "demo-token-0123456789")
    try:
        url = f"{door.url}{peer_listener.CURSOR_ROUTE}"
        refused = httpx.get(url, timeout=2.0)
        assert refused.status_code == 401, (
            f"control: the cursor route must still need the demo token, got {refused.status_code}"
        )
        answer = httpx.get(url, headers={"Authorization": "Bearer demo-token-0123456789"}, timeout=2.0)
        assert answer.status_code == 200, (
            f"if the demo door does not serve the cursor then a demo reads as peer_error: {answer.text}"
        )
        page = parse_peer_latest(answer.json())
        assert (page["machine"], page["seq"], page["cursor"]) == (DEMO_MACHINE, 0, None), page
    finally:
        door.stop()
