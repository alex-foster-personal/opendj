"""NOWP-10339: the now-playing SSE feed.

[if] SSE misses a change, ping, or disconnect [then] fail, [else stop].
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.telemetry import MIRROR_RECEIVED_MONOTONIC_KEY
from apps.webui.server.routes import now_playing, state
from tests.waits import start_uvicorn_in_thread, stop_uvicorn_in_thread
from tests.webui.app_fixtures import client_fixture  # noqa: F401
from tests.webui.test_now_playing_route import _heard_mirror

pytestmark = pytest.mark.requirement("NOWP-10339")


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(state.router, prefix="/api/v1")
    app.include_router(now_playing.router, prefix="/api/v1")
    return app


def _scope(path: str) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8585),
        "extensions": {},
        "state": {},
    }


class _RawStream:
    def __init__(
        self,
        app: Callable[..., Awaitable[None]],
        *,
        path: str = "/api/v1/now-playing/events",
        headers: list[tuple[bytes, bytes]] | None = None,
        body_queue_capacity: int = 0,
    ) -> None:
        self._app = app
        self._path = path
        self._headers = headers or [(b"host", b"testserver")]
        self._receive_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._body_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=body_queue_capacity)
        self._started = asyncio.Event()
        self._buffer = b""
        self._disconnected = False
        self.status: int | None = None
        self.headers: dict[str, str] = {}
        self.task: asyncio.Task[None] | None = None

    async def receive(self) -> dict[str, Any]:
        return await self._receive_queue.get()

    async def send(self, message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            self.status = int(message["status"])
            self.headers = {key.decode("latin-1"): value.decode("latin-1") for key, value in message["headers"]}
            self._started.set()
        elif message["type"] == "http.response.body" and message["body"]:
            await self._body_queue.put(message["body"])

    async def start(self) -> None:
        self._receive_queue.put_nowait({"type": "http.request", "body": b"", "more_body": False})
        self.task = asyncio.create_task(
            self._app(
                {**_scope(self._path), "headers": self._headers},
                self.receive,
                self.send,
            )
        )
        await asyncio.wait_for(self._started.wait(), timeout=1.0)

    async def next_frame(self) -> tuple[str, dict[str, Any]]:
        while b"\n\n" not in self._buffer:
            self._buffer += await asyncio.wait_for(self._body_queue.get(), timeout=1.0)
        raw, self._buffer = self._buffer.split(b"\n\n", 1)
        lines = raw.decode("utf-8").splitlines()
        assert lines[0].startswith("event: ")
        assert lines[1].startswith("data: ")
        return lines[0][len("event: ") :], json.loads(lines[1][len("data: ") :])

    async def disconnect(self) -> None:
        if self.task is None:
            return
        if not self._disconnected and not self.task.done():
            self._disconnected = True
            self._receive_queue.put_nowait({"type": "http.disconnect"})
        await asyncio.wait_for(self.task, timeout=1.0)


@contextlib.asynccontextmanager
async def _stream_context(
    app: FastAPI,
    *,
    path: str = "/api/v1/now-playing/events",
    headers: list[tuple[bytes, bytes]] | None = None,
    body_queue_capacity: int = 0,
) -> AsyncIterator[_RawStream]:
    stream = _RawStream(
        app,
        path=path,
        headers=headers,
        body_queue_capacity=body_queue_capacity,
    )
    try:
        await stream.start()
        yield stream
    finally:
        await stream.disconnect()


def _settled_observation(app: FastAPI, stable_id: str, first_mono: float) -> None:
    for offset in range(4):
        mirror = _heard_mirror(stable_id)
        mirror[MIRROR_RECEIVED_MONOTONIC_KEY] = first_mono + offset
        now_playing.observe_now_playing(app, mirror)


async def _wait_for_subscriber_count(app: FastAPI, expected: int, timeout: float) -> float:
    started = time.monotonic()
    while len(now_playing.now_playing_feed(app).subscribers) != expected:
        if time.monotonic() - started >= timeout:
            raise AssertionError(f"subscriber count did not become {expected} within {timeout}s")
        await asyncio.sleep(0.001)
    return time.monotonic() - started


def test_initial_snapshot_matches_get_and_route_is_streaming() -> None:
    app = _app()
    with TestClient(app) as client:
        expected = client.get("/api/v1/now-playing").json()

        async def run() -> None:
            async with _stream_context(app) as stream:
                assert stream.status == 200
                assert stream.headers["content-type"] == "text/event-stream; charset=utf-8"
                assert stream.headers["cache-control"] == "no-cache"
                event, payload = await stream.next_frame()
                assert event == "change"
                assert payload == expected

        asyncio.run(run())


def test_generations_arrive_in_order_without_duplicate_mirror_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timestamps = iter(range(8))
    monkeypatch.setattr(state, "_received_monotonic_s", lambda: float(next(timestamps)))
    monkeypatch.setattr(now_playing, "_now_monotonic", lambda: 7.0)
    app = _app()
    with TestClient(app) as client:

        async def run() -> None:
            async with _stream_context(app) as stream:
                await stream.next_frame()
                for _ in range(4):
                    response = await asyncio.to_thread(client.put, "/api/v1/state/ui-mirror", json=_heard_mirror())
                    assert response.status_code == 202
                event, first = await stream.next_frame()
                assert event == "change"
                assert first == client.get("/api/v1/now-playing").json()
                assert first["generation"] == 1

                for _ in range(4):
                    response = await asyncio.to_thread(
                        client.put, "/api/v1/state/ui-mirror", json=_heard_mirror("sid-2")
                    )
                    assert response.status_code == 202
                event, second = await stream.next_frame()
                assert event == "change"
                assert second["generation"] == 2
                assert second["previous"][0]["stable_id"] == "sid-1"
                assert second == client.get("/api/v1/now-playing").json()

                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(stream.next_frame(), timeout=0.05)

        asyncio.run(run())


def test_heartbeat_continues_without_changes_and_after_a_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(now_playing, "NOW_PLAYING_EVENTS_PING_INTERVAL_S", 0.03)
    timestamps = iter(range(4))
    monkeypatch.setattr(state, "_received_monotonic_s", lambda: float(next(timestamps)))
    monkeypatch.setattr(now_playing, "_now_monotonic", lambda: 3.0)
    app = _app()
    with TestClient(app) as client:

        async def run() -> None:
            async with _stream_context(app) as stream:
                assert await stream.next_frame() == (
                    "change",
                    {"track": None, "previous": [], "stale": True, "generation": 0},
                )
                assert await stream.next_frame() == ("ping", {})
                assert await stream.next_frame() == ("ping", {})
                for _ in range(4):
                    response = await asyncio.to_thread(client.put, "/api/v1/state/ui-mirror", json=_heard_mirror())
                    assert response.status_code == 202
                assert (await stream.next_frame())[0] == "change"
                assert await stream.next_frame() == ("ping", {})

        asyncio.run(run())


def test_disconnect_is_bounded_and_surviving_subscriber_gets_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    interval = 0.03
    monkeypatch.setattr(now_playing, "NOW_PLAYING_EVENTS_PING_INTERVAL_S", interval)
    monkeypatch.setattr(now_playing, "_now_monotonic", lambda: 7.0)
    app = _app()

    async def run() -> None:
        async with _stream_context(app) as idle:
            await idle.next_frame()
            assert len(now_playing.now_playing_feed(app).subscribers) == 1
            started = time.monotonic()
            await idle.disconnect()
            assert time.monotonic() - started <= interval
        idle_cleanup = await _wait_for_subscriber_count(app, 0, interval)
        assert idle_cleanup <= interval

        async with _stream_context(app) as first, _stream_context(app) as survivor:
            await first.next_frame()
            await survivor.next_frame()
            assert len(now_playing.now_playing_feed(app).subscribers) == 2
            started = time.monotonic()
            await first.disconnect()
            assert time.monotonic() - started <= interval
            first_cleanup = await _wait_for_subscriber_count(app, 1, interval)
            assert first_cleanup <= interval

            await asyncio.to_thread(_settled_observation, app, "sid-survivor", 0.0)
            assert (await survivor.next_frame())[1]["generation"] == 1

            started = time.monotonic()
            await survivor.disconnect()
            assert time.monotonic() - started <= interval
            survivor_cleanup = await _wait_for_subscriber_count(app, 0, interval)
            assert survivor_cleanup <= interval

    asyncio.run(run())


def test_worker_observer_queues_generations_and_suppresses_unchanged_mirror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(now_playing, "_now_monotonic", lambda: 11.0)
    app = _app()

    async def run() -> None:
        async with _stream_context(app) as stream:
            await stream.next_frame()
            await asyncio.to_thread(_settled_observation, app, "sid-1", 0.0)
            await asyncio.to_thread(_settled_observation, app, "sid-2", 4.0)
            first = await stream.next_frame()
            second = await stream.next_frame()
            assert first[0] == second[0] == "change"
            assert first[1]["generation"] == 1
            assert second[1]["generation"] == 2
            assert second[1]["previous"][0]["stable_id"] == "sid-1"

            await asyncio.to_thread(_settled_observation, app, "sid-2", 8.0)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(stream.next_frame(), timeout=0.05)

    asyncio.run(run())


def test_overflow_closes_paused_reader_subscription() -> None:
    app = _app()

    async def run() -> None:
        async with _stream_context(app, body_queue_capacity=1) as stream:
            await stream.next_frame()
            await asyncio.to_thread(_settled_observation, app, "sid-first", 0.0)
            for generation in range(1, 67):
                await asyncio.to_thread(_settled_observation, app, f"sid-{generation + 1}", generation * 4.0)
            assert (await stream.next_frame())[0] == "change"
            assert stream.task is not None
            await _wait_for_subscriber_count(app, 0, 1.0)
            await stream.disconnect()
            assert stream.task.done()
            assert len(now_playing.now_playing_feed(app).subscribers) == 0

    asyncio.run(run())


def test_full_app_mount_cors_and_host_guard_match_json_route(client: TestClient) -> None:
    origin = "http://127.0.0.1:19411"
    events = client.options(
        "/api/v1/now-playing/events",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    json_route = client.options(
        "/api/v1/now-playing",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert events.status_code == json_route.status_code == 200
    assert events.headers["access-control-allow-origin"] == json_route.headers["access-control-allow-origin"] == origin

    async def run() -> None:
        async with _stream_context(
            client.app,
            headers=[(b"host", b"test-host"), (b"origin", origin.encode("ascii"))],
        ) as stream:
            assert stream.status == 200
            assert stream.headers["access-control-allow-origin"] == json_route.headers["access-control-allow-origin"]
            await stream.next_frame()

    asyncio.run(run())

    rejected_events = client.get("/api/v1/now-playing/events", headers={"Host": "evil.example"})
    rejected_json = client.get("/api/v1/now-playing", headers={"Host": "evil.example"})
    assert rejected_events.status_code == rejected_json.status_code == 403


def test_real_network_stream_carries_snapshot_change_ping_and_disconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    interval = 0.1
    monkeypatch.setattr(now_playing, "NOW_PLAYING_EVENTS_PING_INTERVAL_S", interval)
    timestamps = iter(range(4))
    monkeypatch.setattr(state, "_received_monotonic_s", lambda: float(next(timestamps)))
    monkeypatch.setattr(now_playing, "_now_monotonic", lambda: 3.0)
    app = _app()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"),
        what="now-playing SSE network smoke",
        sockets=[listener],
    )

    async def run() -> None:
        url = f"http://127.0.0.1:{port}/api/v1/now-playing/events"
        json_url = f"http://127.0.0.1:{port}/api/v1/now-playing"
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            expected = (await client.get(json_url)).json()
            frames: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()

            async def read_stream() -> None:
                async with client.stream("GET", url) as response:
                    assert response.status_code == 200
                    assert response.headers["content-type"].startswith("text/event-stream")
                    event = ""
                    data = ""
                    async for line in response.aiter_lines():
                        if line == "":
                            if event:
                                await frames.put((event, json.loads(data)))
                            event = ""
                            data = ""
                        elif line.startswith("event: "):
                            event = line[7:]
                        elif line.startswith("data: "):
                            data = line[6:]

            reader = asyncio.create_task(read_stream())
            try:
                assert await asyncio.wait_for(frames.get(), timeout=1.0) == ("change", expected)
                for _ in range(4):
                    response = await client.put(
                        f"http://127.0.0.1:{port}/api/v1/state/ui-mirror",
                        json=_heard_mirror("sid-network"),
                    )
                    assert response.status_code == 202
                saw_ping_before_change = False
                event, payload = await asyncio.wait_for(frames.get(), timeout=1.0)
                while event == "ping":
                    saw_ping_before_change = True
                    event, payload = await asyncio.wait_for(frames.get(), timeout=1.0)
                assert event == "change"
                assert payload["generation"] == 1
                assert (await client.get(json_url)).json() == payload
                saw_ping_after_change = saw_ping_before_change
                while not saw_ping_after_change:
                    saw_ping_after_change = (await asyncio.wait_for(frames.get(), timeout=1.0)) == ("ping", {})
                assert saw_ping_before_change or saw_ping_after_change
            finally:
                reader.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reader

        await _wait_for_subscriber_count(app, 0, interval)

    try:
        asyncio.run(run())
    finally:
        stop_uvicorn_in_thread(server, thread, what="now-playing SSE network smoke")
        listener.close()
