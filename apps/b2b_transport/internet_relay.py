"""Internet B2B relay URL, WebSocket open, and JSON control-frame helpers."""

from __future__ import annotations

import json
import os
import struct
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from websockets.exceptions import InvalidStatus, InvalidURI
from websockets.sync.client import ClientConnection, connect

from apps.b2b_pairing.b2b_pairing import PairingError

RELAY_URL_ENV = "MDT_B2B_RELAY_URL"
INTERNET_PAIRING_FILE = "b2b-internet-pairing.json"
PROTOCOL_VERSION = 1
#: Seconds the joiner waits for each inviter answer during pairing.
PAIRING_LEG_TIMEOUT_S = 15.0
CONNECT_TIMEOUT_S = 10.0
#: Joiner re-sends handshake message 1 this often while a peer is present but no session exists.
HANDSHAKE_RETRY_S = 2.0
RECONNECT_BACKOFF_S = (0.5, 1.0, 2.0, 5.0)
#: Room frames: 1-byte kind, then the Noise message or ``counter(8) || ciphertext``.
FRAME_HANDSHAKE_1 = 1
FRAME_HANDSHAKE_2 = 2
FRAME_DATA = 3
_COUNTER = struct.Struct(">Q")
#: B2BNET-08: one door message (its JSON) is at most this; a larger one is refused locally with 413.
MAX_DOOR_MESSAGE_BYTES = 8 * 1024 * 1024
#: Plaintext per data frame. Sealed (+16 tag) behind kind(1) and counter(8), it stays under the
#: relay's 64 KiB room-frame cap (private-path-redacted MAX_ROOM_FRAME).
DOOR_FRAGMENT_BYTES = 60_000
#: First plaintext byte of every data frame: more fragments follow, or this one ends the message.
FRAGMENT_MORE, FRAGMENT_LAST = 1, 0
#: The ``closed`` reason the relay's Rendezvous alarm sends when an invite's time-box ends (B2BNET-06/10).
RELAY_EXPIRED_REASON = "invite expired"

Role = Literal["inviter", "joiner"]


def relay_url() -> str:
    """The relay base URL from config, or a named refusal. No default, by design."""
    raw = os.environ.get(RELAY_URL_ENV, "").strip()
    if not raw:
        raise PairingError("relay_unconfigured", f"Internet B2B needs a relay: set {RELAY_URL_ENV} to its URL", 503)
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise PairingError("relay_unconfigured", f"{RELAY_URL_ENV} must be an http(s) URL, got {raw!r}", 503)
    return raw.rstrip("/")


def _ws_url(base: str, path: str) -> str:
    parts = urlsplit(base)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, parts.path.rstrip("/") + path, "", ""))


def _open_socket(base: str, path: str) -> ClientConnection:
    """A relay WebSocket, with the relay's named HTTP refusal turned into a ``PairingError``."""
    try:
        return connect(
            _ws_url(base, path),
            open_timeout=CONNECT_TIMEOUT_S,
            max_size=2**17,
            compression=None,
            user_agent_header="opendj-b2b-internet/1",
        )
    except InvalidStatus as exc:
        status = exc.response.status_code
        try:
            error = json.loads(exc.response.body or b"{}").get("error", {})
        except ValueError:
            error = {}
        code = str(error.get("code") or f"relay_http_{status}")
        raise PairingError(
            _RELAY_CODES.get(code, code),
            str(error.get("message") or f"relay refused ({status})"),
            _RELAY_STATUS.get(code, 502),
        ) from exc
    except (OSError, InvalidURI, TimeoutError) as exc:
        raise PairingError(
            "relay_unreachable", f"cannot reach the B2B relay: {type(exc).__name__}: {exc}", 502
        ) from exc


#: Relay refusal codes -> the names the LAN pairing already uses, where one fits.
_RELAY_CODES = {
    "nameplate_closed": "invite_closed",
    "attempts_exhausted": "invite_closed",
    "inviter_absent": "no_inviter_found",
}
_RELAY_STATUS = {
    "nameplate_closed": 410,
    "attempts_exhausted": 410,
    "inviter_absent": 404,
    "busy": 409,
    "upgrade_rate_limited": 429,
    "room_budget_exceeded": 429,
    "relay_internal": 503,
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _send_json(ws: ClientConnection, body: dict[str, Any]) -> None:
    ws.send(json.dumps(body))


def _recv_json(ws: ClientConnection, timeout: float | None) -> dict[str, Any]:
    raw = ws.recv(timeout=timeout)
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise PairingError("bad_message", "relay frame is not a JSON object")
    return data
