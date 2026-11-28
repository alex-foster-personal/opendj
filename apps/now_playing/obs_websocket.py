"""obs-websocket 5 client: set one named OBS text input to the now-playing text.

Clean room, from the published protocol document (obsproject/obs-websocket
``docs/generated/protocol.md``, rpc version 1). The server sends ``Hello``
(op 0), optionally with an authentication challenge and salt; the client
answers ``Identify`` (op 1); the server confirms with ``Identified`` (op 2).
A ``Request`` (op 6) ``SetInputSettings`` with ``overlay: true`` updates the
input's text and is answered by ``RequestResponse`` (op 7). A wrong password
makes the server close with code 4009.

The client keeps one connection, sends only the CURRENT text after a
reconnect (never a replay of missed changes), and backs off 1 s doubling to
30 s between attempts. A refused password stops it: retrying cannot succeed
until the config changes, which builds a new client. The password is never
logged or stored anywhere but this object.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed
from websockets.typing import Subprotocol

_LOG = logging.getLogger(__name__)

AUTH_FAILED_CLOSE_CODE = 4009
RPC_VERSION = 1
FIRST_DELAY_S = 1.0
MAX_DELAY_S = 30.0

Connector = Callable[[str], AbstractAsyncContextManager[ClientConnection]]


def auth_string(password: str, salt: str, challenge: str) -> str:
    """base64(sha256(base64(sha256(password + salt)) + challenge)), as the protocol specifies."""
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


def reconnect_delays(first: float = FIRST_DELAY_S, cap: float = MAX_DELAY_S) -> Iterator[float]:
    """1 s, 2 s, 4 s ... capped at 30 s."""
    delay = first
    while True:
        yield min(delay, cap)
        delay *= 2


def _default_connector(url: str) -> AbstractAsyncContextManager[ClientConnection]:
    return connect(url, subprotocols=[Subprotocol("obswebsocket.json")], proxy=None)


class ObsAuthFailedError(RuntimeError):
    """OBS refused the password (close code 4009) or asked for one we lack."""


class ObsProtocolError(RuntimeError):
    """OBS answered with a message this client does not expect."""


class ObsWebSocketClient:
    """One connection to OBS that keeps ``input_name`` showing the current text."""

    def __init__(
        self,
        *,
        url: str | None,
        input_name: str,
        password: str | None = None,
        connector: Connector = _default_connector,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.url = url
        self.input_name = input_name
        self._password = password
        self._connector = connector
        self._sleep = sleep
        self._text: str | None = None
        self._changed = asyncio.Event()
        self._request_id = 0
        self.connected = False
        self.last_error: str | None = None

    def set_text(self, text: str) -> None:
        """The text to show; sent now if connected, else once reconnected."""
        self._text = text
        self._changed.set()

    async def run(self) -> None:
        """Connect and keep the input current until cancelled or auth fails."""
        if not self.url:
            return
        delays = reconnect_delays()
        while True:
            try:
                async with self._connector(self.url) as ws:
                    await self._identify(ws)
                    delays = reconnect_delays()
                    self.connected = True
                    _LOG.info("obs-websocket: identified at %s", self.url)
                    await self._serve(ws)
            except ObsAuthFailedError as exc:
                self.connected = False
                self.last_error = "auth_failed"
                _LOG.warning("obs-websocket: %s at %s; not retrying until the config changes", exc, self.url)
                return
            except (ConnectionClosed, OSError, ObsProtocolError) as exc:
                self.connected = False
                self.last_error = f"connection lost: {exc}"
                _LOG.info("obs-websocket: %s", self.last_error)
            await self._sleep(next(delays))

    async def _identify(self, ws: ClientConnection) -> None:
        hello = json.loads(await ws.recv())
        if hello.get("op") != 0:
            raise ObsProtocolError(f"expected Hello (op 0), got op {hello.get('op')!r}")
        identify: dict[str, Any] = {"rpcVersion": RPC_VERSION}
        challenge = hello.get("d", {}).get("authentication")
        if challenge:
            if not self._password:
                raise ObsAuthFailedError("OBS asks for a password and none is configured")
            identify["authentication"] = auth_string(self._password, challenge["salt"], challenge["challenge"])
        await ws.send(json.dumps({"op": 1, "d": identify}))
        try:
            reply = json.loads(await ws.recv())
        except ConnectionClosed as exc:
            if exc.rcvd is not None and exc.rcvd.code == AUTH_FAILED_CLOSE_CODE:
                raise ObsAuthFailedError("OBS refused the password") from exc
            raise
        if reply.get("op") != 2:
            raise ObsProtocolError(f"expected Identified (op 2), got op {reply.get('op')!r}")
        if self._text is not None:
            self._changed.set()

    async def _serve(self, ws: ClientConnection) -> None:
        reader = asyncio.ensure_future(self._read(ws))
        try:
            while True:
                waiter = asyncio.ensure_future(self._changed.wait())
                done, _ = await asyncio.wait({reader, waiter}, return_when=asyncio.FIRST_COMPLETED)
                if reader in done:
                    waiter.cancel()
                    reader.result()
                    raise ObsProtocolError("OBS closed the connection")
                self._changed.clear()
                if self._text is not None:
                    await self._send_text(ws, self._text)
        finally:
            reader.cancel()

    async def _send_text(self, ws: ClientConnection, text: str) -> None:
        self._request_id += 1
        request = {
            "requestType": "SetInputSettings",
            "requestId": str(self._request_id),
            "requestData": {"inputName": self.input_name, "inputSettings": {"text": text}, "overlay": True},
        }
        await ws.send(json.dumps({"op": 6, "d": request}))

    async def _read(self, ws: ClientConnection) -> None:
        async for raw in ws:
            message = json.loads(raw)
            if message.get("op") != 7:
                continue
            status = message.get("d", {}).get("requestStatus", {})
            if status.get("result") is False:
                self.last_error = status.get("comment") or f"request failed with code {status.get('code')}"
            else:
                self.last_error = None
