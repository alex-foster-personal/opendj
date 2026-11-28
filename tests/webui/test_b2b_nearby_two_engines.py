"""B2BNEAR-02..05 acceptance: two REAL engines find each other nearby, ask, decline, accept, reconnect.

Same harness as ``test_b2b_pairing_two_engines``: ``python -m apps.engine_core serve`` twice on
hand-picked free ports, temp data dirs, ``link.tempo_sync`` on, real Bonjour through
``/usr/bin/dns-sd`` on a random service type (so no real laptop on this LAN sees them, nor
they it). Nothing is mocked: requests and answers cross the real LAN doors.

- [if] either engine lists itself, or does not list the other with its DJ name [then] fail
- [if] an Ask pairs anyone before Accept, or a Decline pairs [then] fail
- [if] after Accept either side cannot read the other's decks over the paired door [then] fail
- [if] Reconnect needs a code or a prompt, or a reconnect from a laptop that forgot is honored [then] fail
- [if] a 4th Ask within a minute is not refused rate_limited [then] fail
- [if] ``opendj b2b_nearby list`` does not show the same nearby Open DJ as the route [then] fail
- [if] two real engines meet nearby [then] only Accept pairs them, then both read each other and reconnect, [else stop]
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.b2b_pairing.b2b_nearby import CHALLENGE, RECONNECT, reconnect_proof
from tests.webui.test_b2b_pairing_two_engines import EngineProc, _cli, _make_engine, _peer_title

pytestmark = [
    pytest.mark.requirement("B2BNEAR-02"),
    pytest.mark.requirement("B2BNEAR-03"),
    pytest.mark.requirement("B2BNEAR-04"),
    pytest.mark.requirement("B2BNEAR-05"),
    pytest.mark.skipif(
        not Path("/usr/bin/dns-sd").exists(),
        reason="UNAVAILABLE: no /usr/bin/dns-sd (Bonjour) here, so nearby discovery cannot be exercised. Not a pass.",
    ),
]

FIND_BUDGET_S = 30.0


@pytest.fixture(scope="module")
def engines(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[EngineProc, EngineProc]]:
    root = tmp_path_factory.mktemp("b2b-nearby")
    stype = f"_odjn{secrets.token_hex(3)}._tcp"
    a, b = _make_engine(root, "a", stype), _make_engine(root, "b", stype)
    try:
        a.start()
        b.start()
        yield a, b
    finally:
        a.stop()
        b.stop()


def _nearby(engine: EngineProc) -> dict[str, Any]:
    response = engine.api("GET", "/b2b/nearby?wait=true", timeout=30.0)
    assert response.status_code == 200, f"{engine.name}: {response.text}"
    return response.json()  # type: ignore[no-any-return]


def _find(engine: EngineProc, label: str, **expect: Any) -> dict[str, Any]:
    """Poll ``engine``'s nearby list until ``label`` appears with ``expect`` fields; the last list on failure."""
    deadline = time.monotonic() + FIND_BUDGET_S
    listing: dict[str, Any] = {}
    while time.monotonic() < deadline:
        listing = _nearby(engine)
        for peer in listing["nearby"]:
            if peer["label"] == label and all(peer[k] == v for k, v in expect.items()):
                return peer  # type: ignore[no-any-return]
        time.sleep(1.0)
    raise AssertionError(f"{engine.name} never listed {label} with {expect}: {listing}")


def _paired(engine: EngineProc) -> bool:
    return bool(engine.api("GET", "/b2b/pairing").json()["paired"])


def _outgoing_state(engine: EngineProc, want: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    outgoing: dict[str, Any] = {}
    while time.monotonic() < deadline:
        outgoing = _nearby(engine)["outgoing"]
        if outgoing and outgoing["state"] == want:
            return outgoing
        time.sleep(0.5)
    raise AssertionError(f"{engine.name} outgoing never reached {want}: {outgoing}")


def _incoming(engine: EngineProc) -> list[dict[str, Any]]:
    response = engine.api("GET", "/b2b/nearby/requests")
    assert response.status_code == 200, response.text
    return response.json()["requests"]  # type: ignore[no-any-return]


def test_each_lists_the_other_by_name_and_never_itself(engines: tuple[EngineProc, EngineProc]) -> None:
    a, b = engines
    for engine in (a, b):  # listing starts on the first nearby call (the B2B tab opening, or an agent)
        assert engine.api("GET", "/b2b/nearby").json()["me"]["listed"] is True
    a_seen_by_b = _find(b, "Laptop A", accepting=True, remembered=False)
    _find(a, "Laptop B", accepting=True, remembered=False)
    for engine, label in ((a, "Laptop A"), (b, "Laptop B")):
        listing = _nearby(engine)
        assert listing["me"]["label"] == label and listing["me"]["listed"] is True
        assert all(p["id"] != listing["me"]["device_id"] for p in listing["nearby"]), f"{engine.name} lists itself"
    assert a_seen_by_b["id"] == a.api("GET", "/b2b/pairing").json()["device_id"]
    assert a_seen_by_b["path"] in ("bridge", "wired", "wifi"), a_seen_by_b
    # B2BNEAR-05: the CLI twin shows the same entry.
    cli = _cli(b, "b2b_nearby", "list")
    assert cli.returncode == 0, cli.stdout + cli.stderr
    assert any(p["id"] == a_seen_by_b["id"] for p in json.loads(cli.stdout)["nearby"]), cli.stdout


def test_ask_waits_decline_does_not_pair_cancel_withdraws(engines: tuple[EngineProc, EngineProc]) -> None:
    a, b = engines
    a_entry = _find(b, "Laptop A")
    asked = b.api("POST", "/b2b/nearby/request", {"id": a_entry["id"]})
    assert asked.status_code == 200, asked.text
    assert asked.json()["outgoing"]["state"] == "pending" and asked.json()["outgoing"]["to_label"] == "Laptop A"
    waiting = _incoming(a)
    assert [r["from_label"] for r in waiting] == ["Laptop B"], waiting
    assert 0 < waiting[0]["expires_in_s"] <= 60
    time.sleep(1.5)
    assert not _paired(a) and not _paired(b), "if an Ask pairs before Accept then anyone nearby pairs at will"
    twice = b.api("POST", "/b2b/nearby/request", {"id": a_entry["id"]})
    assert twice.status_code == 409 and twice.json()["detail"]["code"] == "request_pending", twice.text

    declined = a.api("POST", f"/b2b/nearby/requests/{waiting[0]['id']}/decline")
    assert declined.status_code == 200 and declined.json()["asker_told"] is True, declined.text
    assert _outgoing_state(b, "declined")["detail"] is None
    assert not _paired(a) and not _paired(b), "if Decline pairs then Decline is a lie"
    assert _incoming(a) == []

    b.api("POST", "/b2b/nearby/request", {"id": a_entry["id"]}).raise_for_status()
    assert len(_incoming(a)) == 1
    cancelled = b.api("DELETE", "/b2b/nearby/request")
    assert cancelled.status_code == 200 and cancelled.json()["outgoing"]["state"] == "cancelled", cancelled.text
    assert _incoming(a) == [], "if a cancelled Ask still shows on the other laptop then Accept pairs a ghost"

    unknown = b.api("POST", "/b2b/nearby/request", {"id": "f" * 32})
    assert unknown.status_code == 404 and unknown.json()["detail"]["code"] == "not_nearby"


def test_accept_pairs_both_and_each_reads_the_other(engines: tuple[EngineProc, EngineProc]) -> None:
    a, b = engines
    a.publish_deck("Track On A")
    b.publish_deck("Track On B")
    a_entry = _find(b, "Laptop A")
    b.api("POST", "/b2b/nearby/request", {"id": a_entry["id"]}).raise_for_status()
    rid = _incoming(a)[0]["id"]
    accepted = a.api("POST", f"/b2b/nearby/requests/{rid}/accept")
    assert accepted.status_code == 200, accepted.text
    status_a = accepted.json()
    assert status_a["paired"] is True and status_a["role"] == "inviter" and status_a["peer_label"] == "Laptop B"
    assert _outgoing_state(b, "accepted")
    status_b = b.api("GET", "/b2b/pairing").json()
    assert status_b["paired"] is True and status_b["role"] == "joiner" and status_b["peer_label"] == "Laptop A"
    assert status_b["selected_path"] in ("bridge", "wired", "wifi"), status_b
    assert _peer_title(b) == "Track On A"
    assert _peer_title(a) == "Track On B"
    again = a.api("POST", f"/b2b/nearby/requests/{rid}/accept")
    assert again.status_code == 404 and again.json()["detail"]["code"] == "no_request"

    # 4th Ask from B within the minute (1 declined, 1 cancelled, 1 accepted): refused by A's door.
    limited = b.api("POST", "/b2b/nearby/request", {"id": a_entry["id"]})
    assert limited.status_code == 429 and limited.json()["detail"]["code"] == "rate_limited", limited.text


def test_reconnect_without_code_or_prompt_then_refused_once_forgotten(engines: tuple[EngineProc, EngineProc]) -> None:
    a, b = engines
    assert _paired(a) and _paired(b), "runs after the accept test"
    a_entry = _find(b, "Laptop A", remembered=True)
    _find(a, "Laptop B", remembered=True)
    reconnected = b.api("POST", "/b2b/nearby/reconnect", {"id": a_entry["id"]})
    assert reconnected.status_code == 200 and reconnected.json()["paired"] is True, reconnected.text
    assert _incoming(a) == [], "if Reconnect prompts the other laptop then it is an Ask"
    assert _peer_title(b) == "Track On A" and _peer_title(a) == "Track On B"

    unknown = b.api("POST", "/b2b/nearby/reconnect", {"id": "f" * 32})
    assert unknown.status_code == 404 and unknown.json()["detail"]["code"] == "not_nearby"

    # A forgets. B still holds the token, so B's door-level reconnect proof is right for B and
    # wrong for A: A must refuse it (the negative control of the 200 above).
    token_b = json.loads((b.data_dir / "state" / "b2b-pairing.json").read_text())["token"]
    a.api("DELETE", "/b2b/pairing").raise_for_status()
    door = f"http://127.0.0.1:{a.door_port}"
    challenge = httpx.get(f"{door}{CHALLENGE}", timeout=3).json()
    proof = reconnect_proof(
        token_b, b"asker", challenge["nonce"], challenge["device_id"], f"127.0.0.1:{a.door_port}", "b" * 32, b.door_port
    )
    refused = httpx.post(
        f"{door}{RECONNECT}",
        json={
            "nonce": challenge["nonce"],
            "device_id": "b" * 32,
            "label": "Laptop B",
            "door_port": b.door_port,
            "proof": proof,
        },
        timeout=3,
    )
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "not_remembered", refused.text
    assert not _paired(a), "if a forgotten laptop re-pairs on reconnect then Forget is a lie"
    _find(b, "Laptop A", remembered=False)
    after = b.api("POST", "/b2b/nearby/reconnect", {"id": a_entry["id"]})
    assert after.status_code == 409 and after.json()["detail"]["code"] == "not_remembered", after.text
    b.api("DELETE", "/b2b/pairing")
