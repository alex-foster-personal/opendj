"""LINK-10 / LINK-11: the Carabiner client and the /api/v1/link routes.

The peer here is a real TCP server on loopback speaking Carabiner's line
protocol (``status { ... }`` lines, ``bpm <tempo>`` commands), so the client's
socket, reader thread and parser all run for real. What it cannot stand in for
is a Link peer on the LAN; that half is the live check in the PR evidence.

[if] Carabiner answers status [then] the snapshot carries its peers and bpm, [else stop].
[if] nothing listens on the port [then] joining fails with a reason naming the port, [else stop].
[if] the client proposes a tempo [then] Carabiner receives ``bpm <tempo>``, [else stop].
[if] Carabiner goes away [then] the snapshot says disconnected with the reason, [else stop].
[if] link.tempo_sync is off [then] every route answers 403 with the reason, [else stop].
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.ableton_link import CarabinerClient, CarabinerUnavailable, parse_status_line
from apps.webui.server.routes import link_tempo as link_routes

pytestmark = [pytest.mark.requirement("LINK-10"), pytest.mark.requirement("LINK-11")]


class FakeCarabiner:
    """A loopback server that speaks Carabiner's protocol for one client."""

    def __init__(self, peers: int = 1, bpm: float = 128.0) -> None:
        self.peers = peers
        self.bpm = bpm
        self.received: list[str] = []
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(1)
        self.port = self._server.getsockname()[1]
        self._conn: socket.socket | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def status_line(self) -> bytes:
        return (f"status {{ :peers {self.peers} :bpm {self.bpm:.6f} :start 73746356220 :beat 597.737570 }}\n").encode()

    def push_status(self) -> None:
        if self._conn is not None:
            self._conn.sendall(self.status_line())

    def _serve(self) -> None:
        try:
            conn, _ = self._server.accept()
        except OSError:
            return
        self._conn = conn
        buffer = b""
        while True:
            try:
                chunk = conn.recv(1024)
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                line = raw.decode()
                self.received.append(line)
                if line.startswith("bpm "):
                    self.bpm = float(line.split()[1])
                if line == "status" or line.startswith("bpm "):
                    try:
                        conn.sendall(self.status_line())
                    except OSError:
                        return

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
        self._server.close()


def _wait_for(predicate: Any, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition never held")


@pytest.fixture
def carabiner(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeCarabiner]:
    fake = FakeCarabiner()
    monkeypatch.setenv("MDT_CARABINER_PORT", str(fake.port))
    yield fake
    fake.close()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_status_lines_parse_and_others_are_ignored() -> None:
    assert parse_status_line("status { :peers 2 :bpm 124.500000 :start 1 :beat 3.250000 }") == {
        "peers": 2,
        "bpm": 124.5,
        "start": 1.0,
        "beat": 3.25,
    }
    assert parse_status_line("status { :peers 0 :bpm 120.0 :start 1 :beat 0.5 :playing true }")["playing"] is True
    assert parse_status_line('version "1.2.0"') is None
    assert parse_status_line("bad-bpm 1000") is None
    with pytest.raises(ValueError):
        parse_status_line("status { :peers 1 }")
    with pytest.raises(ValueError):
        parse_status_line("status { :peers 1 :bpm nan }")


def test_client_reads_peers_and_tempo_and_proposes_a_tempo(carabiner: FakeCarabiner) -> None:
    client = CarabinerClient()
    client.start()
    try:
        _wait_for(lambda: client.snapshot().connected)
        snap = client.snapshot()
        assert (snap.peers, snap.bpm, snap.beat) == (1, 128.0, 597.73757)
        client.set_bpm(126.25)
        _wait_for(lambda: client.snapshot().bpm == 126.25)
        assert "bpm 126.250000" in carabiner.received
        carabiner.peers, carabiner.bpm = 2, 130.0
        carabiner.push_status()
        _wait_for(lambda: client.snapshot().peers == 2)
        assert client.snapshot().bpm == 130.0
        with pytest.raises(ValueError):
            client.set_bpm(5.0)
    finally:
        client.stop()


def test_nothing_listening_fails_loud_naming_the_port() -> None:
    port = _free_port()
    client = CarabinerClient(port=port)
    with pytest.raises(CarabinerUnavailable, match=f"127.0.0.1:{port}"):
        client.start()


def test_a_vanished_sidecar_reads_disconnected_with_the_reason(carabiner: FakeCarabiner) -> None:
    client = CarabinerClient()
    client.start()
    try:
        _wait_for(lambda: client.snapshot().connected)
        carabiner.close()
        _wait_for(lambda: not client.snapshot().connected)
        assert "closed the connection" in (client.snapshot().error or "") or "dropped" in (
            client.snapshot().error or ""
        )
    finally:
        client.stop()


class _Flags:
    def __init__(self, on: bool) -> None:
        self.on = on

    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return self.on


def _app(flag_on: bool | None) -> TestClient:
    app = FastAPI()
    app.include_router(link_routes.router, prefix="/api/v1")
    if flag_on is not None:
        app.state.feature_flags = _Flags(flag_on)
    return TestClient(app)


@pytest.mark.parametrize("flag_on", [False, None])
def test_every_route_is_refused_while_the_flag_is_off(flag_on: bool | None) -> None:
    http = _app(flag_on)
    for method, path, body in (
        ("get", "/api/v1/link", None),
        ("post", "/api/v1/link", {"enabled": True}),
        ("post", "/api/v1/link/tempo", {"bpm": 120.0}),
    ):
        response = getattr(http, method)(path, json=body) if body is not None else http.get(path)
        assert response.status_code == 403, path
        assert "link.tempo_sync" in response.json()["detail"]


def test_routes_join_report_lead_and_leave(carabiner: FakeCarabiner) -> None:
    http = _app(True)
    assert http.get("/api/v1/link").json()["enabled"] is False
    assert http.post("/api/v1/link/tempo", json={"bpm": 120.0}).status_code == 409
    joined = http.post("/api/v1/link", json={"enabled": True})
    assert joined.status_code == 200, joined.text
    _wait_for(lambda: http.get("/api/v1/link").json()["connected"])
    status = http.get("/api/v1/link").json()
    assert (status["peers"], status["bpm"]) == (1, 128.0)
    assert status["carabiner"] == f"127.0.0.1:{carabiner.port}"
    led = http.post("/api/v1/link/tempo", json={"bpm": 122.0})
    assert led.status_code == 200
    _wait_for(lambda: http.get("/api/v1/link").json()["bpm"] == 122.0)
    assert http.post("/api/v1/link/tempo", json={"bpm": 2000}).status_code == 422
    left = http.post("/api/v1/link", json={"enabled": False}).json()
    assert left["enabled"] is False and left["connected"] is False


def test_join_with_no_sidecar_is_503_with_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    port = _free_port()
    monkeypatch.setenv("MDT_CARABINER_PORT", str(port))
    response = _app(True).post("/api/v1/link", json={"enabled": True})
    assert response.status_code == 503
    assert f"127.0.0.1:{port}" in response.json()["detail"]
    assert "Carabiner" in response.json()["detail"]


def test_a_malformed_port_setting_is_503_naming_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_CARABINER_PORT", "seventeen")
    http = _app(True)
    for response in (http.get("/api/v1/link"), http.post("/api/v1/link", json={"enabled": True})):
        assert response.status_code == 503
        assert "MDT_CARABINER_PORT" in response.json()["detail"]
