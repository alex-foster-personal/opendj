"""NOWPLAY-16836: the LAN listener serves /now-playing/api/state and /now-playing/api/artwork.

[if] the display is off [then] both routes answer 423 display_off without reading the mirror, [else stop].
[if] deck 1 is MASTER and playing [then] the state is display_state(...) of the mirror with the artwork URL, [else stop].
[if] nothing plays [then] the state has playing null and the artwork answers 404, [else stop].
[if] the listener talks to the shipped engine [then] display off is 423 and display on
with no page open is idle 200 / artwork 404, not 503, [else stop].
"""

from __future__ import annotations

import asyncio
import socket
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from apps.shared.state.schema import apply_migrations
from apps.webui.server import remote_control_display
from apps.webui.server.app import create_app
from apps.webui.server.now_playing_display import DisplaySettings, display_state
from apps.webui.server.remote_control import RemoteSession, build_listener_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.waits import start_uvicorn_in_thread, stop_uvicorn_in_thread

pytestmark = pytest.mark.requirement("NOWPLAY-16836")

ENGINE = "http://engine.test"
ART_BYTES = b"\xff\xd8\xff-jpeg-bytes"
ON = {"enabled": True, "title_reveal": "always", "show_next": True, "variant": "poster"}
OFF = {**ON, "enabled": False}

Handler = Callable[[httpx.Request], httpx.Response]


def _deck(n: int, *, playing: bool) -> dict[str, Any]:
    return {
        "stable_id": f"trk-{n}",
        "playing": playing,
        "title": f"Title {n}",
        "artist": f"Artist {n}",
        "key": "8A",
        "bpm": 124.0,
        "position": {"ms": 90000.0},
        "duration_ms": 360000.0,
    }


def _mirror(*, playing: bool) -> dict[str, Any]:
    return {
        "decks": {"1": _deck(1, playing=playing), "2": _deck(2, playing=False)},
        "master_deck": 1,
        "mixer": {"channels": {"1": {"on_air_gain": 1.0}, "2": {"on_air_gain": 1.0}}},
    }


def _engine(seen: list[str], *, settings: Any = ON, mirror: Any = None, settings_status: int = 200) -> Handler:
    """Engine stub: records every path asked; ``mirror=409`` answers no page open."""

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append(request.url.raw_path.decode())
        if path == remote_control_display.SETTINGS_PATH:
            return httpx.Response(settings_status, json=settings)
        if path == remote_control_display.MIRROR_PATH:
            if mirror == 409:
                return httpx.Response(409, json={"client_open": False})
            return httpx.Response(200, json=mirror)
        if path.endswith("/artwork"):
            return httpx.Response(200, content=ART_BYTES, headers={"content-type": "image/jpeg"})
        return httpx.Response(404, json={"detail": "Not Found"})

    return handle


def _get(monkeypatch: pytest.MonkeyPatch, handler: Handler, *paths: str) -> list[httpx.Response]:
    monkeypatch.setattr(
        remote_control_display, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    app = FastAPI()
    remote_control_display.mount_display_routes(app, ENGINE)

    async def run() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://listener.test") as lan:
            return [await lan.get(path) for path in paths]

    return asyncio.run(run())


STATE = remote_control_display.STATE_PATH
ARTWORK = remote_control_display.ARTWORK_PATH


def test_display_off_answers_423_and_never_reads_the_mirror(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    responses = _get(monkeypatch, _engine(seen, settings=OFF, mirror=_mirror(playing=True)), STATE, ARTWORK)
    for response in responses:
        assert response.status_code == 423, "if display is off then broken unless 423"
        assert response.json() == {"code": "display_off"}
        assert response.headers["cache-control"] == "no-store"
    assert seen == [remote_control_display.SETTINGS_PATH] * 2, (
        "if display is off then broken if the mirror or artwork is fetched"
    )


def test_state_serves_the_master_deck(monkeypatch: pytest.MonkeyPatch) -> None:
    mirror = _mirror(playing=True)
    (response,) = _get(monkeypatch, _engine([], mirror=mirror), STATE)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["playing"]["deck"] == 1, "if deck 1 is MASTER and playing then broken unless deck 1"
    expected = display_state(mirror, DisplaySettings(**ON), body["clock_iso"])
    expected["playing"]["artwork"] = f"{ARTWORK}?t=trk-1"
    assert body == expected


def test_nothing_playing_gives_idle_state_and_artwork_404(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    state, artwork = _get(monkeypatch, _engine(seen, mirror=_mirror(playing=False)), STATE, ARTWORK)
    assert state.status_code == 200 and state.json()["playing"] is None
    assert artwork.status_code == 404 and artwork.json() == {"code": "nothing_playing"}
    assert artwork.headers["cache-control"] == "no-store"
    assert not any("/artwork" in path for path in seen)


def test_no_page_open_reads_as_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    (response,) = _get(monkeypatch, _engine([], mirror=409), STATE)
    assert response.status_code == 200 and response.json()["playing"] is None


def test_artwork_proxies_the_playing_track(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    (response,) = _get(monkeypatch, _engine(seen, mirror=_mirror(playing=True)), ARTWORK)
    assert response.status_code == 200
    assert response.content == ART_BYTES
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    assert seen[-1] == "/api/v1/tracks/trk-1/artwork?size=orig"


def test_settings_missing_on_engine_fails_explicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    (missing,) = _get(monkeypatch, _engine([], settings_status=404), STATE)
    assert missing.status_code == 503 and missing.json() == {"code": "display_settings_unavailable"}
    (invalid,) = _get(monkeypatch, _engine([], settings={**ON, "title_reveal": "sometimes"}), STATE)
    assert invalid.status_code == 502 and invalid.json() == {"code": "display_settings_invalid"}


def test_listener_mounts_the_display_routes(tmp_path: Path) -> None:
    async def run() -> list[str]:
        session = RemoteSession(state_dir=tmp_path / "state", requested_port=0)
        await session.open()
        try:
            app = build_listener_app(session, ENGINE)
            return [getattr(route, "path", "") for route in app.routes]
        finally:
            await session.close()

    paths = asyncio.run(run())
    assert STATE in paths and ARTWORK in paths


def test_display_feed_uses_the_shipped_engine_settings_contract(tmp_path: Path) -> None:
    """[if] the listener talks to the shipped engine [then] display off is 423 and display
    on with no page open is idle 200 / artwork 404, not 503, [else stop].

    The other tests in this module stub the engine with MockTransport. This one
    starts ``create_app`` on a real socket so a missing #15742 settings route
    would 503 both display-feed paths (review follow-up #16839 on PR #16836).
    """
    state = tmp_path / "state.db"
    conn = sqlite3.connect(str(state))
    try:
        apply_migrations(conn)
        conn.commit()
    finally:
        conn.close()
    engine = create_app(
        backend=SqliteBackend(state),
        state_db_path=str(state),
        mount_frontend=False,
        enable_cors=False,
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    port = int(sock.getsockname()[1])
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(engine, log_level="warning"), what="the engine", sockets=[sock]
    )
    base = f"http://127.0.0.1:{port}"
    try:
        app = FastAPI()
        remote_control_display.mount_display_routes(app, base)

        async def run() -> list[httpx.Response]:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://listener.test") as lan:
                off = await lan.get(STATE)
                async with httpx.AsyncClient() as engine_http:
                    put = await engine_http.put(
                        f"{base}{remote_control_display.SETTINGS_PATH}",
                        json={"enabled": True},
                    )
                    assert put.status_code == 200, put.text
                on_state = await lan.get(STATE)
                on_art = await lan.get(ARTWORK)
                return [off, on_state, on_art]

        off, on_state, on_art = asyncio.run(run())
        assert off.status_code == 423 and off.json() == {"code": "display_off"}, off.text
        assert on_state.status_code == 200 and on_state.json()["playing"] is None, on_state.text
        assert on_art.status_code == 404 and on_art.json() == {"code": "nothing_playing"}, on_art.text
    finally:
        stop_uvicorn_in_thread(server, thread, what="the engine")
