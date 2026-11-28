"""A loopback obs-websocket 5 server speaking the five opcodes the client uses.

Hello (0) with an optional challenge, Identify (1) checked against the
password (close 4009 when wrong), Identified (2), Request (6) recorded and
answered by RequestResponse (7). The auth check is written from the protocol
document, separately from the client's helper.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve

SALT = "lM1GncleQOaCu9lT1yeUZhFYnqhsLLP1G5lAGo3ixaI="
CHALLENGE = "+IxH4CnCiqpX1rM9scsNynZzbOe4KhDeYcTNS3PDaeY="


def expected_auth(password: str) -> str:
    secret = base64.b64encode(hashlib.sha256(password.encode() + SALT.encode()).digest())
    return base64.b64encode(hashlib.sha256(secret + CHALLENGE.encode()).digest()).decode()


@dataclass
class FakeObs:
    password: str | None = None
    # RequestResponse result and comment for every request.
    result: bool = True
    comment: str | None = None
    # Close each connection after this many requests (None: never).
    drop_after: int | None = None
    identifies: list[dict[str, Any]] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    connections: int = 0

    async def handler(self, ws: ServerConnection) -> None:
        self.connections += 1
        hello: dict[str, Any] = {"obsWebSocketVersion": "5.0.0", "rpcVersion": 1}
        if self.password is not None:
            hello["authentication"] = {"challenge": CHALLENGE, "salt": SALT}
        await ws.send(json.dumps({"op": 0, "d": hello}))
        identify = json.loads(await ws.recv())
        self.identifies.append(identify)
        if self.password is not None and identify["d"].get("authentication") != expected_auth(self.password):
            await ws.close(4009, "Authentication failed.")
            return
        await ws.send(json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
        served = 0
        async for raw in ws:
            message = json.loads(raw)
            if message["op"] != 6:
                continue
            self.requests.append(message["d"])
            status: dict[str, Any] = {"result": self.result, "code": 100 if self.result else 600}
            if self.comment is not None:
                status["comment"] = self.comment
            reply = {"requestType": message["d"]["requestType"], "requestId": message["d"]["requestId"]}
            await ws.send(json.dumps({"op": 7, "d": {**reply, "requestStatus": status}}))
            served += 1
            if self.drop_after is not None and served >= self.drop_after:
                await ws.close()
                return

    async def start(self) -> Server:
        return await serve(self.handler, "127.0.0.1", 0)


def url_of(server: Server) -> str:
    port = next(iter(server.sockets)).getsockname()[1]
    return f"ws://127.0.0.1:{port}"
