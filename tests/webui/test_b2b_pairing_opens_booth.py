"""B2BBOOTH-16134 acceptance: pairing two REAL engines opens the shared booth on both at once.

the maintainer, Wed 18 Nov 2026: "two linked sessions having four shared channels/decks". So with
``b2b.shared_booth`` on, B typing A's code is the whole front door: no START SHARED BOOTH click.
Two ``python -m apps.engine_core serve`` engines, real Bonjour (``/usr/bin/dns-sd``) on a random
service type, the real LAN door; nothing mocked.

- [if] B accepts A's code and the accept answer does not say the booth started [then] fail, [else stop]
- [if] either engine's booth is not open within OPEN_BUDGET_S, or A is not the inviter and the audio laptop [then] fail, [else stop]
- [if] the booth flag is off and pairing opens a booth anyway [then] fail, [else stop]
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.webui.test_b2b_pairing_two_engines import EngineProc, _make_engine

pytestmark = [
    pytest.mark.requirement("B2BBOOTH-16134"),
    pytest.mark.skipif(
        not Path("/usr/bin/dns-sd").exists(),
        reason="UNAVAILABLE: no /usr/bin/dns-sd (Bonjour) here, so LAN pairing cannot be exercised. Not a pass.",
    ),
]

OPEN_BUDGET_S = 20.0
BOOTH_FLAGS = {"link.tempo_sync": True, "b2b.shared_booth": True}


def _pair(a: EngineProc, b: EngineProc) -> dict:
    invite = a.api("POST", "/b2b/invite")
    assert invite.status_code == 200, invite.text
    accepted = b.api("POST", "/b2b/accept", {"code": invite.json()["code"]}, timeout=60.0)
    assert accepted.status_code == 200, accepted.text
    return accepted.json()


def _booth(engine: EngineProc) -> dict:
    response = engine.api("GET", "/b2b/booth")
    assert response.status_code == 200, f"{engine.name}: {response.text}"
    return response.json()


def _wait_open(engine: EngineProc) -> dict:
    deadline = time.monotonic() + OPEN_BUDGET_S
    view = _booth(engine)
    while time.monotonic() < deadline:
        if view["state"] in ("live", "opening") and view["side"] is not None:
            return view
        time.sleep(0.25)
        view = _booth(engine)
    raise AssertionError(f"{engine.name}: booth not open within {OPEN_BUDGET_S}s: {json.dumps(view)[:400]}")


@pytest.fixture()
def booth_engines(tmp_path: Path) -> Iterator[tuple[EngineProc, EngineProc]]:
    stype = f"_odjt{secrets.token_hex(3)}._tcp"
    a, b = _make_engine(tmp_path, "a", stype), _make_engine(tmp_path, "b", stype)
    for engine in (a, b):
        (engine.data_dir / "feature-flags.json").write_text(json.dumps(BOOTH_FLAGS))
    try:
        a.start()
        b.start()
        yield a, b
    finally:
        for engine in (a, b):
            if engine.proc is not None:
                engine.api("DELETE", "/b2b/booth")
                engine.api("DELETE", "/b2b/pairing")
            engine.stop()


def test_pairing_opens_the_shared_booth_on_both_laptops(booth_engines: tuple[EngineProc, EngineProc]) -> None:
    a, b = booth_engines
    status = _pair(a, b)
    assert status["booth_start"] == {"started": True, "code": None, "message": None}, status["booth_start"]
    view_a, view_b = _wait_open(a), _wait_open(b)
    assert view_a["side"] == "inviter" and view_b["side"] == "joiner", (view_a["side"], view_b["side"])
    assert view_a["settings"]["audio_laptop"] == "inviter", view_a["settings"]
    assert view_a["role"] == "audio" and view_b["role"] == "control", (view_a["role"], view_b["role"])


def test_pairing_with_the_booth_flag_off_opens_no_booth(tmp_path: Path) -> None:
    stype = f"_odjt{secrets.token_hex(3)}._tcp"
    a, b = _make_engine(tmp_path, "a", stype), _make_engine(tmp_path, "b", stype)
    for engine in (a, b):  # the booth is on by default (B2BBOOTH-16198): this proves its off switch
        (engine.data_dir / "feature-flags.json").write_text(json.dumps({**BOOTH_FLAGS, "b2b.shared_booth": False}))
    try:
        a.start()
        b.start()
        status = _pair(a, b)
        assert status["booth_start"] is None, status["booth_start"]
        assert a.api("GET", "/b2b/booth").status_code == 403
    finally:
        for engine in (a, b):
            if engine.proc is not None:
                engine.api("DELETE", "/b2b/pairing")
            engine.stop()


@pytest.mark.requirement("B2BPAIR-16134")
def test_pairing_by_address_needs_no_bonjour_and_opens_the_booth(booth_engines: tuple[EngineProc, EngineProc]) -> None:
    """B2BPAIR-16134: B types A's code and A's door address (a VPN such as Tailscale, where Bonjour
    cannot see across): it pairs without a Bonjour browse and the booth opens as on the LAN."""
    a, b = booth_engines
    code = a.api("POST", "/b2b/invite").json()["code"]
    bad = b.api("POST", "/b2b/accept", {"code": code, "address": "no-port-here"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "bad_address", bad.text
    accepted = b.api("POST", "/b2b/accept", {"code": code, "address": f"127.0.0.1:{a.door_port}"}, timeout=60.0)
    assert accepted.status_code == 200, accepted.text
    status = accepted.json()
    assert status["paired"] is True and status["role"] == "joiner" and status["selected_path"] == "address", status
    assert status["booth_start"]["started"] is True, status["booth_start"]
    assert _wait_open(a)["side"] == "inviter" and _wait_open(b)["side"] == "joiner"
