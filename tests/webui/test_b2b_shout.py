"""LINK-29..LINK-31: B2B shout bubbles between two engines (pull-only outboxes).

Real HTTP: "maintainer" and "peter" are two FastAPI apps on loopback ports, each pointed at
the other with PUT /api/v1/b2b/peer, and the listener case uses the real
``ThreadingHTTPServer``. The track store is a two-track in-test backend (the route only
calls ``get_track``).

[if] link.tempo_sync is off [then] every shout route answers 403, [else stop].
[if] maintainer shouts a preset [then] peter's feed shows it incoming and open, [else stop].
[if] peter replies up [then] maintainer's feed shows reply up on that outgoing shout, [else stop].
[if] maintainer acks the answered shout [then] it is no longer open on maintainer's side, [else stop].
[if] "I think this next..." is sent with no stable_id [then] it takes the selected row, else a stopped deck, else 409 no_track, [else stop].
[if] a non-track preset is sent with a stable_id, or an unknown preset [then] 422, [else stop].
[if] a reply names a shout the peer never sent [then] 404 unknown_shout, [else stop].
[if] the peer restarts (new epoch) [then] its old events are dropped, not skipped past, [else stop].
[if] the peer is unset or down [then] the feed still answers with peer.reachable false and the code, [else stop].
[if] the token listener forwards the outbox [then] shouts cross it; a bad token is peer_refused; audio paths are 404, [else stop].
"""

from __future__ import annotations

import contextlib
import itertools
import socket
import threading
import time
from collections.abc import Callable, Iterator
from http.server import ThreadingHTTPServer
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.b2b_pairing import peer_listener
from apps.b2b_session.b2b_shout import (
    EQ_HINT_PRESETS,
    HISTORY_LEN,
    SHOUT_BURST,
    SHOUT_PRESETS,
    SHOUT_REFILL_S,
    PeerCache,
    ShoutOutbox,
    build_feed,
)
from apps.webui.server import errors as server_errors
from apps.webui.server.backend import NotFoundError, Track
from apps.webui.server.deps import get_read_state
from apps.webui.server.routes import b2b_peer, b2b_shout

pytestmark = [
    pytest.mark.requirement("LINK-29"),
    pytest.mark.requirement("LINK-30"),
    pytest.mark.requirement("LINK-31"),
]

TRACKS = {
    "sid-sel": Track(stable_id="sid-sel", title="Selected Song", artist="Sel Artist", bpm=124.0, key="Am"),
    "sid-cued": Track(stable_id="sid-cued", title="Cued Song", artist="Cue Artist", bpm=128.0, key="8B"),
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


def _app(
    machine: str,
    flag_on: bool = True,
    mirror: dict[str, Any] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> FastAPI:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.include_router(b2b_shout.router, prefix="/api/v1")
    app.add_exception_handler(NotFoundError, server_errors.handle_not_found)  # type: ignore[arg-type]
    app.dependency_overrides[get_read_state] = _Tracks
    app.state.feature_flags = _Flags(flag_on)
    app.state.b2b_shout_outbox = ShoutOutbox(machine=machine, clock=clock)
    if mirror is not None:
        app.state.ui_mirror = mirror
    return app


def _mirror(selected: str | None, cued: str | None) -> dict[str, Any]:
    return {
        "browser": {"selected_row": selected},
        "decks": {"1": {"stable_id": "sid-playing", "playing": True}, "2": {"stable_id": cued, "playing": False}},
    }


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def served() -> Iterator[Any]:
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


@pytest.fixture
def pair(served: Any) -> tuple[str, str]:
    """Two engines, each pointed at the other directly (the SSH-tunnel shape)."""
    maintainer, peter = _app("maintainer", mirror=_mirror("sid-sel", "sid-cued")), _app("peter")
    maintainer_url, peter_url = served(maintainer), served(peter)
    assert httpx.put(f"{maintainer_url}/api/v1/b2b/peer", json={"url": peter_url}).status_code == 200
    assert httpx.put(f"{peter_url}/api/v1/b2b/peer", json={"url": maintainer_url}).status_code == 200
    return maintainer_url, peter_url


def _feed(url: str) -> dict[str, Any]:
    response = httpx.get(f"{url}/api/v1/b2b/shouts")
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- flag


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/b2b/shouts"),
        ("GET", "/api/v1/b2b/shouts/outbox"),
        ("POST", "/api/v1/b2b/shout"),
        ("POST", "/api/v1/b2b/shout/abc/reply"),
        ("POST", "/api/v1/b2b/shout/abc/ack"),
    ],
)
def test_every_shout_route_is_403_with_the_flag_off(method: str, path: str) -> None:
    response = TestClient(_app("maintainer", flag_on=False)).request(method, path, json={"preset_id": "sick", "reply": "up"})
    assert response.status_code == 403, response.text


def test_flag_on_control_feed_answers_200_without_a_peer() -> None:
    body = TestClient(_app("maintainer")).get("/api/v1/b2b/shouts").json()
    assert body["peer"] == {
        "url": None,
        "reachable": False,
        "code": "no_peer_url",
        "message": body["peer"]["message"],
        "channel": None,
    }
    assert [p["id"] for p in body["presets"]] == [p[0] for p in SHOUT_PRESETS] + [p[0] for p in EQ_HINT_PRESETS]
    assert body["incoming"] == [] and body["outgoing"] == []


# ---------------------------------------------------------------- round trip


def test_shout_reply_ack_round_trip(pair: tuple[str, str]) -> None:
    maintainer, peter = pair
    sent = httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "you_next"}).json()
    assert sent["text"] == "You take the next one" and sent["track"] is None and sent["from"] == "maintainer"

    incoming = _feed(peter)["incoming"]
    assert [(s["id"], s["text"], s["open"], s["reply"]) for s in incoming] == [
        (sent["id"], "You take the next one", True, None)
    ]
    assert _feed(maintainer)["outgoing"][0]["reply"] is None

    assert httpx.post(f"{peter}/api/v1/b2b/shout/{sent['id']}/reply", json={"reply": "up"}).status_code == 200
    assert _feed(peter)["incoming"][0]["open"] is False
    outgoing = _feed(maintainer)["outgoing"][0]
    assert (outgoing["reply"], outgoing["open"]) == ("up", True)
    assert _feed(maintainer)["peer"]["reachable"] is True

    assert httpx.post(f"{maintainer}/api/v1/b2b/shout/{sent['id']}/ack").status_code == 200
    assert _feed(maintainer)["outgoing"][0]["open"] is False


def test_reply_to_an_unknown_shout_is_404_and_a_bad_reply_is_422(pair: tuple[str, str]) -> None:
    maintainer, peter = pair
    missing = httpx.post(f"{peter}/api/v1/b2b/shout/deadbeef0000/reply", json={"reply": "up"})
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "unknown_shout"
    sent = httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "sick"}).json()
    _feed(peter)
    assert httpx.post(f"{peter}/api/v1/b2b/shout/{sent['id']}/reply", json={"reply": "maybe"}).status_code == 422
    assert httpx.post(f"{maintainer}/api/v1/b2b/shout/nope/ack").status_code == 404


@pytest.mark.requirement("LINK-86")
def test_eq_hint_presets_carry_deck_and_band_and_reach_the_peer(pair: tuple[str, str]) -> None:
    maintainer, peter = pair
    presets = {p["id"]: p for p in _feed(maintainer)["presets"]}
    assert presets["eq_kill_low_d2"] == {
        "id": "eq_kill_low_d2",
        "text": "Kill your low on deck 2?",
        "attaches_track": False,
        "eq_hint": {"deck": 2, "band": "low"},
        "needs_reply": True,
    }
    assert presets["eq_kill_low_d1"]["eq_hint"] == {"deck": 1, "band": "low"}
    assert all(p["eq_hint"] is None for pid, p in presets.items() if not pid.startswith("eq_"))
    sent = httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "eq_kill_low_d2"}).json()
    assert (sent["eq_hint"], sent["track"]) == ({"deck": 2, "band": "low"}, None)
    incoming = _feed(peter)["incoming"][-1]
    assert (incoming["text"], incoming["eq_hint"]) == ("Kill your low on deck 2?", {"deck": 2, "band": "low"})
    plain = httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "sick"}).json()
    assert plain["eq_hint"] is None


def test_eq_hint_never_carries_a_track() -> None:
    with pytest.raises(ValueError):
        ShoutOutbox(machine="maintainer").shout("eq_kill_low_d1", {"stable_id": "sid-sel"})
    client = TestClient(_app("maintainer", mirror=_mirror("sid-sel", None)))
    assert (
        client.post("/api/v1/b2b/shout", json={"preset_id": "eq_kill_low_d1", "stable_id": "sid-sel"}).status_code
        == 422
    )


@pytest.mark.requirement("LINK-94")
def test_free_text_shout_round_trip_and_limits(pair: tuple[str, str]) -> None:
    maintainer, peter = pair
    feed = _feed(maintainer)
    assert feed["free_text"] == {"id": "free_text", "max_chars": 80, "temporary": True}
    sent = httpx.post(
        f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "free_text", "text": "  can you   filter out  "}
    ).json()
    assert (sent["text"], sent["preset_id"], sent["track"]) == ("can you filter out", "free_text", None)
    incoming = _feed(peter)["incoming"][-1]
    assert incoming["text"] == "can you filter out" and incoming["open"] is True
    assert httpx.post(f"{peter}/api/v1/b2b/shout/{sent['id']}/reply", json={"reply": "wait"}).status_code == 200
    assert _feed(maintainer)["outgoing"][-1]["reply"] == "wait"
    for bad in (
        {"preset_id": "free_text", "text": "x" * 81},
        {"preset_id": "free_text", "text": "   "},
        {"preset_id": "free_text"},
        {"preset_id": "sick", "text": "hello"},
        {"preset_id": "free_text", "text": "hi", "stable_id": "sid-sel"},
    ):
        assert httpx.post(f"{maintainer}/api/v1/b2b/shout", json=bad).status_code == 422, bad
    assert httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "free_text", "text": "x" * 80}).status_code == 200


def test_new_presets_are_offered() -> None:
    texts = [p[1] for p in SHOUT_PRESETS]
    for wanted in (
        "Drop on the next 1?",
        "Bring it down?",
        "Big one next",
        "Need a minute",
        "Watch the levels",
        "Loop this?",
        "One-for-one?",
    ):
        assert wanted in texts


def test_presets_validated() -> None:
    client = TestClient(_app("maintainer", mirror=_mirror("sid-sel", None)))
    assert client.post("/api/v1/b2b/shout", json={"preset_id": "nope"}).status_code == 422
    assert client.post("/api/v1/b2b/shout", json={"preset_id": "sick", "stable_id": "sid-sel"}).status_code == 422


def test_history_keeps_the_last_ten(served: Any) -> None:
    ticks = itertools.count(step=SHOUT_REFILL_S)  # LINKSHOUT-01: one refill period between shouts
    maintainer, peter = served(_app("maintainer", clock=lambda: float(next(ticks)))), served(_app("peter"))
    assert httpx.put(f"{maintainer}/api/v1/b2b/peer", json={"url": peter}).status_code == 200
    assert httpx.put(f"{peter}/api/v1/b2b/peer", json={"url": maintainer}).status_code == 200
    for _ in range(HISTORY_LEN + 3):
        httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "sick"})
    assert len(_feed(peter)["incoming"]) == HISTORY_LEN
    assert len(_feed(maintainer)["outgoing"]) == HISTORY_LEN


# ---------------------------------------------------------------- track attach


@pytest.mark.parametrize(
    ("selected", "cued", "expect_sid", "expect_source"),
    [
        ("sid-sel", "sid-cued", "sid-sel", "selected"),
        (None, "sid-cued", "sid-cued", "deck 2"),
    ],
)
def test_next_track_attaches_selection_then_cued_deck(
    selected: str | None, cued: str | None, expect_sid: str, expect_source: str
) -> None:
    client = TestClient(_app("maintainer", mirror=_mirror(selected, cued)))
    sent = client.post("/api/v1/b2b/shout", json={"preset_id": "next_track"})
    assert sent.status_code == 200, sent.text
    track = sent.json()["track"]
    assert (track["stable_id"], track["source"]) == (expect_sid, expect_source)
    assert track["title"] == TRACKS[expect_sid].title and track["bpm"] == TRACKS[expect_sid].bpm
    assert track["key_camelot"] in ("8A", "8B")


def test_next_track_with_nothing_selected_or_cued_is_409() -> None:
    refused = TestClient(_app("maintainer", mirror=_mirror(None, None))).post(
        "/api/v1/b2b/shout", json={"preset_id": "next_track"}
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "no_track"
    unknown = TestClient(_app("maintainer")).post(
        "/api/v1/b2b/shout", json={"preset_id": "next_track", "stable_id": "sid-nope"}
    )
    assert unknown.status_code == 404


# ---------------------------------------------------------------- peer failure and restart


def test_dead_peer_keeps_the_feed_answering_with_the_code(served: Any) -> None:
    maintainer = served(_app("maintainer"))
    httpx.put(f"{maintainer}/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{_free_port()}"})
    feed = _feed(maintainer)
    assert feed["peer"]["reachable"] is False and feed["peer"]["code"] == "peer_unreachable"


def test_peer_restart_new_epoch_drops_old_events() -> None:
    old, new, cache = ShoutOutbox(machine="peter"), ShoutOutbox(machine="peter"), PeerCache()
    old.shout("sick", None)
    old.shout("wait", None)
    cache.absorb(old.since(0))
    assert cache.seq == 2
    fresh = new.shout("mix_out", None)
    cache.absorb(new.since(0))  # a since=2 page from the restarted peer would hide seq 1
    assert [e["id"] for e in cache.events] == [fresh["id"]]
    feed = build_feed(ShoutOutbox(machine="maintainer"), cache)
    assert [s["text"] for s in feed["incoming"]] == ["Mix out now?"]


# ---------------------------------------------------------------- token listener


def test_shouts_through_the_token_listener(served: Any) -> None:
    maintainer_url = served(_app("maintainer", mirror=_mirror("sid-sel", None)))
    token = "fixture-token-0123456789"
    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), peer_listener.make_handler(maintainer_url, token))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        door = f"http://127.0.0.1:{port}"
        peter = TestClient(_app("peter"))
        peter.put("/api/v1/b2b/peer", json={"url": door, "token": token})
        sent = httpx.post(f"{maintainer_url}/api/v1/b2b/shout", json={"preset_id": "next_track"}).json()
        feed = peter.get("/api/v1/b2b/shouts").json()
        assert feed["peer"]["reachable"] is True and feed["incoming"][0]["track"]["title"] == "Selected Song"
        assert feed["incoming"][0]["id"] == sent["id"]
        auth = {"Authorization": f"Bearer {token}"}
        assert httpx.get(f"{door}/api/v1/b2b/shouts/outbox?since=x", headers=auth).status_code == 422
        assert httpx.get(f"{door}/api/v1/b2b/shouts/outbox").status_code == 401
        assert httpx.post(f"{door}/api/v1/b2b/shout", headers=auth).status_code == 405
        # The door never serves track audio (LISTEN is not shipped).
        assert httpx.get(f"{door}/api/v1/b2b/shout/{sent['id']}/audio", headers=auth).status_code == 404
        wrong = TestClient(_app("peter"))
        wrong.put("/api/v1/b2b/peer", json={"url": door, "token": "wrong-token-wrong-token"})
        assert wrong.get("/api/v1/b2b/shouts").json()["peer"]["code"] == "peer_refused"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------- concurrency


class _RendezvousList(list):  # type: ignore[type-arg]
    """Holds each ``extend`` at a two-party barrier, so two unguarded absorbs are forced to
    overlap deterministically; under the lock the second never arrives and the first times out."""

    def __init__(self, barrier: threading.Barrier) -> None:
        super().__init__()
        self.barrier = barrier

    def extend(self, items: Any) -> None:
        with contextlib.suppress(threading.BrokenBarrierError):
            self.barrier.wait()
        super().extend(items)


def test_concurrent_absorbs_of_the_same_page_do_not_double_append() -> None:
    box = ShoutOutbox(machine="peter")
    box.shout("sick", None)
    box.shout("wait", None)
    page = box.since(0)
    cache = PeerCache(epoch=page["epoch"])
    cache.events = _RendezvousList(threading.Barrier(2, timeout=0.5))
    threads = [threading.Thread(target=cache.absorb, args=(page,)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert [e["seq"] for e in cache.events] == [1, 2], "the same peer events were appended twice"
    assert cache.seq == 2


@pytest.mark.requirement("LINK-104")
def test_statement_presets_need_no_reply_and_questions_still_do(pair: tuple[str, str]) -> None:
    # [if] "That was siiick" reaches the peer [then] its feed marks it needs_reply false
    # [if] a question preset or free text reaches the peer [then] needs_reply stays true (control)
    maintainer, peter = pair
    presets = {p["id"]: p for p in _feed(maintainer)["presets"]}
    assert presets["sick"]["needs_reply"] is False
    assert presets["mix_out"]["needs_reply"] is True
    assert {pid for pid, p in presets.items() if not p["needs_reply"]} == {
        "sick",
        "big_one_next",
        "need_minute",
        "watch_levels",
    }
    httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "sick"}).raise_for_status()
    httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "mix_out"}).raise_for_status()
    httpx.post(f"{maintainer}/api/v1/b2b/shout", json={"preset_id": "free_text", "text": "nice one"}).raise_for_status()
    incoming = _feed(peter)["incoming"][-3:]
    assert [(s["preset_id"], s["needs_reply"]) for s in incoming] == [
        ("sick", False),
        ("mix_out", True),
        ("free_text", True),
    ]
    assert [s["needs_reply"] for s in _feed(maintainer)["outgoing"][-3:]] == [False, True, True]


@pytest.mark.requirement("LINKSHOUT-01")
def test_a_shout_flood_is_429_with_retry_after() -> None:
    http = TestClient(_app("maintainer"))
    for _ in range(SHOUT_BURST):
        assert http.post("/api/v1/b2b/shout", json={"preset_id": "sick"}).status_code == 200
    refused = http.post("/api/v1/b2b/shout", json={"preset_id": "sick"})
    assert refused.status_code == 429, refused.text
    assert refused.json()["detail"]["code"] == "shout_rate_limited"
    assert int(refused.headers["retry-after"]) >= 1
