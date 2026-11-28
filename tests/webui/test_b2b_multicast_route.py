"""B2BMCAST-03/05: ``GET /api/v1/b2b/multicast`` and ``/b2b/multicast/self``, and the door allowlist.

A bare FastAPI app built the way tests/webui/test_link_transports.py builds one. The two-app
test runs laptop B as a REAL uvicorn server behind the REAL token-guarded ``peer_listener``
door, and gives laptop A a REAL ``CarabinerClient`` dialing the repo's own Carabiner-protocol
server (``b2b_demo.VirtualLink``) with its peer hidden, so A counts 0 Link peers. A reads B's
self report over HTTP; nothing in the chain is mocked.

- [if] either route answers while link.tempo_sync is off [then] broken
- [if] /multicast/self invents Link facts with no Link client [then] broken
- [if] no partner is not link_off_local + peer_channel none + nearby not_paired [then] broken
- [if] the B2B door does not forward /api/v1/b2b/multicast/self [then] broken
- [if] A, with B reachable but B's LINK off, does not say link_off_remote [then] broken
- [if] a wrong door token reads as anything but refused + unknown [then] broken
- [if] A reads B's self report through the door [then] the verdict follows B's real Link state, [else stop]
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.ableton_link.carabiner import CarabinerClient
from apps.b2b_pairing.peer_listener import MULTICAST_SELF_ROUTE, admit_peer_read, make_handler
from apps.b2b_session.b2b_demo import VirtualLink
from apps.webui.server.routes import b2b_multicast, b2b_peer
from apps.webui.server.routes import link_tempo as link_routes
from tests.waits import start_uvicorn_in_thread

pytestmark = [pytest.mark.requirement("B2BMCAST-03"), pytest.mark.requirement("B2BMCAST-05")]

DOOR_TOKEN = "b2bmcast-route-test-token-0123"
FIRST_STATUS_BUDGET_S = 5.0


class _Flags:
    def __init__(self, on: bool) -> None:
        self.on = on

    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return self.on


def _app(tmp_path: Path, name: str, flag_on: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(link_routes.router, prefix="/api/v1")
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.include_router(b2b_multicast.router, prefix="/api/v1")
    app.state.feature_flags = _Flags(flag_on)
    state_dir = tmp_path / name
    state_dir.mkdir()
    app.state.state_db_path = str(state_dir / "state.db")
    app.state.port = 1  # the pairing service only needs a port to exist; no pairing is opened here
    return app


@pytest.fixture(autouse=True)
def _no_ambient_peer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(b2b_peer.PEER_URL_ENV, raising=False)
    monkeypatch.delenv(b2b_peer.PEER_TOKEN_ENV, raising=False)
    monkeypatch.setenv("MDT_B2B_MACHINE_LABEL", "Laptop B")


def test_flag_off_is_403_on_both_routes(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path, "a", flag_on=False))
    for route in ("/api/v1/b2b/multicast", "/api/v1/b2b/multicast/self"):
        response = client.get(route)
        assert response.status_code == 403, f"if {route} answers with the flag off then broken: {response.status_code}"
        assert "link.tempo_sync" in response.json()["detail"]


def test_self_with_no_link_client(tmp_path: Path) -> None:
    body = TestClient(_app(tmp_path, "a")).get("/api/v1/b2b/multicast/self").json()
    assert body == {
        "label": "Laptop B",
        "link": {"enabled": False, "connected": False, "peers": None, "connected_for_s": None},
        "nearby": {"listed": False},
    }, f"if /self invents Link facts with no client then broken: {body}"


def test_no_partner_is_link_off_local_channel_none_not_paired(tmp_path: Path) -> None:
    response = TestClient(_app(tmp_path, "a")).get("/api/v1/b2b/multicast")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["link"]["state"] == "link_off_local", (
        f"if no Link client is not link_off_local then broken: {body['link']}"
    )
    assert body["peer_channel"]["state"] == "none" and body["peer_channel"]["url"] is None, body["peer_channel"]
    assert body["nearby"]["state"] == "not_paired", (
        f"if an unpaired laptop is not not_paired then broken: {body['nearby']}"
    )
    assert body["peer"] is None and body["message"] is None and body["hold_s"] == 10.0, body


def test_door_allowlist_forwards_multicast_self() -> None:
    assert MULTICAST_SELF_ROUTE == "/api/v1/b2b/multicast/self"
    token = "Bearer fixture-token"
    admitted = admit_peer_read(MULTICAST_SELF_ROUTE, "GET", token, token.encode(), b"refused")
    assert admitted == MULTICAST_SELF_ROUTE, "if the door does not forward /api/v1/b2b/multicast/self then broken"
    # Negative control: a neighbouring route is still refused, so the allowlist did not widen.
    neighbour = admit_peer_read("/api/v1/b2b/multicast", "GET", token, token.encode(), b"refused")
    assert isinstance(neighbour, tuple) and neighbour[0] == 404, neighbour


# ----------------------------------------------------------------- two real laptops


def _bound_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    return sock


def _joined_link(app: FastAPI) -> tuple[VirtualLink, CarabinerClient]:
    """A real CarabinerClient on ``app`` dialing a VirtualLink with its one peer hidden (0 peers)."""
    link = VirtualLink(bpm=124.0)
    link.set_peer_visible(False)
    client = CarabinerClient(port=link.port)
    client.start()
    deadline = time.monotonic() + FIRST_STATUS_BUDGET_S
    while client.snapshot().peers is None:
        if time.monotonic() > deadline:
            raise RuntimeError(f"HANG: no Carabiner status line from the VirtualLink within {FIRST_STATUS_BUDGET_S} s")
        time.sleep(0.02)
    setattr(app.state, link_routes._STATE_KEY, client)  # the key the routes read, so a rename cannot desync
    return link, client


@pytest.fixture
def laptop_b(tmp_path: Path) -> Iterator[tuple[FastAPI, str]]:
    """Laptop B: a real uvicorn engine behind the real token-guarded peer_listener door."""
    app = _app(tmp_path, "b")
    sock = _bound_socket()
    engine_port = sock.getsockname()[1]
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning", lifespan="off"),
        what="laptop B engine",
        sockets=[sock],
    )
    door = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(f"http://127.0.0.1:{engine_port}", DOOR_TOKEN))
    door_thread = threading.Thread(target=door.serve_forever, daemon=True)
    door_thread.start()
    try:
        yield app, f"http://127.0.0.1:{door.server_address[1]}"
    finally:
        door.shutdown()
        door.server_close()
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()


def test_a_reads_b_over_the_door_link_off_remote_then_waiting(tmp_path: Path, laptop_b: tuple[FastAPI, str]) -> None:
    app_b, door_url = laptop_b
    app_a = _app(tmp_path, "a")
    links: list[tuple[VirtualLink, CarabinerClient]] = [_joined_link(app_a)]
    try:
        a = TestClient(app_a)
        assert a.put("/api/v1/b2b/peer", json={"url": door_url, "token": DOOR_TOKEN}).status_code == 200

        body = a.get("/api/v1/b2b/multicast").json()
        channel = body["peer_channel"]
        assert channel["state"] == "up" and channel["report"] == "known" and channel["http_status"] == 200, (
            f"if A cannot read B's self report through the door then broken: {channel}"
        )
        assert body["peer"]["label"] == "Laptop B" and body["peer"]["link"]["enabled"] is False, body["peer"]
        assert body["link"]["state"] == "link_off_remote", (
            f"if B with LINK off is not link_off_remote then broken: {body['link']}"
        )
        assert (
            body["message"]["code"] == "link_off_remote" and body["message"]["headline"] == "Laptop B's Link is off"
        ), body["message"]

        # B presses LINK (also 0 peers): both joined and B answers, so A must WAIT, never name the network yet.
        links.append(_joined_link(app_b))
        body = a.get("/api/v1/b2b/multicast").json()
        assert body["peer"]["link"]["enabled"] is True and body["peer"]["link"]["connected"] is True, body["peer"]
        assert body["link"]["state"] == "waiting", f"if a fresh 0-peer pair is not waiting then broken: {body['link']}"
        assert 0 < body["link"]["remaining_s"] <= 10.0, body["link"]
        assert body["message"] is None, f"if waiting draws a panel message then broken: {body['message']}"

        # Wrong token: B's door still answers (unicast works), but its Link state is unknown.
        assert a.put("/api/v1/b2b/peer", json={"url": door_url, "token": "x" * 30}).status_code == 200
        body = a.get("/api/v1/b2b/multicast").json()
        assert body["peer_channel"]["report"] == "refused" and body["peer_channel"]["http_status"] == 401, body[
            "peer_channel"
        ]
        assert body["link"]["state"] == "unknown", f"if a refused partner is judged then broken: {body['link']}"
    finally:
        for link, client in links:
            client.stop()
            link.stop()
