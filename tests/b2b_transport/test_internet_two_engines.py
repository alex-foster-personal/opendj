"""B2BNET-02..05 acceptance: two REAL engines pair through a REAL local relay and talk over it.

``python -m apps.engine_core serve`` twice (temp data dirs, ``link.tempo_sync`` on), and the
relay Worker in workerd via ``wrangler dev --local`` behind a loopback wire tap. Both engines
reach the relay only through ``MDT_B2B_RELAY_URL``. Nothing is mocked: the pairing, the Noise
session and the door answers are the production code paths, and the agent-facing CLI
(``opendj b2b_internet``) drives invite, accept and a door message.

- [if] ``opendj b2b_internet accept`` with a wrong code pairs, or exits 0 [then] fail
- [if] after accept either engine cannot read the other's now-playing over the relay [then] fail
- [if] a restarted engine does not reopen a fresh sealed session from its saved pairing [then] fail
- [if] the deck title, the token or the 6-character code crosses the relay readable [then] fail
- [if] an engine with no relay configured answers anything but 503 relay_unconfigured [then] fail
- [if] the API drops the named state, the invite deadline or connected_since (B2BNET-10/12) [then] fail
- [if] with only an internet pairing the PEER row, cursor, shouts or multicast probe cannot reach the partner,
  or the Link relay still reads "not paired" (B2BNET-14, B2BNET-15) [then] fail
- [if] two engines meet through the relay [then] they pair by code, read each other's decks and reconnect, [else stop]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from apps.b2b_transport.internet import INTERNET_PAIRING_FILE, RELAY_URL_ENV, parse_internet_code
from tests.b2b_transport.relay_harness import WireTap, free_port, local_relay, relay_or_skip
from tests.webui.test_b2b_pairing_two_engines import REPO, EngineProc, _make_engine

pytestmark = [
    pytest.mark.requirement("B2BNET-02"),
    pytest.mark.requirement("B2BNET-04"),
    pytest.mark.requirement("B2BNET-05"),
    relay_or_skip(),
]

TITLE_A, TITLE_B = "Relay Proof Anthem A7", "Relay Proof Anthem B9"


@pytest.fixture(scope="module")
def setup(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[EngineProc, EngineProc, WireTap]]:
    root = tmp_path_factory.mktemp("b2b-internet")
    with local_relay(root / "relay") as base:
        tap = WireTap(base)
        stype = "_odjinet._tcp"  # Bonjour is not used on this path; a private type keeps any LAN invite private
        a, b = _make_engine(root, "a", stype), _make_engine(root, "b", stype)
        for engine in (a, b):
            engine.env[RELAY_URL_ENV] = tap.url
        try:
            a.start()
            b.start()
            yield a, b, tap
        finally:
            a.stop()
            b.stop()
            tap.close()


def _cli(engine: EngineProc, *args: str, timeout: float = 90.0) -> tuple[int, dict[str, Any]]:
    """``opendj --json b2b_internet ...`` as a separate process aimed at ``engine``."""
    env = {**os.environ, "MUSIC_DJ_BACKEND_PORT": str(engine.port), "MUSIC_DJ_FRONTEND_PORT": str(free_port())}
    done = subprocess.run(
        [sys.executable, "-m", "apps.opendj_cli", "--json", "b2b_internet", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    try:
        payload = json.loads(done.stdout)
    except ValueError as exc:
        raise AssertionError(
            f"CLI printed no JSON (exit {done.returncode}): {done.stdout!r} {done.stderr[-2000:]!r}"
        ) from exc
    return done.returncode, payload


def _status(engine: EngineProc) -> dict[str, Any]:
    response = engine.api("GET", "/b2b/internet")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def _wait_connected(engine: EngineProc, budget: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + budget
    status = _status(engine)
    while not (status["channel"] or {}).get("connected"):
        assert time.monotonic() < deadline, f"{engine.name} never connected: {status}"
        time.sleep(0.3)
        status = _status(engine)
    return status


def _read_peer_deck(engine: EngineProc) -> dict[str, Any]:
    response = engine.api(
        "POST", "/b2b/internet/door", {"method": "GET", "path": "/api/v1/b2b/now-playing"}, timeout=40
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["status"] == 200, answer
    return answer["body"]  # type: ignore[no-any-return]


def test_two_engines_pair_through_the_relay_and_read_each_other(setup: tuple[EngineProc, EngineProc, WireTap]) -> None:
    a, b, tap = setup
    assert _status(a)["relay_url"] == tap.url and _status(a)["paired"] is False
    # Negative control for the peer-feature reads below: unpaired, there is no partner to read.
    assert b.api("GET", "/b2b/cursor/peer").json()["peer"]["code"] == "no_peer_url"

    rc, invite = _cli(a, "invite")
    assert rc == 0, invite
    nameplate, code6 = parse_internet_code(invite["code"])
    assert invite["open"] is True and invite["attempts_left"] == 5
    assert 43_000 < invite["expires_in_s"] <= 43_200 and invite["expires_at"].endswith("+00:00"), invite
    assert _status(a)["state"] == "inviting", _status(a)

    wrong = ("0" if code6[0] != "0" else "1") + code6[1:]
    rc, refused = _cli(b, "accept", f"{nameplate}-{wrong}")
    assert rc != 0 and refused["detail"]["code"] == "wrong_code", refused
    assert _status(a)["invite"]["attempts_left"] == 4
    assert _status(b)["paired"] is False

    rc, joined = _cli(b, "accept", invite["code"])
    assert rc == 0, joined
    assert joined["paired"] is True and joined["role"] == "joiner" and joined["peer_label"] == "Laptop A"
    status_a = _wait_connected(a)
    assert status_a["paired"] is True and status_a["role"] == "inviter"
    assert status_a["state"] == "connected" and status_a["channel"]["relay_connected"] is True, status_a
    assert status_a["channel"]["connected_since"], status_a
    _wait_connected(b)

    a.publish_deck(TITLE_A)
    b.publish_deck(TITLE_B)
    assert TITLE_A in json.dumps(_read_peer_deck(b)), "B could not read A's deck over the relay"
    assert TITLE_B in json.dumps(_read_peer_deck(a)), "A could not read B's deck over the relay"
    deadline = time.monotonic() + 10
    while _status(a)["peer_label"] != "Laptop B":
        assert time.monotonic() < deadline, f"A never learned B's label: {_status(a)}"
        time.sleep(0.2)

    rc, via_cli = _cli(b, "door", "GET", "/api/v1/b2b/now-playing")
    assert rc == 0 and TITLE_A in json.dumps(via_cli), via_cli
    _peer_features_ride_the_internet_channel(a, b)

    # A restart reopens the channel from the saved pairing, with a fresh Noise session.
    b.stop()
    b.start()
    assert _wait_connected(b)["paired"] is True
    assert TITLE_A in json.dumps(_read_peer_deck(b)), "B could not read A after a restart"

    token = _token_anywhere(a.data_dir)
    assert token == _token_anywhere(b.data_dir), "the two engines saved different tokens"
    readable = tap.capture.readable()
    # Positive control: the nameplate is public by design, so the tap must see it in the joiner's URL.
    assert f"/v1/nameplates/{nameplate}/ws?side=joiner".encode() in readable, "the tap saw no rendezvous"
    for secret, name in [
        (token.encode(), "token"),
        (code6.encode(), "6-character code"),
        (TITLE_A.encode(), "deck title A"),
        (TITLE_B.encode(), "deck title B"),
        (b"Laptop A", "label A"),
        (b"Laptop B", "label B"),
    ]:
        assert secret not in readable and secret not in tap.capture.all_bytes(), f"the relay could read the {name}"


def _peer_features_ride_the_internet_channel(a: EngineProc, b: EngineProc) -> None:
    """B2BNET-14/15: no LAN peer is configured on either engine, so every read below can only
    have crossed the relay; the Link relay sees the internet pairing as a pairing."""
    for engine in (a, b):
        peer = engine.api("GET", "/b2b/peer").json()
        assert peer["url"] is None, f"{engine.name} has a LAN peer, so this would not prove the relay path: {peer}"
    row = b.api("GET", "/b2b/peer/now-playing")
    assert row.status_code == 200, row.text
    assert row.json()["peer"]["decks"][0]["title"] == TITLE_A and row.json()["channel"] == "internet", row.json()
    cursor = b.api("GET", "/b2b/cursor/peer").json()
    assert cursor["peer"]["reachable"] is True and cursor["peer"]["channel"] == "internet", cursor
    shouts = a.api("GET", "/b2b/shouts").json()
    assert shouts["peer"]["reachable"] is True and shouts["peer"]["channel"] == "internet", shouts["peer"]
    mcast = a.api("GET", "/b2b/multicast").json()
    assert mcast["peer_channel"]["state"] == "up" and mcast["peer_channel"]["source"] == "internet", mcast[
        "peer_channel"
    ]
    relay = a.api("GET", "/link/relay").json()
    assert relay["reason"] != "not paired" and relay["channel"] == "internet", relay
    for engine in (a, b):  # B2BNET-16: the room traffic each side reports, what the relay budget is sized on
        traffic = _status(engine)["channel"]
        assert min(traffic[k] for k in ("frames_sent", "bytes_sent", "frames_received", "bytes_received")) > 0, traffic
        assert traffic["bytes_sent"] > traffic["frames_sent"], traffic  # bytes, not a second frame count
    # Precedence control: a LAN peer, once set, wins over the live internet pairing; cleared, the
    # internet pairing carries the reads again.
    assert b.api("PUT", "/b2b/peer", {"url": a.base}).status_code == 200
    assert b.api("GET", "/b2b/cursor/peer").json()["peer"]["channel"] == "lan", (
        "the internet pairing shadowed a LAN peer"
    )
    assert b.api("PUT", "/b2b/peer", {"url": None}).status_code == 200
    assert b.api("GET", "/b2b/cursor/peer").json()["peer"]["channel"] == "internet"


def _token_anywhere(data_dir: Path) -> str:
    found = list(data_dir.rglob(INTERNET_PAIRING_FILE))
    assert len(found) == 1, f"expected one saved internet pairing under {data_dir}, found {found}"
    assert (found[0].stat().st_mode & 0o777) == 0o600, "the pairing file holds the token; it must be 0600"
    return str(json.loads(found[0].read_text())["token"])


def test_no_relay_configured_is_a_named_refusal(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path, "c", "_odjinet._tcp")
    engine.env.pop(RELAY_URL_ENV, None)
    engine.start()
    try:
        status = _status(engine)
        assert status["relay_url"] is None and RELAY_URL_ENV in status["relay_error"]
        assert status["state"] == "unconfigured" and RELAY_URL_ENV in status["state_reason"], status
        refused = engine.api("POST", "/b2b/internet/invite")
        assert refused.status_code == 503 and refused.json()["detail"]["code"] == "relay_unconfigured", refused.text
    finally:
        engine.stop()
