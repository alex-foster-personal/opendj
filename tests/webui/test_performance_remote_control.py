"""REMOTE-CTL: engine routes for phone-remote start, stop, rotate, forget (#10434).

[if] nothing started [then] GET is off with no code, [else stop].
[if] start twice [then] same port and code, [else stop].
[if] stop then start [then] devices survive and token pings, [else stop].
[if] rotate while listening [then] new code same port, [else stop].
[if] forget [then] device gone and token 401, [else stop].
[if] engine quits while listening [then] port refuses, [else stop].
"""

from __future__ import annotations

import asyncio
import hashlib
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.testclient import TestClient

from apps.webui.server import rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.remote_control import PAIR_PATH, PING_PATH
from apps.webui.server.routes import performance_remote_control as remote_routes
from apps.webui.server.routes.performance_remote_control import router as remote_router
from tests.webui.testclient_host import TEST_HOST_BASE_URL

pytestmark = pytest.mark.requirement("REMOTE-CTL-12096")

BASE = "/api/v1/performance/remote-control"


def _port_refuses(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        return probe.connect_ex(("127.0.0.1", port)) != 0


@asynccontextmanager
async def _engine(state_dir: Path) -> AsyncIterator[AsyncClient]:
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
    transport = ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://engine", timeout=30) as client,
    ):
        yield client


async def _pair_phone(port: int, code: str) -> tuple[str, str]:
    async with httpx.AsyncClient(trust_env=False, timeout=10) as lan:
        paired = await lan.post(
            f"http://127.0.0.1:{port}{PAIR_PATH}",
            json={"code": code, "device_name": "Test phone"},
            headers={"host": f"127.0.0.1:{port}"},
        )
        assert paired.status_code == 201, paired.text
        body = paired.json()
        return body["device_id"], body["token"]


async def _ping(port: int, token: str) -> int:
    async with httpx.AsyncClient(trust_env=False, timeout=10) as lan:
        response = await lan.get(
            f"http://127.0.0.1:{port}{PING_PATH}",
            headers={"host": f"127.0.0.1:{port}", "authorization": f"Bearer {token}"},
        )
        return response.status_code


def test_get_before_start_is_off(state_dir: Path) -> None:
    """[if] listener not started [then] off with empty devices, [else stop]."""

    async def run() -> None:
        async with _engine(state_dir) as client:
            got = await client.get(BASE)
            assert got.status_code == 200, got.text
            body = got.json()
            assert body["status"] == "off"
            assert body["code"] is None
            assert body["devices"] == []
            assert body["max_wrong_codes"] == 5

    asyncio.run(run())


def test_start_is_idempotent_on_port_and_code(state_dir: Path) -> None:
    """[if] start twice [then] same port and code, [else stop]."""

    async def run() -> None:
        async with _engine(state_dir) as client:
            first = await client.post(f"{BASE}/start", json={"port": 0})
            assert first.status_code == 200, first.text
            one = first.json()
            assert one["status"] == "listening"
            assert one["code"]
            assert int(one["port"]) > 0
            assert one.get("address") or one.get("address_error")
            second = await client.post(f"{BASE}/start", json={"port": 0})
            assert second.status_code == 200, second.text
            two = second.json()
            assert two["port"] == one["port"]
            assert two["code"] == one["code"]

    asyncio.run(run())


def test_stop_then_start_keeps_devices_and_token(state_dir: Path) -> None:
    """[if] stop then start [then] paired device and token still work, [else stop]."""

    async def run() -> None:
        async with _engine(state_dir) as client:
            started = await client.post(f"{BASE}/start", json={"port": 0})
            body = started.json()
            port = int(body["port"])
            code = body["code"]
            device_id, token = await _pair_phone(port, code)
            stopped = await client.post(f"{BASE}/stop")
            assert stopped.status_code == 200
            assert stopped.json()["status"] == "off"
            assert _port_refuses(port)
            again_stop = await client.post(f"{BASE}/stop")
            assert again_stop.status_code == 200
            assert again_stop.json()["status"] == "off"
            restarted = await client.post(f"{BASE}/start", json={"port": 0})
            assert restarted.status_code == 200
            new_body = restarted.json()
            new_port = int(new_body["port"])
            devices = new_body["devices"]
            assert len(devices) == 1
            assert devices[0]["device_id"] == device_id
            assert devices[0]["device_name"] == "Test phone"
            assert await _ping(new_port, token) == 200

    asyncio.run(run())


def test_rotate_code_while_listening(state_dir: Path) -> None:
    """[if] rotate while listening [then] new code same port, [else stop]."""

    async def run() -> None:
        async with _engine(state_dir) as client:
            started = await client.post(f"{BASE}/start", json={"port": 0})
            before = started.json()
            port = before["port"]
            old_code = before["code"]
            rotated = await client.post(f"{BASE}/rotate-code")
            assert rotated.status_code == 200
            after = rotated.json()
            assert after["code"] != old_code
            assert after["port"] == port
            assert after["status"] == "listening"
            off = await client.post(f"{BASE}/stop")
            assert off.status_code == 200
            conflict = await client.post(f"{BASE}/rotate-code")
            assert conflict.status_code == 409

    asyncio.run(run())


def test_forget_device_and_token_401(state_dir: Path) -> None:
    """[if] forget [then] gone from status and ping 401, [else stop]."""

    async def run() -> None:
        async with _engine(state_dir) as client:
            started = await client.post(f"{BASE}/start", json={"port": 0})
            body = started.json()
            port = int(body["port"])
            device_id, token = await _pair_phone(port, body["code"])
            deleted = await client.delete(f"{BASE}/devices/{device_id}")
            assert deleted.status_code == 200
            assert device_id not in {d["device_id"] for d in deleted.json()["devices"]}
            fresh = await client.get(BASE)
            assert device_id not in {d["device_id"] for d in fresh.json()["devices"]}
            assert await _ping(port, token) == 401
            missing = await client.delete(f"{BASE}/devices/{device_id}")
            assert missing.status_code == 404
            unknown = await client.delete(f"{BASE}/devices/nope")
            assert unknown.status_code == 404
            await client.post(f"{BASE}/stop")
            await client.post(f"{BASE}/start", json={"port": 0})
            started2 = await client.post(f"{BASE}/start", json={"port": 0})
            port2 = int(started2.json()["port"])
            dev2, tok2 = await _pair_phone(port2, started2.json()["code"])
            await client.post(f"{BASE}/stop")
            off_forget = await client.delete(f"{BASE}/devices/{dev2}")
            assert off_forget.status_code == 200
            assert dev2 not in {d["device_id"] for d in off_forget.json()["devices"]}

    asyncio.run(run())


def test_responses_never_leak_token_or_hash(state_dir: Path) -> None:
    """[if] paired [then] API text has no token or sha256, [else stop]."""

    async def run() -> None:
        async with _engine(state_dir) as client:
            started = await client.post(f"{BASE}/start", json={"port": 0})
            body = started.json()
            port = int(body["port"])
            device_id, token = await _pair_phone(port, body["code"])
            digest = hashlib.sha256(token.encode()).hexdigest()
            status = await client.get(BASE)
            start_again = await client.post(f"{BASE}/start", json={"port": 0})
            forget = await client.delete(f"{BASE}/devices/{device_id}")
            for response in (status, start_again, forget):
                text = response.text
                assert token not in text
                assert digest not in text
                assert "token_sha256" not in text

    asyncio.run(run())


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


def test_create_app_shutdown_releases_listener_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] TestClient closes while listening [then] port refuses within 6s, [else stop]."""

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)
    db = state_dir / "state.db"
    db.touch()
    monkeypatch.setattr(rb_vendor, "playlist_order_index", dict)
    app = create_app(
        backend=InMemoryBackend(),
        state_db_path=str(db),
        mount_frontend=False,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        syncthing_status_fn=lambda: None,
    )
    port_holder: list[int] = []
    with TestClient(app, base_url=TEST_HOST_BASE_URL) as client:
        started = client.post(f"{BASE}/start", json={"port": 0})
        assert started.status_code == 200, started.text
        port_holder.append(int(started.json()["port"]))
    port = port_holder[0]
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if _port_refuses(port):
            return
        time.sleep(0.1)
    raise AssertionError("if the port stays open after shutdown then quit wiring failed")
