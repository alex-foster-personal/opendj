"""LINK-12..LINK-14: Link host time, the session clock route, beat requests and roles.

PROTOCOL FIXTURE, not a Link peer: ``CarabinerProtocolFixture`` is a loopback TCP
server speaking Carabiner's documented line format (``status { ... }`` with
``:start``/``:beat``, ``force-beat-at-time`` / ``request-beat-at-time`` answered by
a status line, ``bad-beat`` on a refused argument), keeping a real timeline on
Link host time. The client's socket, reader thread and parser all run for real.
Two REAL Link peers through two real Carabiners are
``tests/b2b_e2e/test_two_backend_link_clock.py`` (Linux namespace). The route tests
here run on Linux too: ``link_now_us`` reads CLOCK_MONOTONIC_RAW there (B2BPAIR-09).

[if] link_now_us is not mach_absolute_time in us [then] it disagrees with CLOCK_UPTIME_RAW, [else stop].
[if] Carabiner reports start and bpm [then] /link/clock answers beat and phase on Link host time, [else stop].
[if] the page forces a beat at a time [then] Carabiner receives force-beat-at-time and the timeline moves, [else stop].
[if] Carabiner answers bad-beat [then] /link/beat is 503 naming the refusal, [else stop].
[if] a role is posted [then] /link/clock reports it, [else stop].
[if] link.tempo_sync is off [then] every new route answers 403, [else stop].
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.ableton_link.link_clock import beat_at_time, link_host_clock_available, link_now_us, phase_of
from apps.webui.server.routes import link_tempo as link_routes

pytestmark = [
    pytest.mark.requirement("LINK-12"),
    pytest.mark.requirement("LINK-13"),
    pytest.mark.requirement("LINK-14"),
]


class CarabinerProtocolFixture:
    """Loopback server speaking Carabiner's line protocol over a real timeline."""

    def __init__(self, peers: int = 1, bpm: float = 120.0) -> None:
        self.peers = peers
        self.bpm = bpm
        self.start_us = float(link_now_us() - 10_000_000)  # beat 0 was 10 s ago
        self.received: list[str] = []
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(1)
        self.port = self._server.getsockname()[1]
        self._conn: socket.socket | None = None
        threading.Thread(target=self._serve, daemon=True).start()

    def status_line(self) -> bytes:
        beat = beat_at_time(self.start_us, self.bpm, link_now_us())
        return (
            f"status {{ :peers {self.peers} :bpm {self.bpm:.6f} :start {int(self.start_us)} :beat {beat:.6f} }}\n"
        ).encode()

    def _answer(self, line: str) -> bytes:
        verb, *args = line.split()
        if verb == "status":
            return self.status_line()
        if verb == "bpm":
            self.bpm = float(args[0])
            return self.status_line()
        if verb in ("force-beat-at-time", "request-beat-at-time"):
            try:
                beat, when, quantum = float(args[0]), int(args[1]), float(args[2])
            except (ValueError, IndexError):
                return f"bad-beat {' '.join(args)}\n".encode()
            if beat > 1e9:
                return f"bad-beat {args[0]}\n".encode()
            if verb == "force-beat-at-time" or self.peers == 0:
                self.start_us = when - beat * 60_000_000.0 / self.bpm
            else:
                # With peers, Link only moves the beat count by whole quanta (phase kept).
                current = beat_at_time(self.start_us, self.bpm, when)
                shift = round((beat - current) / quantum) * quantum
                self.start_us -= shift * 60_000_000.0 / self.bpm
            return self.status_line()
        return f"unsupported {verb}\n".encode()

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
                try:
                    conn.sendall(self._answer(line))
                except OSError:
                    return

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
        self._server.close()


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


def _wait_for(predicate: Any, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition never held")


def _skip_without_link_host_clock() -> None:
    """The protocol fixture keeps its timeline on Link host time, which only macOS and Linux expose."""
    if not link_host_clock_available():
        pytest.skip(f"Link host time is unreadable on {sys.platform} (link_now_us supports macOS and Linux only)")


@pytest.fixture
def carabiner(monkeypatch: pytest.MonkeyPatch) -> Iterator[CarabinerProtocolFixture]:
    _skip_without_link_host_clock()
    fake = CarabinerProtocolFixture()
    monkeypatch.setenv("MDT_CARABINER_PORT", str(fake.port))
    yield fake
    fake.close()


@pytest.fixture
def joined(carabiner: CarabinerProtocolFixture) -> Iterator[TestClient]:
    http = _app(True)
    response = http.post("/api/v1/link", json={"enabled": True})
    assert response.status_code == 200, response.text
    _wait_for(lambda: http.get("/api/v1/link/clock").status_code == 200)
    yield http
    http.post("/api/v1/link", json={"enabled": False})


@pytest.mark.skipif(sys.platform != "darwin", reason="Link host time is mach_absolute_time (macOS only)")
def test_link_now_is_mach_absolute_time_in_microseconds() -> None:
    # CLOCK_UPTIME_RAW is mach_absolute_time on macOS: an independent read of the same clock.
    before = time.clock_gettime_ns(time.CLOCK_UPTIME_RAW) // 1000
    now = link_now_us()
    after = time.clock_gettime_ns(time.CLOCK_UPTIME_RAW) // 1000
    assert before - 1000 <= now <= after + 1000, (before, now, after)
    # Negative control: wall-clock microseconds are a different clock entirely.
    assert abs(int(time.time() * 1_000_000) - now) > 1_000_000_000
    # And it advances in microseconds, not ticks or nanoseconds.
    t0 = link_now_us()
    time.sleep(0.05)
    assert 40_000 <= link_now_us() - t0 <= 200_000


def test_route_fixture_skips_exactly_where_link_host_time_is_unreadable() -> None:
    """On the REAL host: where Link host time reads, the fixture's guard must not skip (the route
    tests run); where it does not (Windows), link_now_us raises and the guard skips instead."""
    if link_host_clock_available():
        assert link_now_us() > 0
        try:
            _skip_without_link_host_clock()
        except pytest.skip.Exception as skipped:  # a skip here would read as green
            pytest.fail(f"the guard skipped on a host whose Link clock reads: {skipped}")
        return
    with pytest.raises(RuntimeError, match="Link host time"):
        link_now_us()  # the fixture would error here, so it must skip first
    with pytest.raises(pytest.skip.Exception, match=sys.platform):
        _skip_without_link_host_clock()


def test_timeline_math_matches_carabiners_documented_example() -> None:
    # README: beat-at-time 73746356220 on :start 73743731220 at 120 BPM is beat 5.25.
    assert beat_at_time(73743731220, 120.0, 73746356220) == pytest.approx(5.25)
    assert phase_of(5.25) == pytest.approx(1.25)
    assert phase_of(-0.5) == pytest.approx(3.5)
    with pytest.raises(ValueError):
        beat_at_time(0, 0.0, 1)


def test_clock_reports_beat_and_phase_on_link_host_time(
    joined: TestClient, carabiner: CarabinerProtocolFixture
) -> None:
    clock = joined.get("/api/v1/link/clock").json()
    assert clock["connected"] is True and clock["enabled"] is True
    assert clock["bpm"] == 120.0 and clock["quantum"] == 4.0 and clock["peers"] == 1
    assert clock["start_us"] == int(carabiner.start_us)
    # Beat 0 was ~10 s ago at 120 BPM: ~20 beats (the status may be a poll old, the math is not).
    assert clock["beat"] == pytest.approx(beat_at_time(clock["start_us"], 120.0, clock["link_now_us"]))
    assert 19.5 < clock["beat"] < 25.0
    assert clock["phase"] == pytest.approx(clock["beat"] % 4)
    assert clock["role"] == "following"
    ping = joined.post("/api/v1/link/clock/ping").json()
    assert ping["link_now_us"] >= clock["link_now_us"]


def test_force_beat_moves_the_timeline(joined: TestClient, carabiner: CarabinerProtocolFixture) -> None:
    at = link_now_us() + 500_000
    response = joined.post("/api/v1/link/beat", json={"beat": 0.0, "at_link_us": at, "force": True})
    assert response.status_code == 200, response.text
    assert any(line.startswith("force-beat-at-time 0.000000 ") for line in carabiner.received)
    clock = response.json()
    assert clock["start_us"] == pytest.approx(at, abs=1)
    # Control: a polite request with a peer keeps the phase (moves whole bars only).
    phase_before = joined.get("/api/v1/link/clock").json()["phase"]
    polite = joined.post("/api/v1/link/beat", json={"beat": 1.0, "at_link_us": link_now_us(), "force": False})
    assert polite.status_code == 200
    assert any(line.startswith("request-beat-at-time 1.000000 ") for line in carabiner.received)
    assert polite.json()["phase"] == pytest.approx(phase_before, abs=0.05)


def test_carabiner_refusal_is_a_503_naming_it(joined: TestClient) -> None:
    response = joined.post("/api/v1/link/beat", json={"beat": 5e9, "at_link_us": link_now_us(), "force": True})
    assert response.status_code == 503
    assert "bad-beat" in response.json()["detail"]


def test_role_round_trips_and_beat_needs_a_join(carabiner: CarabinerProtocolFixture) -> None:
    http = _app(True)
    assert http.get("/api/v1/link/clock").json()["enabled"] is False
    assert http.post("/api/v1/link/beat", json={"beat": 0, "at_link_us": 1, "force": True}).status_code == 409
    assert http.post("/api/v1/link/role", json={"role": "on_air"}).json()["role"] == "on_air"
    assert http.get("/api/v1/link/clock").json()["role"] == "on_air"
    assert http.post("/api/v1/link/role", json={"role": "dj"}).status_code == 422
    assert http.post("/api/v1/link/role", json={"role": "following"}).json()["role"] == "following"


@pytest.mark.parametrize("flag_on", [False, None])
def test_new_routes_are_refused_while_the_flag_is_off(flag_on: bool | None) -> None:
    http = _app(flag_on)
    for method, path, body in (
        ("get", "/api/v1/link/clock", None),
        ("post", "/api/v1/link/clock/ping", None),
        ("post", "/api/v1/link/beat", {"beat": 0, "at_link_us": 1, "force": True}),
        ("post", "/api/v1/link/role", {"role": "on_air"}),
    ):
        response = http.get(path) if method == "get" else http.post(path, json=body)
        assert response.status_code == 403, path
        assert "link.tempo_sync" in response.json()["detail"]
