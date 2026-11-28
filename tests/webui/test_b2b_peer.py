"""LINK-24..LINK-26: PEER decks (now-playing, the peer proxy, the token-guarded listener).

Real HTTP throughout: the "other laptop" is a second FastAPI app served by uvicorn on
a loopback port, and the listener is the real ``ThreadingHTTPServer``. The ui-mirror
document is the shape ``buildUiMirror`` publishes (ui-mirror.ts), set the way the PUT
route stores it.

[if] link.tempo_sync is off [then] every /b2b route answers 403, [else stop].
[if] no performance page has published a mirror [then] now-playing is 503 no_ui_mirror, [else stop].
[if] a deck is playing [then] its position and beat are projected by the mirror age at its tempo ratio, [else stop].
[if] a deck is paused [then] its position is not projected, [else stop].
[if] the overview has 38400 points [then] it is capped to 2000 per band with a stable hash, [else stop].
[if] an overview cannot be built [then] the deck still answers with overview null and the reason, [else stop].
[if] no peer URL is set [then] the proxy is 409 no_peer_url; a dead port is 502 peer_unreachable, [else stop].
[if] the peer's flag is off [then] the proxy is 502 peer_refused naming the 403, [else stop].
[if] the listener gets a wrong token, another path or a POST [then] 401 / 404 / 405, [else stop].
[if] the page publishes a take-over claim [then] the answer carries it as ``link`` (null when absent or malformed), [else stop].
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from time import monotonic
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.b2b_pairing import peer_listener
from apps.b2b_session.peer_now_playing import OVERVIEW_MAX_POINTS, key_notations, listing_preview_bands, shape_overview
from apps.webui.server.routes import b2b_peer, link_tempo

pytestmark = [
    pytest.mark.requirement("LINK-24"),
    pytest.mark.requirement("LINK-25"),
    pytest.mark.requirement("LINK-26"),
]


class _Flags:
    def __init__(self, on: bool) -> None:
        self.on = on

    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return self.on


def _mirror(playing: bool = True) -> dict[str, Any]:
    deck = {
        "stable_id": "sid-peer-1",
        "title": "Fixture Song",
        "artist": "Fixture Artist",
        "key": "Am",
        "bpm": 120.0,
        "effective_bpm": 126.0,
        "position": {"ms": 30_000, "bars_beats": "16.1", "phrase": 2},
        "playing": playing,
        "duration_ms": 240_000,
        "beat_at_position": 60.0,
    }
    empty = {
        "stable_id": None,
        "title": None,
        "artist": None,
        "key": None,
        "bpm": None,
        "effective_bpm": None,
        "position": {"ms": 0, "bars_beats": None, "phrase": None},
        "playing": False,
    }
    return {"master_deck": 1, "decks": {"1": deck, "2": empty, "3": empty, "4": empty}}


def _app(flag_on: bool, mirror: dict[str, Any] | None, age_s: float = 0.0) -> FastAPI:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.state.feature_flags = _Flags(flag_on)
    if mirror is not None:
        app.state.ui_mirror = mirror
        app.state.ui_mirror_received_monotonic = monotonic() - age_s
    return app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def served() -> Iterator[Any]:
    """Serve FastAPI apps on real loopback ports; yields a start(app) -> base_url function."""
    servers: list[uvicorn.Server] = []

    def start(app: FastAPI) -> str:
        port = _free_port()
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        deadline = time.monotonic() + 5
        while not server.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.02)
        servers.append(server)
        return f"http://127.0.0.1:{port}"

    yield start
    for server in servers:
        server.should_exit = True


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(b2b_peer.PEER_URL_ENV, raising=False)
    monkeypatch.delenv(b2b_peer.PEER_TOKEN_ENV, raising=False)
    monkeypatch.setenv(b2b_peer.MACHINE_LABEL_ENV, "fixture-laptop")


# ---------------------------------------------------------------- flag and shape


@pytest.mark.parametrize("path", ["/api/v1/b2b/now-playing", "/api/v1/b2b/peer", "/api/v1/b2b/peer/now-playing"])
def test_every_route_is_403_with_the_flag_off(path: str) -> None:
    response = TestClient(_app(False, _mirror())).get(path)
    assert response.status_code == 403, response.text
    assert "link.tempo_sync" in response.text


def test_flag_on_control_answers_200() -> None:
    assert TestClient(_app(True, _mirror())).get("/api/v1/b2b/now-playing").status_code == 200


def test_no_mirror_is_503_named() -> None:
    response = TestClient(_app(True, None)).get("/api/v1/b2b/now-playing")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "no_ui_mirror"


def test_playing_deck_shape_and_projection() -> None:
    body = TestClient(_app(True, _mirror(playing=True), age_s=1.0)).get("/api/v1/b2b/now-playing").json()
    assert body["machine"] == "fixture-laptop"
    assert body["stale"] is False
    assert [d["deck"] for d in body["decks"]] == [1], "empty decks must be skipped"
    deck = body["decks"][0]
    assert deck["title"] == "Fixture Song" and deck["artist"] == "Fixture Artist"
    assert (deck["key_camelot"], deck["key_musical"]) == ("8A", "Am")
    assert deck["bpm"] == 120.0 and deck["current_bpm"] == 126.0
    assert deck["duration_s"] == 240.0
    # 1 s at rate 126/120 = 1.05 s of track; beat advances 126/60 = 2.1 beats.
    assert deck["position_s"] == pytest.approx(31.05, abs=0.05)
    assert deck["beat"] == pytest.approx(62.1, abs=0.1)
    assert deck["is_master"] is True
    assert deck["overview"] is None and deck["overview_hash"] is None


def test_paused_deck_is_not_projected() -> None:
    body = TestClient(_app(True, _mirror(playing=False), age_s=1.0)).get("/api/v1/b2b/now-playing").json()
    deck = body["decks"][0]
    assert deck["position_s"] == 30.0 and deck["beat"] == 60.0


def test_old_mirror_is_stale_and_projection_is_capped() -> None:
    body = TestClient(_app(True, _mirror(playing=True), age_s=10.0)).get("/api/v1/b2b/now-playing").json()
    assert body["stale"] is True
    assert body["decks"][0]["position_s"] == pytest.approx(30.0 + 2.0 * 1.05, abs=0.01)


@pytest.mark.requirement("LINK-92")
@pytest.mark.requirement("LINKROLE-01")
def test_the_take_over_claim_on_the_answer_is_the_engines_never_the_mirrors() -> None:
    """LINKROLE-01: ``link`` on the now-playing answer is this ENGINE's role authority. A claim the
    page puts in its mirror (``link_session.take_over``, the old M-72 wire) is ignored."""
    forged = {"role": "on_air", "took_seq": 99, "peer_id": "a" * 32}
    app = _app(True, {**_mirror(), "link_session": {"role": "on_air", "take_over": forged}})
    body = TestClient(app).get("/api/v1/b2b/now-playing").json()
    engine_id = link_tempo.role_authority(app).engine_id
    assert body["link"] == {"role": "following", "took_seq": None, "peer_id": engine_id}
    assert body["link_claim_received"] is False
    link_tempo.role_authority(app).take_over()
    assert TestClient(app).get("/api/v1/b2b/now-playing").json()["link"] == {
        "role": "on_air",
        "took_seq": 1,
        "peer_id": engine_id,
    }


@pytest.mark.requirement("LINK-113")
def test_link_phrase_rides_the_answer_and_is_null_when_absent_or_malformed() -> None:
    """LINK-113: ``link_session.phrase`` (the peer's own MASTER or Link-count lane grid) travels as
    ``link_phrase`` with all three fields, so the other laptop draws the same grid; never a default."""
    good = {"beat_in_phrase": 9.25, "bar_phase_beats": 1.0, "source": "master"}
    mirror = {**_mirror(), "link_session": {"phrase": good}}
    body = TestClient(_app(True, mirror)).get("/api/v1/b2b/now-playing").json()
    assert body["link_phrase"] == good, "if the peer's lane grid does not ride the answer then broken"
    link = {**good, "bar_phase_beats": 0, "source": "link"}
    assert TestClient(_app(True, {**_mirror(), "link_session": {"phrase": link}})).get(
        "/api/v1/b2b/now-playing"
    ).json()["link_phrase"] == {**link, "bar_phase_beats": 0.0}
    assert TestClient(_app(True, _mirror())).get("/api/v1/b2b/now-playing").json()["link_phrase"] is None
    for bad in (
        None,
        {},
        {"beat_in_phrase": 9.25},
        {**good, "beat_in_phrase": "9"},
        {**good, "beat_in_phrase": True},
        {**good, "beat_in_phrase": 16.0},
        {**good, "beat_in_phrase": -0.5},
        {**good, "beat_in_phrase": float("nan")},
        {**good, "bar_phase_beats": 4.0},
        {**good, "bar_phase_beats": None},
        {**good, "source": "deck"},
        {**good, "source": None},
    ):
        broken = {**_mirror(), "link_session": {"phrase": bad}}
        assert TestClient(_app(True, broken)).get("/api/v1/b2b/now-playing").json()["link_phrase"] is None, bad


def test_key_notations_both_ways() -> None:
    assert key_notations("8A") == ("8A", "Am")
    assert key_notations("F#m") == ("11A", "F#m")
    assert key_notations("C") == ("8B", "C")
    assert key_notations(None) == (None, None)
    assert key_notations("not-a-key") == (None, None)


def test_overview_is_capped_with_a_stable_hash() -> None:
    n = 38_400
    preview = {"low": [i / n for i in range(n)], "mid": [0.5] * n, "high": [0.25] * n}
    shaped = shape_overview(preview, "tri")
    assert shaped["length"] == OVERVIEW_MAX_POINTS
    assert all(len(shaped[b]) == OVERVIEW_MAX_POINTS for b in ("low", "mid", "high"))
    assert shaped["low"][-1] == pytest.approx((n - 1) / n)  # bucket max keeps the peak
    assert shape_overview(preview, "tri")["hash"] == shaped["hash"]
    preview["mid"][0] = 0.9
    assert shape_overview(preview, "tri")["hash"] != shaped["hash"]
    small = shape_overview({"low": [0.1] * 400, "mid": [0.2] * 400, "high": [0.3] * 400}, "tri")
    assert small["length"] == 400, "a 400-point preview is passed through, not stretched"


def test_listing_preview_bytes_decode_interleaved() -> None:
    import base64

    raw = bytes([10, 20, 30, 40, 50, 60])
    bands = listing_preview_bands(base64.b64encode(raw).decode(), 60)
    assert bands == {"low": [10 / 60, 40 / 60], "mid": [20 / 60, 50 / 60], "high": [30 / 60, 1.0]}
    with pytest.raises(ValueError):
        listing_preview_bands(base64.b64encode(b"\x01\x02").decode(), 2)


def test_overview_failure_answers_null_with_the_reason() -> None:
    response = TestClient(_app(True, _mirror())).get("/api/v1/b2b/now-playing?with_overview=1")
    assert response.status_code == 200, response.text
    deck = response.json()["decks"][0]
    assert deck["overview"] is None
    assert isinstance(deck["overview_error"], str) and deck["overview_error"].startswith("no overview")


# ---------------------------------------------------------------- peer proxy


def test_proxy_without_peer_url_is_409() -> None:
    response = TestClient(_app(True, _mirror())).get("/api/v1/b2b/peer/now-playing")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "no_peer_url"


def test_proxy_dead_port_is_peer_unreachable() -> None:
    client = TestClient(_app(True, _mirror()))
    assert client.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{_free_port()}"}).status_code == 200
    response = client.get("/api/v1/b2b/peer/now-playing")
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "peer_unreachable"


def test_proxy_reads_a_real_peer_and_names_a_refusal(served: Any) -> None:
    peer_on = served(_app(True, _mirror()))
    peer_off = served(_app(False, _mirror()))
    client = TestClient(_app(True, None))
    client.put("/api/v1/b2b/peer", json={"url": peer_on})
    body = client.get("/api/v1/b2b/peer/now-playing").json()
    assert body["peer_url"] == peer_on
    assert body["peer"]["decks"][0]["title"] == "Fixture Song"
    assert body["rtt_ms"] >= 0
    client.put("/api/v1/b2b/peer", json={"url": served(_app(True, None))})
    no_page = client.get("/api/v1/b2b/peer/now-playing")
    assert (no_page.status_code, no_page.json()["detail"]["code"]) == (502, "peer_no_page")
    client.put("/api/v1/b2b/peer", json={"url": peer_off})
    refused = client.get("/api/v1/b2b/peer/now-playing")
    assert refused.status_code == 502
    assert refused.json()["detail"]["code"] == "peer_refused"
    assert "403" in refused.json()["detail"]["message"]


def test_peer_url_from_env_and_runtime_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(b2b_peer.PEER_URL_ENV, "http://127.0.0.1:17711")
    client = TestClient(_app(True, None))
    assert client.get("/api/v1/b2b/peer").json() == {
        "url": "http://127.0.0.1:17711",
        "token_set": False,
        "source": "env",
    }
    client.put("/api/v1/b2b/peer", json={"url": "http://10.0.0.2:17710/", "token": "x" * 20})
    assert client.get("/api/v1/b2b/peer").json() == {
        "url": "http://10.0.0.2:17710",
        "token_set": True,
        "source": "runtime",
    }
    assert client.put("/api/v1/b2b/peer", json={"url": "ftp://x"}).status_code == 422


# ---------------------------------------------------------------- listener


@pytest.fixture
def listener(served: Any) -> Iterator[tuple[str, str]]:
    engine = served(_app(True, _mirror()))
    token = "fixture-token-0123456789"
    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), peer_listener.make_handler(engine, token))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}", token
    server.shutdown()
    server.server_close()


def test_listener_serves_only_the_one_route_with_the_token(listener: tuple[str, str]) -> None:
    url, token = listener
    ok = httpx.get(f"{url}/api/v1/b2b/now-playing", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and ok.json()["decks"][0]["title"] == "Fixture Song"
    assert httpx.get(f"{url}/api/v1/b2b/now-playing").status_code == 401
    assert httpx.get(f"{url}/api/v1/b2b/now-playing", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert httpx.get(f"{url}/api/v1/link/clock", headers={"Authorization": f"Bearer {token}"}).status_code == 404
    assert httpx.post(f"{url}/api/v1/b2b/now-playing", headers={"Authorization": f"Bearer {token}"}).status_code == 405


def test_proxy_through_the_listener_with_a_token(listener: tuple[str, str]) -> None:
    url, token = listener
    client = TestClient(_app(True, None))
    client.put("/api/v1/b2b/peer", json={"url": url, "token": token})
    assert client.get("/api/v1/b2b/peer/now-playing").json()["peer"]["machine"] == "fixture-laptop"
    client.put("/api/v1/b2b/peer", json={"url": url, "token": "wrong-token-wrong-token"})
    refused = client.get("/api/v1/b2b/peer/now-playing")
    assert refused.json()["detail"]["code"] == "peer_refused"


def test_listener_refuses_to_start_without_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(peer_listener.TOKEN_ENV, raising=False)
    assert peer_listener.main(["--engine", "http://127.0.0.1:1", "--port", str(_free_port())]) == 2
    monkeypatch.setenv(peer_listener.TOKEN_ENV, "x" * 20)
    assert peer_listener.main(["--engine", "http://10.0.0.5:8702", "--port", str(_free_port())]) == 2
