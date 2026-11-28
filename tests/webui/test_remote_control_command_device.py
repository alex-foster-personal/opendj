"""Issue #10436: a paired phone's forwarded command names its device in the engine status and the log.

[if] a paired phone forwards a command [then] status shows it under last_command with the device name and the log names device and type, [else stop].
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from apps.webui.server.remote_control import PAIR_PATH
from apps.webui.server.remote_control_phone_commands import COMMAND_PATH
from apps.webui.server.routes import performance_remote_control as remote_routes
from apps.webui.server.routes.performance_remote_control import router as remote_router

BASE = "/api/v1/performance/remote-control"
pytestmark = pytest.mark.requirement("REMOTE-CTL-15995")

PLAY = {"single": {"type": "play", "deck": 1, "playing": True}}


@asynccontextmanager
async def _engine(state_dir: Path) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    state_dir.mkdir(parents=True, exist_ok=True)
    db = state_dir / "state.db"
    db.touch()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await remote_routes.restore_remote_control(app)
        try:
            yield
        finally:
            await remote_routes.close_remote_control(app)

    app = FastAPI(lifespan=lifespan)
    app.state.state_db_path = str(db)
    app.include_router(remote_router, prefix="/api/v1")
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://engine", timeout=30) as client,
    ):
        yield app, client


async def _start_and_pair(client: AsyncClient, name: str) -> tuple[int, str]:
    started = (await client.post(f"{BASE}/start", json={"port": 0})).json()
    port = int(started["port"])
    async with httpx.AsyncClient(trust_env=False, timeout=10) as lan:
        paired = await lan.post(
            f"http://127.0.0.1:{port}{PAIR_PATH}",
            json={"code": started["code"], "device_name": name},
            headers={"host": f"127.0.0.1:{port}"},
        )
    assert paired.status_code == 201, paired.text
    return port, paired.json()["token"]


async def _command(port: int, token: str, body: object = PLAY) -> httpx.Response:
    async with httpx.AsyncClient(trust_env=False, timeout=10) as lan:
        return await lan.post(
            f"http://127.0.0.1:{port}{COMMAND_PATH}",
            json=body,
            headers={"host": f"127.0.0.1:{port}", "authorization": f"Bearer {token}"},
        )


def _engine_answers(*answers: httpx.Response | Exception) -> tuple[httpx.AsyncClient, list[dict[str, object]]]:
    """A stand-in loopback engine: each forward gets the next answer, and every body it saw is kept."""
    seen: list[dict[str, object]] = []
    queue = list(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.append(json.loads(request.content))
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


def test_status_shows_the_last_forwarded_command_with_the_device_name(tmp_path: Path) -> None:
    """[if] one play was forwarded [then] GET remote-control shows last_command with the device name and type, [else stop]."""

    async def run() -> None:
        async with _engine(tmp_path / "state") as (app, client):
            assert (await client.get(BASE)).json()["last_command"] is None
            port, token = await _start_and_pair(client, "Booth phone")
            session = app.state.remote_control_session
            session._command_http, seen = _engine_answers(httpx.Response(200, json={"results": [{"ok": True}]}))
            relayed = await _command(port, token)
            assert relayed.status_code == 200, relayed.text
            assert seen == [PLAY]
            last = (await client.get(BASE)).json()["last_command"]
            assert last["device_name"] == "Booth phone"
            assert last["type"] == "play"
            assert last["device_id"] and last["at"]

    asyncio.run(run())


def test_a_refused_command_is_not_shown_as_the_last_command(tmp_path: Path) -> None:
    """[if] the phone posts a type outside the allowlist [then] nothing reaches the bus and last_command stays empty, [else stop]."""

    async def run() -> None:
        async with _engine(tmp_path / "state") as (app, client):
            port, token = await _start_and_pair(client, "Booth phone")
            app.state.remote_control_session._command_http, seen = _engine_answers()
            refused = await _command(port, token, {"single": {"type": "autoplay", "enabled": True}})
            assert refused.status_code == 422, refused.text
            assert seen == []
            assert (await client.get(BASE)).json()["last_command"] is None

    asyncio.run(run())


def test_a_forwarded_command_logs_one_line_with_device_and_type(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a command is forwarded [then] one INFO line names the device and the type, [else stop]."""

    async def run() -> None:
        async with _engine(tmp_path / "state") as (app, client):
            port, token = await _start_and_pair(client, "Booth phone")
            app.state.remote_control_session._command_http, _ = _engine_answers(
                httpx.Response(200, json={"results": []})
            )
            with caplog.at_level(logging.INFO, logger="apps.webui.server.remote_control"):
                assert (await _command(port, token)).status_code == 200

    asyncio.run(run())
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("remote command ")]
    assert lines == ["remote command device=Booth phone type=play"]


def test_an_engine_error_on_one_request_does_not_block_the_next(tmp_path: Path) -> None:
    """[if] the engine is unreachable for one forward [then] that one answers 503 and the next still relays, [else stop]."""

    async def run() -> None:
        async with _engine(tmp_path / "state") as (app, client):
            port, token = await _start_and_pair(client, "Booth phone")
            app.state.remote_control_session._command_http, seen = _engine_answers(
                httpx.ConnectError("engine down"),
                httpx.Response(503, json={"error": "no_leader"}),
                httpx.Response(200, json={"results": [{"ok": True}]}),
            )
            down = await _command(port, token)
            assert down.status_code == 503 and down.json()["error"] == "engine_unavailable"
            no_leader = await _command(port, token)
            assert no_leader.status_code == 503 and no_leader.json() == {"error": "no_leader"}
            up = await _command(port, token)
            assert up.status_code == 200, up.text
            assert len(seen) == 3

    asyncio.run(run())
