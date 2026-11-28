"""Internet B2B sealed door channel after pairing (Noise NNpsk0 over the relay room)."""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection

from apps.b2b_pairing.b2b_pairing import PairingError
from apps.b2b_transport.door import DoorAnswer, DoorRequest, json_door_answer
from apps.b2b_transport.internet_pairing import InternetPairing
from apps.b2b_transport.internet_relay import (
    DOOR_FRAGMENT_BYTES,
    FRAME_DATA,
    FRAME_HANDSHAKE_1,
    FRAME_HANDSHAKE_2,
    FRAGMENT_LAST,
    FRAGMENT_MORE,
    HANDSHAKE_RETRY_S,
    MAX_DOOR_MESSAGE_BYTES,
    RECONNECT_BACKOFF_S,
    _COUNTER,
    _now,
    _open_socket,
)
from apps.b2b_transport.noise import Initiator, NoiseError, Responder, Session, derive_psk, prologue_for

Server = Callable[[DoorRequest], DoorAnswer]


@dataclass(frozen=True)
class Hello:
    device_id: str
    label: str


class DoorChannel:
    """The post-pairing room: Noise NNpsk0 per connect, then door requests both ways.

    The joiner is always the Noise initiator; the inviter answers. A new responder session is
    held PENDING until a data frame authenticates under it, so a replayed handshake message 1
    cannot knock out the live session.
    """

    def __init__(
        self,
        base: str,
        pairing: InternetPairing,
        serve: Server,
        hello: Hello,
        on_hello: Callable[[Hello], None],
        record_wire: bool = False,
    ) -> None:
        self.base = base
        self.pairing = pairing
        self._serve = serve
        self._hello = hello
        self._on_hello = on_hello
        self._psk = derive_psk(pairing.token)
        self._prologue = prologue_for(pairing.room)
        self._lock = threading.RLock()
        #: Held across every fragment of one message so two messages never interleave on the wire.
        self._send_lock = threading.RLock()
        self._inbound = bytearray()
        #: The counter the next data frame must carry; a gap means the relay dropped or reordered frames.
        self._inbound_next: int | None = None
        #: After a gap, frames are dropped up to the next message boundary so no partial message is spliced.
        self._inbound_resync = False
        self._ws: ClientConnection | None = None
        self._session: Session | None = None
        self._pending: Session | None = None
        self._initiator: Initiator | None = None
        self._peer_present = False
        self._established = threading.Event()
        self._stopping = threading.Event()
        self._next_id = 0
        self._waiters: dict[int, tuple[threading.Event, list[DoorAnswer]]] = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="b2b-internet-serve")
        self.peer: Hello | None = None
        self.last_error: str | None = None
        #: UTC ISO time the current sealed session came up; None while there is none.
        self.connected_since: str | None = None
        self.sessions_established = 0
        self.frames_rejected = 0
        #: B2BNET-16: room frames and bytes this side put on and took off the relay (all sessions);
        #: what the relay's per-room budget is sized against.
        self.traffic = {"frames_sent": 0, "bytes_sent": 0, "frames_received": 0, "bytes_received": 0}
        #: Test-only: every frame this side put on the wire (the replay test re-sends them).
        self.wire_log: list[bytes] | None = [] if record_wire else None
        self._thread = threading.Thread(target=self._run, name="b2b-internet-door", daemon=True)

    # ------------------------------------------------------------ lifecycle

    def start(self) -> DoorChannel:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stopping.set()
        with self._lock:
            ws = self._ws
        if ws is not None:
            ws.close()
        self._thread.join(timeout=5)
        self._pool.shutdown(wait=False, cancel_futures=True)

    @property
    def connected(self) -> bool:
        return self._established.is_set()

    def wait_connected(self, timeout: float) -> bool:
        return self._established.wait(timeout)

    def status(self) -> dict[str, Any]:
        with self._lock:
            relay_connected = self._ws is not None
        return {
            "connected": self.connected,
            "peer_present": self._peer_present,
            "relay_connected": relay_connected,
            "connected_since": self.connected_since if self.connected else None,
            "sessions_established": self.sessions_established,
            "frames_rejected": self.frames_rejected,
            "last_error": self.last_error,
            **self.traffic,
        }

    # ------------------------------------------------------------ outgoing requests

    def request(self, request: DoorRequest, timeout: float) -> DoorAnswer:
        if not self.wait_connected(timeout):
            raise PairingError(
                "peer_unreachable",
                f"no internet session with the partner within {timeout:g}s "
                f"({self.last_error or 'partner not connected to the relay'})",
                504,
            )
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            done: tuple[threading.Event, list[DoorAnswer]] = (threading.Event(), [])
            self._waiters[request_id] = done
        try:
            self._send_data(request.to_wire(request_id))
            if not done[0].wait(timeout):
                raise PairingError(
                    "peer_unreachable", f"the partner did not answer {request.path} within {timeout:g}s", 504
                )
            return done[1][0]
        finally:
            with self._lock:
                self._waiters.pop(request_id, None)

    # ------------------------------------------------------------ socket loop

    def _run(self) -> None:
        attempt = 0
        while not self._stopping.is_set():
            try:
                ws = _open_socket(self.base, f"/v1/rooms/{self.pairing.room}/ws")
            except PairingError as exc:
                self.last_error = f"{exc.code}: {exc}"
                self._stopping.wait(RECONNECT_BACKOFF_S[min(attempt, len(RECONNECT_BACKOFF_S) - 1)])
                attempt += 1
                continue
            attempt = 0
            with self._lock:
                self._ws = ws
            try:
                self._pump(ws)
            except ConnectionClosed as exc:
                self.last_error = f"relay connection closed: {exc}"
            finally:
                with self._lock:
                    self._ws = None
                    self._drop_session()
                ws.close()
            if not self._stopping.is_set():
                self._stopping.wait(RECONNECT_BACKOFF_S[0])

    def _pump(self, ws: ClientConnection) -> None:
        last_hs1 = 0.0
        while not self._stopping.is_set():
            try:
                message = ws.recv(timeout=HANDSHAKE_RETRY_S / 2)
            except TimeoutError:
                message = None
            if isinstance(message, str):
                control = json.loads(message)
                if control.get("t") == "peer":
                    self._peer_present = bool(control.get("present"))
                    with self._lock:
                        self._drop_session()
                    last_hs1 = 0.0
            elif isinstance(message, bytes):
                self.traffic["frames_received"] += 1
                self.traffic["bytes_received"] += len(message)
                self._on_frame(message)
            if (
                self.pairing.role == "joiner"
                and self._peer_present
                and not self.connected
                and time.monotonic() - last_hs1 >= HANDSHAKE_RETRY_S
            ):
                self._send_handshake_1()
                last_hs1 = time.monotonic()

    def _drop_session(self) -> None:
        self._session = self._pending = self._initiator = None
        self._reset_inbound()
        self._established.clear()
        self.connected_since = None

    def _put(self, frame: bytes) -> None:
        with self._lock:
            ws = self._ws
            if self.wire_log is not None:
                self.wire_log.append(frame)
        if ws is None:
            raise PairingError("peer_unreachable", "not connected to the relay", 504)
        with self._send_lock:
            ws.send(frame)
            self.traffic["frames_sent"] += 1
            self.traffic["bytes_sent"] += len(frame)

    # ------------------------------------------------------------ handshake

    def _send_handshake_1(self) -> None:
        with self._lock:
            self._initiator = Initiator(self._psk, self._prologue)
            message = self._initiator.write_message_1()
        self._put(bytes([FRAME_HANDSHAKE_1]) + message)

    def _on_frame(self, frame: bytes) -> None:
        try:
            self._handle_frame(frame[0], frame[1:])
        except NoiseError as exc:
            self.frames_rejected += 1
            self.last_error = f"rejected frame: {exc}"

    def _handle_frame(self, kind: int, body: bytes) -> None:
        if kind == FRAME_HANDSHAKE_1 and self.pairing.role == "inviter":
            responder = Responder(self._psk, self._prologue)
            responder.read_message_1(body)
            reply, session = responder.write_message_2()
            with self._lock:
                self._pending = session
            self._put(bytes([FRAME_HANDSHAKE_2]) + reply)
        elif kind == FRAME_HANDSHAKE_2 and self.pairing.role == "joiner":
            with self._lock:
                initiator, self._initiator = self._initiator, None
            if initiator is None:
                raise NoiseError("handshake message 2 with no handshake in flight")
            session, _ = initiator.read_message_2(body)
            self._promote(session)
            self._send_data({"k": "hello", "device_id": self._hello.device_id, "label": self._hello.label})
        elif kind == FRAME_DATA:
            self._on_data(body)
        else:
            raise NoiseError(f"frame kind {kind} is not valid for the {self.pairing.role}")

    def _promote(self, session: Session) -> None:
        with self._lock:
            self._session, self._pending = session, None
            self._reset_inbound()
            self.sessions_established += 1
            self.connected_since = _now()
            self._established.set()

    # ------------------------------------------------------------ data frames

    def _send_data(self, message: dict[str, Any]) -> None:
        """Seal ``message`` as one or more data frames, each under the relay's frame cap."""
        payload = json.dumps(message).encode()
        if len(payload) > MAX_DOOR_MESSAGE_BYTES:
            raise PairingError(
                "door_message_too_large",
                f"a {len(payload)}-byte door message is over the internet cap of {MAX_DOOR_MESSAGE_BYTES} bytes",
                413,
            )
        pieces = [payload[i : i + DOOR_FRAGMENT_BYTES] for i in range(0, len(payload), DOOR_FRAGMENT_BYTES)]
        header = bytes([FRAME_DATA])
        with self._send_lock:
            with self._lock:
                session = self._session
            for index, piece in enumerate(pieces):
                flag = FRAGMENT_LAST if index == len(pieces) - 1 else FRAGMENT_MORE
                with self._lock:
                    if session is None or self._session is not session:
                        raise PairingError("peer_unreachable", "no internet session (or it changed mid-message)", 504)
                    counter, sealed = session.seal(bytes([flag]) + piece, header)
                self._put(header + _COUNTER.pack(counter) + sealed)

    def _on_data(self, body: bytes) -> None:
        if len(body) < _COUNTER.size:
            raise NoiseError("data frame too short")
        counter, ciphertext = _COUNTER.unpack(body[: _COUNTER.size])[0], body[_COUNTER.size :]
        header = bytes([FRAME_DATA])
        with self._lock:
            candidates = [s for s in (self._session, self._pending) if s is not None]
        plaintext = None
        for session in candidates:
            try:
                plaintext = session.open(counter, ciphertext, header)
            except NoiseError:
                continue
            if session is not self._session:
                self._promote(session)
            break
        if plaintext is None:
            raise NoiseError(f"data frame {counter} opened under no live session (replayed, stale or forged)")
        message = self._reassemble(counter, plaintext)
        if message is not None:
            self._dispatch(json.loads(message))

    def _reset_inbound(self) -> None:
        self._inbound = bytearray()
        self._inbound_next = None
        self._inbound_resync = False

    def _reassemble(self, counter: int, plaintext: bytes) -> bytes | None:
        """Collect consecutive fragments; the whole message once its last fragment arrives, else None.

        A session's data frames carry consecutive counters (one sender, one ordered socket), so a
        gap means the relay dropped or reordered a frame: the partial message is discarded and
        frames are dropped up to the next message boundary rather than spliced together."""
        if not plaintext or plaintext[0] not in (FRAGMENT_MORE, FRAGMENT_LAST):
            with self._lock:
                self._reset_inbound()
            raise NoiseError("data frame has no fragment flag")
        with self._lock:
            if self._inbound_next is not None and counter != self._inbound_next:
                self._inbound, self._inbound_resync = bytearray(), True
            self._inbound_next = counter + 1
            if self._inbound_resync:
                self._inbound_resync = plaintext[0] == FRAGMENT_MORE
                raise NoiseError(f"data frame {counter} follows a counter gap; dropped up to the next message")
            self._inbound += plaintext[1:]
            if len(self._inbound) > MAX_DOOR_MESSAGE_BYTES:
                self._inbound, self._inbound_resync = bytearray(), plaintext[0] == FRAGMENT_MORE
                raise NoiseError(f"inbound door message is over the {MAX_DOOR_MESSAGE_BYTES}-byte cap")
            if plaintext[0] == FRAGMENT_MORE:
                return None
            message, self._inbound = bytes(self._inbound), bytearray()
        return message

    def _dispatch(self, message: dict[str, Any]) -> None:
        kind = message.get("k")
        if kind == "hello":
            self.peer = Hello(device_id=str(message["device_id"]), label=str(message["label"]))
            self._on_hello(self.peer)
            if self.pairing.role == "inviter":  # the joiner's hello opens each session; answer it once
                self._send_data({"k": "hello", "device_id": self._hello.device_id, "label": self._hello.label})
        elif kind == "req":
            self._pool.submit(self._answer_request, message)
        elif kind == "res":
            with self._lock:
                waiter = self._waiters.get(int(message["id"]))
            if waiter is not None:
                waiter[1].append(DoorAnswer.from_wire(message))
                waiter[0].set()
        else:
            raise NoiseError(f"unknown door message kind {kind!r}")

    def _answer_request(self, message: dict[str, Any]) -> None:
        request_id = int(message["id"])
        try:
            answer = self._serve(DoorRequest.from_wire(message))
        except (ValueError, KeyError, TypeError) as exc:
            answer = json_door_answer(400, {"detail": f"bad door message: {exc}"})
        try:
            self._send_data(answer.to_wire(request_id))
        except PairingError as exc:
            if exc.code != "door_message_too_large":
                return  # no session to answer on; the requester times out with its own 504
            refusal = json_door_answer(413, {"detail": str(exc), "code": exc.code})
            with contextlib.suppress(PairingError, ConnectionClosed):  # session gone: the requester's own 504
                self._send_data(refusal.to_wire(request_id))
        except ConnectionClosed:
            return


def with_peer(pairing: InternetPairing, hello: Hello) -> InternetPairing:
    return replace(pairing, peer_device_id=hello.device_id, peer_label=hello.label)
