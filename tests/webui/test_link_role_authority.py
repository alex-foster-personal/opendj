"""LINKROLE-01/02 over HTTP: two real engines on loopback ports, each pointed at the other.

The engine owns the take-over rule now, so these drive only routes, never a page.
- [if] B takes over after seeing A's claim [then] A follows with the reason on its next read of B,
  and both engines report one ON AIR [else two laptops ON AIR]
- [if] A cannot reach B at all but B reads A [then] B's later take-over still reaches A (on B's
  read) and A follows [else one-sided staleness keeps both ON AIR]
- [if] both took over while apart (same number) [then] once connected the lower engine id keeps
  it, the other follows, both agree [else a throw left both ON AIR]
- [if] the live peer is ON AIR [then] this engine's POST /link/tempo is 409 not_your_turn and the
  session tempo is unchanged; after taking over it is accepted (control)
- [if] the peer answers [then] the answer carries the one liveness verdict; a refusal carries the
  age of the last good answer, never live
- [if] the peer's listener is an older build that refuses the claim parameter [then] the read
  still works without it and the engine records that the peer takes no claims
- [if] a claim parameter is malformed [then] 422, and nothing is observed

[if] two engines disagree on ON AIR or tempo authority over HTTP [then] fail, [else stop].
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from http.server import ThreadingHTTPServer
from time import monotonic
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from apps.b2b_pairing import peer_listener
from apps.b2b_session.b2b_demo import VirtualLink
from apps.engine_core.build_info import BUILD_IDENTITY_STATE_ATTR, BuildIdentity, BuildInfoOut
from apps.webui.server.routes import b2b_peer, link_tempo

pytestmark = [pytest.mark.requirement("LINKROLE-01"), pytest.mark.requirement("LINKROLE-02")]


class _Flags:
    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return True


def _mirror() -> dict[str, Any]:
    empty = {"stable_id": None, "playing": False, "position": {"ms": 0}}
    return {"master_deck": None, "decks": {"1": empty, "2": empty, "3": empty, "4": empty}}


def _engine(label: str) -> FastAPI:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.include_router(link_tempo.router, prefix="/api/v1")
    app.state.feature_flags = _Flags()
    app.state.ui_mirror = _mirror()
    app.state.ui_mirror_received_monotonic = monotonic()
    return app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def served() -> Iterator[Callable[[FastAPI], str]]:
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


class Pair:
    def __init__(self, served: Callable[[FastAPI], str]) -> None:
        self.app_a, self.app_b = _engine("a"), _engine("b")
        self.a, self.b = served(self.app_a), served(self.app_b)
        self.point(self.a, self.b)
        self.point(self.b, self.a)

    @staticmethod
    def point(at: str, peer_url: str | None) -> None:
        response = httpx.put(f"{at}/api/v1/b2b/peer", json={"url": peer_url})
        assert response.status_code == 200, response.text

    @staticmethod
    def take_over(at: str) -> dict[str, Any]:
        response = httpx.post(f"{at}/api/v1/link/role", json={"role": "on_air"})
        assert response.status_code == 200, response.text
        return response.json()

    @staticmethod
    def read_peer(at: str) -> httpx.Response:
        return httpx.get(f"{at}/api/v1/b2b/peer/now-playing")

    @staticmethod
    def role(at: str) -> dict[str, Any]:
        response = httpx.get(f"{at}/api/v1/link/role")
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def pair(served: Callable[[FastAPI], str]) -> Pair:
    return Pair(served)


def test_a_later_take_over_makes_the_other_engine_follow_with_the_reason(pair: Pair) -> None:
    assert pair.take_over(pair.a)["took_seq"] == 1
    assert pair.read_peer(pair.b).status_code == 200  # B sees A's claim
    assert pair.take_over(pair.b)["took_seq"] == 2, "a press after seeing seq 1 is numbered 2"
    assert pair.read_peer(pair.a).status_code == 200  # A reads B's later claim
    a, b = pair.role(pair.a), pair.role(pair.b)
    assert (a["role"], b["role"]) == ("following", "on_air"), (a, b)
    assert a["reason"] is not None and "took over just after you" in a["reason"]
    clock = httpx.get(f"{pair.a}/api/v1/link/clock").json()
    assert (clock["role"], clock["took_seq"]) == ("following", None)
    assert clock["role_reason"] == a["reason"], "the page reads the reason on its clock poll"
    assert clock["engine_id"] == a["engine_id"], "the page reads its own id from the clock"


def test_a_one_way_partition_still_delivers_the_later_claim(pair: Pair) -> None:
    pair.point(pair.a, f"http://127.0.0.1:{_free_port()}")  # A can no longer reach B
    pair.take_over(pair.a)
    assert pair.read_peer(pair.a).json()["detail"]["code"] == "peer_unreachable", "control: A is cut off"
    assert pair.read_peer(pair.b).status_code == 200  # B reads A: sees seq 1, delivers its own claim
    pair.take_over(pair.b)
    assert pair.role(pair.a)["role"] == "on_air", "control: A has not heard B's take-over yet"
    assert pair.read_peer(pair.b).status_code == 200  # B's next read carries its ON AIR claim to A
    a = pair.role(pair.a)
    assert a["role"] == "following", a
    assert pair.role(pair.b)["role"] == "on_air"


def test_a_tie_from_apart_resolves_to_the_lower_engine_id_on_both(pair: Pair) -> None:
    pair.point(pair.a, None)
    pair.point(pair.b, None)
    assert pair.take_over(pair.a)["took_seq"] == pair.take_over(pair.b)["took_seq"] == 1
    pair.point(pair.a, pair.b)
    pair.point(pair.b, pair.a)
    pair.read_peer(pair.a)
    pair.read_peer(pair.b)
    a, b = pair.role(pair.a), pair.role(pair.b)
    lower = pair.a if a["engine_id"] < b["engine_id"] else pair.b
    roles = {pair.a: a["role"], pair.b: b["role"]}
    assert sorted(roles.values()) == ["following", "on_air"], (a, b)
    assert roles[lower] == "on_air", "the tie goes to the lower engine id"
    loser = pair.role(pair.b if lower == pair.a else pair.a)
    assert "same moment" in loser["reason"]


def test_peer_answer_carries_liveness_and_a_refusal_carries_the_last_age(pair: Pair) -> None:
    answer = pair.read_peer(pair.a).json()
    liveness = answer["liveness"]
    assert liveness["live"] is True and 0 <= liveness["age_ms"] <= liveness["max_age_ms"] == 3000.0
    del pair.app_b.state.ui_mirror  # B's page closes
    refused = pair.read_peer(pair.a)
    assert refused.status_code == 502 and refused.json()["detail"]["code"] == "peer_no_page"
    detail_liveness = refused.json()["detail"]["liveness"]
    assert detail_liveness["age_ms"] is not None and detail_liveness["age_ms"] >= liveness["age_ms"]
    assert pair.role(pair.a)["peer_liveness"]["max_age_ms"] == 3000.0


def test_never_answered_reads_not_live_with_no_age(pair: Pair) -> None:
    liveness = pair.role(pair.a)["peer_liveness"]
    assert liveness == {"live": False, "age_ms": None, "max_age_ms": 3000.0}


def test_claim_capability_is_proven_by_the_peer_echo(pair: Pair) -> None:
    assert pair.role(pair.a)["peer_takes_claims"] is None
    assert pair.read_peer(pair.a).json()["peer"]["link_claim_received"] is True
    assert pair.role(pair.a)["peer_takes_claims"] is True


def test_a_malformed_claim_is_refused_and_not_observed(pair: Pair) -> None:
    response = httpx.get(f"{pair.a}/api/v1/b2b/now-playing", params={"link_claim": "on_air.1.bad id"})
    assert response.status_code == 422
    assert pair.role(pair.a)["peer_claim"] is None


def test_an_older_listener_that_refuses_the_claim_still_answers(pair: Pair, monkeypatch: pytest.MonkeyPatch) -> None:
    older = tuple(
        (pattern, methods, {k: v for k, v in params.items() if k != "link_claim"})
        for pattern, methods, params in peer_listener.ALLOWED
    )
    monkeypatch.setattr(peer_listener, "ALLOWED", older)
    token = "t" * 32
    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), peer_listener.make_handler(pair.b, token))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        response = httpx.put(f"{pair.a}/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{port}", "token": token})
        assert response.status_code == 200
        answer = pair.read_peer(pair.a)
        assert answer.status_code == 200, answer.text
        assert pair.role(pair.a)["peer_takes_claims"] is False
    finally:
        server.shutdown()


def test_the_tempo_is_refused_while_the_live_peer_holds_the_turn(pair: Pair, monkeypatch: pytest.MonkeyPatch) -> None:
    link = VirtualLink(bpm=120.0)
    try:
        monkeypatch.setenv("MDT_CARABINER_PORT", str(link.port))
        assert httpx.post(f"{pair.a}/api/v1/link", json={"enabled": True}).status_code == 200
        pair.take_over(pair.b)
        assert pair.read_peer(pair.a).status_code == 200  # A sees B ON AIR, live
        refused = httpx.post(f"{pair.a}/api/v1/link/tempo", json={"bpm": 128.0})
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_your_turn", refused.text
        time.sleep(0.2)
        assert httpx.get(f"{pair.a}/api/v1/link").json()["bpm"] == 120.0, "the session tempo was not written"
        pair.take_over(pair.a)
        accepted = httpx.post(f"{pair.a}/api/v1/link/tempo", json={"bpm": 128.0})
        assert accepted.status_code == 200, f"control: ON AIR may write the tempo: {accepted.text}"
    finally:
        httpx.post(f"{pair.a}/api/v1/link", json={"enabled": False})
        link.stop()


@pytest.mark.requirement("LINKROLE-03")
def test_a_timeline_jump_demotion_is_the_engines_decision(pair: Pair) -> None:
    pair.take_over(pair.a)
    assert pair.read_peer(pair.a).status_code == 200  # A sees B, live and FOLLOWING
    kept = httpx.post(
        f"{pair.a}/api/v1/link/role", json={"role": "following", "reason": "jumped", "cause": "timeline_jump"}
    )
    assert kept.status_code == 200 and kept.json()["role"] == "on_air", (
        f"the following partner did not take over: {kept.text}"
    )
    plain = httpx.post(f"{pair.a}/api/v1/link/role", json={"role": "following"})
    assert plain.json()["role"] == "following", "control: an explicit FOLLOW always follows"


def _identity(sha: str) -> BuildIdentity:
    return BuildIdentity(
        info=BuildInfoOut(
            source="repo",
            engine_version="0.1",
            git_sha=sha,
            git_sha_full=sha * 5,
            git_branch="b",
            git_dirty=False,
            built_at_utc="2026-10-15T00:00:00Z",
            built_at_kind="engine-start",
            app_version="1.0.0-alpha.2",
        ),
        failure=None,
    )


@pytest.mark.requirement("LINKBUILD-01")
def test_both_engines_compare_the_partners_build(pair: Pair) -> None:
    setattr(pair.app_a.state, BUILD_IDENTITY_STATE_ATTR, _identity("aaaaaaa"))
    setattr(pair.app_b.state, BUILD_IDENTITY_STATE_ATTR, _identity("bbbbbbb"))
    seen_by_a, seen_by_b = pair.read_peer(pair.a).json(), pair.read_peer(pair.b).json()
    assert seen_by_a["peer"]["build"]["git_sha"] == "bbbbbbb"
    for seen, ours, theirs in ((seen_by_a, "aaaaaaa", "bbbbbbb"), (seen_by_b, "bbbbbbb", "aaaaaaa")):
        verdict = seen["peer_build"]
        assert verdict["verdict"] == "different_build", verdict
        assert (verdict["ours"]["git_sha"], verdict["theirs"]["git_sha"]) == (ours, theirs)
    setattr(pair.app_b.state, BUILD_IDENTITY_STATE_ATTR, _identity("aaaaaaa"))
    assert pair.read_peer(pair.a).json()["peer_build"]["verdict"] == "same", "control: the same build reads same"


@pytest.mark.requirement("LINKBUILD-01")
def test_the_own_stamp_reads_the_engines_build_identity_or_says_why_not() -> None:
    stamp = b2b_peer.build_stamp_of(_identity("abc1234"))
    assert (stamp["git_sha"], stamp["app_version"], stamp["identity_error"]) == ("abc1234", "1.0.0-alpha.2", None)
    failed = b2b_peer.build_stamp_of(BuildIdentity(info=None, failure="manifest missing"))
    assert (failed["git_sha"], failed["identity_error"]) == (None, "manifest missing")
    assert "not resolved" in b2b_peer.build_stamp_of(None)["identity_error"]


@pytest.mark.requirement("LINKLANE-01")
def test_the_clock_answer_carries_the_lane_lead_on_both_engines(pair: Pair, monkeypatch: pytest.MonkeyPatch) -> None:
    pair.take_over(pair.a)
    assert pair.read_peer(pair.b).status_code == 200 and pair.read_peer(pair.a).status_code == 200
    lead_a, lead_b = pair.role(pair.a)["lane_lead"], pair.role(pair.b)["lane_lead"]
    assert (lead_a, lead_b) == ("self", "peer"), "exactly one engine leads, and both agree which"
    assert pair.role(pair.b)["lane_lead_reason"]
    clock = httpx.post(f"{pair.b}/api/v1/link/role", json={"role": "following", "reason": "stay"}).json()
    assert (clock["lane_lead"], bool(clock["lane_lead_reason"])) == ("peer", True), (
        "the clock answer the page polls carries it"
    )
