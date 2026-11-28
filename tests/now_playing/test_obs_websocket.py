"""obs-websocket 5 client (#10342) against a loopback fake OBS server.

Regression lines:
  if Identify's authentication differs from the protocol's formula then broken
  if a refused password is retried or reported as anything but auth_failed then broken
  if one set_text sends anything but one SetInputSettings with overlay true then broken
  if a failed RequestResponse does not set last_error from its comment then broken
  if reconnects do not wait 1 s, 2 s, 4 s capped at 30 s, or replay missed texts, then broken
  if the password shows up in the log then broken
  if a client with no url opens a socket then broken
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from itertools import islice
from unittest.mock import MagicMock

import pytest
from websockets.asyncio.client import ClientConnection, connect

from apps.now_playing.obs_websocket import ObsWebSocketClient, auth_string, reconnect_delays
from tests.now_playing.fake_obs_server import CHALLENGE, SALT, FakeObs, url_of

PASSWORD = "correct horse battery"


async def _until(check: Callable[[], bool], timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.01)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_auth_string_matches_the_protocol_formula() -> None:
    """The string is base64(sha256(base64(sha256(password + salt)) + challenge))."""
    inner = base64.b64encode(hashlib.sha256(f"{PASSWORD}{SALT}".encode()).digest()).decode()
    want = base64.b64encode(hashlib.sha256(f"{inner}{CHALLENGE}".encode()).digest()).decode()
    assert auth_string(PASSWORD, SALT, CHALLENGE) == want


def test_identify_with_password_is_identified() -> None:
    """The client answers the challenge, OBS answers Identified, and the client reports connected."""

    async def go() -> None:
        obs = FakeObs(password=PASSWORD)
        async with await obs.start() as server:
            client = ObsWebSocketClient(url=url_of(server), input_name="Now Playing", password=PASSWORD)
            task = asyncio.create_task(client.run())
            await _until(lambda: client.connected)
            await _stop(task)
        assert obs.identifies[0]["op"] == 1
        assert obs.identifies[0]["d"] == {"rpcVersion": 1, "authentication": auth_string(PASSWORD, SALT, CHALLENGE)}

    asyncio.run(go())


def test_wrong_password_reports_auth_failed_and_does_not_retry(caplog: pytest.LogCaptureFixture) -> None:
    """A 4009 close ends run() with last_error auth_failed, one connection, and no password in the log."""

    async def go() -> None:
        obs = FakeObs(password=PASSWORD)
        sleeps: list[float] = []

        async def sleep(delay: float) -> None:
            sleeps.append(delay)

        async with await obs.start() as server:
            client = ObsWebSocketClient(
                url=url_of(server), input_name="Now Playing", password="hunter2-wrong", sleep=sleep
            )
            await asyncio.wait_for(client.run(), timeout=5)
        assert client.last_error == "auth_failed"
        assert client.connected is False
        assert obs.connections == 1
        assert sleeps == []

    with caplog.at_level(logging.DEBUG):
        asyncio.run(go())
    assert "auth" in caplog.text
    assert "hunter2-wrong" not in caplog.text
    assert PASSWORD not in caplog.text


def test_set_text_sends_one_set_input_settings_and_surfaces_a_failure() -> None:
    """One set_text is one request with inputName, inputSettings.text and overlay; a false result sets last_error."""

    async def go() -> None:
        obs = FakeObs(result=False, comment="No source was found by the name of `Now Playing`.")
        async with await obs.start() as server:
            client = ObsWebSocketClient(url=url_of(server), input_name="Now Playing")
            task = asyncio.create_task(client.run())
            await _until(lambda: client.connected)
            client.set_text("Artist - Title")
            await _until(lambda: client.last_error is not None)
            await asyncio.sleep(0.05)
            await _stop(task)
        assert len(obs.requests) == 1
        request = obs.requests[0]
        assert request["requestType"] == "SetInputSettings"
        assert request["requestData"] == {
            "inputName": "Now Playing",
            "inputSettings": {"text": "Artist - Title"},
            "overlay": True,
        }
        assert client.last_error == "No source was found by the name of `Now Playing`."

    asyncio.run(go())


def test_reconnect_backs_off_and_sends_only_the_current_text() -> None:
    """After a drop the client waits 1, 2, 4 s across failed attempts, then sends the latest text once."""
    assert list(islice(reconnect_delays(), 7)) == [1, 2, 4, 8, 16, 30, 30]

    async def go() -> None:
        obs = FakeObs(drop_after=1)
        sleeps: list[float] = []
        attempts = 0

        async def sleep(delay: float) -> None:
            sleeps.append(delay)
            if len(sleeps) == 1:
                # Two track changes while OBS is away; it stays up once back.
                obs.drop_after = None
                client.set_text("second")
                client.set_text("third")

        def connector(url: str) -> AbstractAsyncContextManager[ClientConnection]:
            nonlocal attempts
            attempts += 1
            if attempts in (2, 3):
                raise OSError("connection refused")
            return connect(url, proxy=None)

        async with await obs.start() as server:
            client = ObsWebSocketClient(url=url_of(server), input_name="Now Playing", connector=connector, sleep=sleep)
            task = asyncio.create_task(client.run())
            await _until(lambda: client.connected)
            client.set_text("first")
            await _until(lambda: len(obs.requests) == 2)
            await asyncio.sleep(0.05)
            await _stop(task)
        assert sleeps == [1, 2, 4]
        assert attempts == 4
        assert [r["requestData"]["inputSettings"]["text"] for r in obs.requests] == ["first", "third"]

    asyncio.run(go())


def test_no_url_opens_no_socket() -> None:
    """Without a url run() returns at once and the connector is never called."""
    connector = MagicMock()
    client = ObsWebSocketClient(url=None, input_name="Now Playing", connector=connector)
    asyncio.run(asyncio.wait_for(client.run(), timeout=1))
    connector.assert_not_called()
    assert client.connected is False
