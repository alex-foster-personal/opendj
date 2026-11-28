"""LINK-121: the engine re-dials Carabiner by itself after Carabiner restarts, only while joined.

Real ``CarabinerClient`` (socket, reader thread, parser) against ``SimCarabiner``, a loopback
server speaking Carabiner's line protocol, restarted on the SAME port the way launchd KeepAlive
relaunches the real one. The real-Carabiner restart runs in the netns rig
(``tests/b2b_e2e/test_carabiner_rejoin_e2e.py``).

Regression lines:
  - if a joined client does not reconnect after Carabiner comes back on its port then broken
  - if the snapshot during the outage does not say "Carabiner restarting, rejoining" then broken
  - if a client the user turned off (stop()) dials the restarted Carabiner then broken
  - if a joined POST /api/v1/link during the outage clears the joined intent (enabled false) then broken
  - if the route does not report the rejoin and then connected again on its own then broken
  - if the back-off between failed dials grows without a cap then broken

[if] a joined client does not rejoin after Carabiner restarts on its port [then] fail, [else stop].
"""

from __future__ import annotations

import socket
import time
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.ableton_link import carabiner
from apps.ableton_link.carabiner import REJOINING, CarabinerClient
from apps.webui.server.routes import link_tempo as link_routes
from tests.ableton_link.carabiner_sim import SimCarabiner

pytestmark = [pytest.mark.requirement("LINK-121")]

#: Back-off is capped at 2 s, so a relaunch is seen within one cap plus a status poll.
RECONNECT_DEADLINE_S = 5.0


def _wait_for(predicate: Callable[[], bool], deadline_s: float = RECONNECT_DEADLINE_S) -> float:
    started = time.monotonic()
    while time.monotonic() - started < deadline_s:
        if predicate():
            return time.monotonic() - started
        time.sleep(0.05)
    raise AssertionError(f"condition not met within {deadline_s} s")


def test_joined_client_rejoins_a_restarted_carabiner_and_says_so_meanwhile() -> None:
    first = SimCarabiner(peers=1)
    port = first.port
    client = CarabinerClient(port=port)
    client.start()
    try:
        _wait_for(lambda: client.snapshot().connected)
        first.close()
        _wait_for(lambda: not client.snapshot().connected)
        during = client.snapshot()
        assert during.error is not None and during.error.startswith(REJOINING), during
        assert during.rejoining is True, during
        time.sleep(1.0)  # a relaunch is not instant: several dials must fail and back off
        second = SimCarabiner(peers=2, port=port)
        try:
            took = _wait_for(lambda: client.snapshot().connected and client.snapshot().peers == 2)
            after = client.snapshot()
            assert after.error is None and after.rejoining is False, after
            print(f"[INFO] reconnected {took:.2f} s after Carabiner came back")
        finally:
            second.close()
    finally:
        client.stop()


def test_a_client_turned_off_never_dials_the_restarted_carabiner() -> None:
    first = SimCarabiner(peers=1)
    port = first.port
    client = CarabinerClient(port=port)
    client.start()
    _wait_for(lambda: client.snapshot().connected)
    first.close()
    _wait_for(lambda: not client.snapshot().connected)
    client.stop()  # the user turned Link off during the outage
    second = SimCarabiner(peers=1, port=port)
    try:
        time.sleep(3 * carabiner.REDIAL_BACKOFF_S[-1])
        assert second.accepted == 0, f"a stopped client dialed Carabiner {second.accepted} time(s)"
        # Control: the sim does count a real dial.
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            _wait_for(lambda: second.accepted == 1, 2.0)
    finally:
        second.close()


def test_backoff_is_capped() -> None:
    delays = [carabiner.redial_delay_s(attempt) for attempt in range(1, 50)]
    assert delays[0] <= 0.5 and max(delays) == carabiner.REDIAL_BACKOFF_S[-1] <= 2.0, delays
    assert delays == sorted(delays), delays


class _Flags:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


def test_route_keeps_the_joined_intent_through_a_503_and_reconnects(monkeypatch: pytest.MonkeyPatch) -> None:
    first = SimCarabiner(peers=1)
    port = first.port
    monkeypatch.setenv("MDT_CARABINER_PORT", str(port))
    app = FastAPI()
    app.include_router(link_routes.router, prefix="/api/v1")
    app.state.feature_flags = _Flags()
    http = TestClient(app)
    try:
        assert http.post("/api/v1/link", json={"enabled": True}).status_code == 200
        _wait_for(lambda: http.get("/api/v1/link").json()["connected"])
        first.close()
        _wait_for(lambda: not http.get("/api/v1/link").json()["connected"])
        pressed = http.post("/api/v1/link", json={"enabled": True})  # LINK pressed during the outage
        assert pressed.status_code == 503, pressed.text
        assert pressed.json()["detail"].startswith(REJOINING), pressed.text
        status = http.get("/api/v1/link").json()
        assert status["enabled"] is True, f"the 503 cleared the joined intent: {status}"
        assert status["error"].startswith(REJOINING), status
        second = SimCarabiner(peers=1, port=port)
        try:
            _wait_for(lambda: http.get("/api/v1/link").json()["connected"])
            assert http.get("/api/v1/link").json()["error"] is None
        finally:
            second.close()
    finally:
        http.post("/api/v1/link", json={"enabled": False})
