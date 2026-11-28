"""Icecast / Shoutcast source client over the encoder's bytes (STREAM-10349, issues #15199, #15200)."""

from __future__ import annotations

import base64
import contextlib
import http.client
import logging
import select
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from apps.stream.icecast_backoff import (
    DEFAULT_MAX_QUEUED_BYTES,
    INITIAL_BACKOFF_S,
    MAX_BACKOFF_S,
    BoundedByteQueue,
    next_backoff,
)
from apps.stream.icecast_config import PASSWORD_PLACEHOLDER, IcecastConfig, config_fingerprint
from apps.stream.icecast_meta import metadata_mode_for_format, metadata_request_path, song_text

log = logging.getLogger(__name__)

STABLE_RESET_S = 10.0
CONNECT_TIMEOUT_S = 5.0
RESPONSE_TIMEOUT_S = 5.0
MAX_HEADER_BYTES = 16 * 1024
USER_AGENT = "open-dj-stream/1"

Verb = Literal["PUT", "SOURCE"]
State = Literal["idle", "connecting", "connected", "backoff", "auth_failed", "stopped"]


class StreamError(RuntimeError):
    """The server refused or dropped the source connection."""


class ProtocolError(StreamError):
    """The server answered with something that is not an HTTP or ICY status line."""


class AuthFailed(StreamError):
    """The server answered 401."""


class FallbackToSource(StreamError):
    """PUT is unsupported here; retry with SOURCE."""


def basic_auth_value(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode("ascii")


def build_source_request(config: IcecastConfig, verb: Verb) -> bytes:
    version = "HTTP/1.1" if verb == "PUT" else "HTTP/1.0"
    headers = [
        f"{verb} {config.mount} {version}",
        f"Host: {config.host}:{config.port}",
        f"Authorization: {basic_auth_value(config.user, config.password)}",
        f"User-Agent: {USER_AGENT}",
        f"Content-Type: {config.content_type}",
        f"ice-name: {config.name}",
        f"ice-description: {config.description}",
        f"ice-genre: {config.genre}",
        f"ice-public: {'1' if config.public else '0'}",
        f"ice-bitrate: {config.bitrate}",
        f"ice-audio-info: bitrate={config.bitrate}",
    ]
    if verb == "PUT":
        headers.append("Expect: 100-continue")
    return ("\r\n".join(headers) + "\r\n\r\n").encode("utf-8")


def parse_status_code(line: bytes) -> int:
    parts = line.split(None, 2)
    if len(parts) < 2 or parts[0] not in (b"HTTP/1.0", b"HTTP/1.1", b"ICY") or not parts[1].isdigit():
        raise ProtocolError("unrecognised status line")
    return int(parts[1])


def scrub(text: str, config: IcecastConfig) -> str:
    secret = basic_auth_value(config.user, config.password).removeprefix("Basic ")
    for needle in (secret, config.password):
        if needle:
            text = text.replace(needle, PASSWORD_PLACEHOLDER)
    return text


@dataclass(frozen=True)
class StreamStatus:
    state: State
    connected: bool
    protocol: Literal["put", "source"] | None
    fallbacks: int
    bytes_sent: int
    bytes_dropped: int
    queued_bytes: int
    reconnects: int
    last_error: str | None
    metadata_mode: Literal["updinfo", "in_band"]
    metadata_updates: int
    last_song: str | None
    last_metadata_error: str | None
    next_retry_s: float | None
    config: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class IcecastClient:
    def __init__(
        self,
        config: IcecastConfig,
        *,
        sleep: Callable[[float], None] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        connect: Callable[[tuple[str, int], float], socket.socket] = socket.create_connection,
    ) -> None:
        self._config = config
        self._stop = threading.Event()
        self._config_changed = threading.Event()
        self._sleep = sleep if sleep is not None else self._stop.wait
        self._monotonic = monotonic
        self._connect = connect
        self._lock = threading.RLock()
        self._queue = BoundedByteQueue()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self._verb: Verb = "PUT"
        self._state: State = "idle"
        self._connected = False
        self._fallbacks = 0
        self._bytes_sent = 0
        self._bytes_dropped = 0
        self._reconnects = 0
        self._last_error: str | None = None
        self._metadata_updates = 0
        self._last_song: str | None = None
        self._last_metadata_error: str | None = None
        self._next_retry_s: float | None = None
        self._last_generation: int | None = None
        self._current_song: str | None = None
        self._pending_song: str | None = None
        self._reconnect_now = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self._thread is not None:
            raise StreamError("client already started")
        self._thread = threading.Thread(target=self._run, name="opendj-stream-icecast", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._config_changed.set()
        self._close_socket()
        self._queue.wake()
        if self._thread is not None:
            self._thread.join(timeout)
        with self._lock:
            self._connected = False
            self._state = "stopped"
            self._bytes_dropped += self._queue.clear()

    def feed(self, chunk: bytes) -> None:
        with self._lock:
            if not self._connected:
                self._bytes_dropped += len(chunk)
                return
            self._bytes_dropped += self._queue.put(chunk)

    def on_now_playing(self, generation: int, artist: str, title: str, hidden: bool) -> None:
        with self._lock:
            if generation == self._last_generation:
                return
            self._last_generation = generation
            if self._config.has_inband_metadata:
                return
            self._current_song = self._pending_song = song_text(artist, title, hidden=hidden)
        self._queue.wake()

    def update_config(self, config: IcecastConfig) -> None:
        with self._lock:
            if config_fingerprint(config) == config_fingerprint(self._config):
                return
            self._config = config
            self._verb = "PUT"
            self._reconnect_now = True
            if self._state == "auth_failed":
                self._state = "connecting"
                self._last_error = None
        self._config_changed.set()
        self._close_socket()
        self._queue.wake()

    def status(self) -> StreamStatus:
        with self._lock:
            return StreamStatus(
                state=self._state,
                connected=self._connected,
                protocol=None if self._state == "idle" else ("put" if self._verb == "PUT" else "source"),
                fallbacks=self._fallbacks,
                bytes_sent=self._bytes_sent,
                bytes_dropped=self._bytes_dropped,
                queued_bytes=self._queue.size,
                reconnects=self._reconnects,
                last_error=self._last_error,
                metadata_mode=metadata_mode_for_format(self._config.format),
                metadata_updates=self._metadata_updates,
                last_song=self._last_song,
                last_metadata_error=self._last_metadata_error,
                next_retry_s=self._next_retry_s,
                config=self._config.public_dict(),
            )

    def _run(self) -> None:
        backoff: float | None = None
        while not self._stop.is_set():
            with self._lock:
                parked = self._state == "auth_failed"
                if parked:
                    self._config_changed.clear()
            if parked:
                self._config_changed.wait()
                continue
            with self._lock:
                self._state = "connecting"
                self._next_retry_s = None
                self._reconnect_now = False
            up_since: float | None = None
            try:
                sock = self._open_source()
                up_since = self._monotonic()
                self._pump(sock)
            except AuthFailed:
                self._close_socket()
                with self._lock:
                    self._connected = False
                    self._state = "auth_failed"
                    self._last_error = "auth_failed"
                    self._bytes_dropped += self._queue.clear()
                log.warning("stream source rejected credentials (401); waiting for a config change")
                continue
            except (OSError, StreamError) as exc:
                self._close_socket()
                if self._stop.is_set():
                    break
                with self._lock:
                    config = self._config
                    self._connected = False
                    self._last_error = scrub(f"{type(exc).__name__}: {exc}", config)
                    self._bytes_dropped += self._queue.clear()
                    skip_backoff = self._reconnect_now
                log.warning("stream source connection lost: %s", self._last_error)
                if skip_backoff:
                    continue
                if up_since is not None and self._monotonic() - up_since >= STABLE_RESET_S:
                    backoff = None
                backoff = next_backoff(backoff)
                with self._lock:
                    self._state = "backoff"
                    self._next_retry_s = backoff
                self._sleep(backoff)
                with self._lock:
                    self._reconnects += 1

    def _open_source(self) -> socket.socket:
        try:
            return self._handshake()
        except FallbackToSource:
            with self._lock:
                self._fallbacks += 1
                self._verb = "SOURCE"
            log.info("stream server refused PUT; falling back to SOURCE")
            return self._handshake()

    def _handshake(self) -> socket.socket:
        with self._lock:
            config, verb = self._config, self._verb
        sock = self._connect((config.host, config.port), CONNECT_TIMEOUT_S)
        with self._lock:
            self._sock = sock
        sock.settimeout(RESPONSE_TIMEOUT_S)
        sock.sendall(build_source_request(config, verb))
        try:
            head = _read_head(sock)
        except (ConnectionResetError, BrokenPipeError):
            head = b""
        if not head:
            if verb == "PUT":
                raise FallbackToSource("closed before 100 Continue")
            raise StreamError("server closed the connection before answering")
        code = parse_status_code(head.split(b"\r\n", 1)[0])
        if code == 401:
            raise AuthFailed("http 401")
        if verb == "PUT" and code == 405:
            raise FallbackToSource("http 405")
        if code not in (100, 200):
            raise StreamError(f"http {code}")
        sock.settimeout(None)
        with self._lock:
            self._connected = True
            self._state = "connected"
            self._last_error = None
            self._pending_song = self._current_song
        return sock

    def _pump(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            with self._lock:
                song, self._pending_song = self._pending_song, None
                if self._reconnect_now:
                    raise StreamError("config changed")
            if song is not None:
                self._send_metadata(song)
            readable, _, _ = select.select([sock], [], [], 0)
            if readable and not sock.recv(4096):
                raise StreamError("server closed the connection")
            chunk = self._queue.get(timeout=0.05)
            if chunk is None:
                continue
            sock.sendall(chunk)
            with self._lock:
                self._bytes_sent += len(chunk)

    def _send_metadata(self, song: str) -> None:
        with self._lock:
            config = self._config
        conn = http.client.HTTPConnection(config.host, config.port, timeout=RESPONSE_TIMEOUT_S)
        try:
            conn.request(
                "GET",
                metadata_request_path(config.mount, song),
                headers={
                    "Authorization": basic_auth_value(config.user, config.password),
                    "User-Agent": USER_AGENT,
                },
            )
            resp = conn.getresponse()
            resp.read()
            error = None if resp.status == 200 else f"http {resp.status}"
        except (OSError, http.client.HTTPException) as exc:
            error = scrub(f"{type(exc).__name__}: {exc}", config)
        finally:
            conn.close()
        with self._lock:
            self._last_metadata_error = error
            if error is None:
                self._metadata_updates += 1
                self._last_song = song
        if error is not None:
            log.warning("stream metadata update failed: %s", error)

    def _close_socket(self) -> None:
        with self._lock:
            sock, self._sock = self._sock, None
        if sock is None:
            return
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
        sock.close()


def _read_head(sock: socket.socket) -> bytes:
    buf = b""
    while b"\r\n\r\n" not in buf:
        data = sock.recv(4096)
        if not data:
            return buf
        buf += data
        if len(buf) > MAX_HEADER_BYTES:
            raise ProtocolError("response header too large")
    return buf.split(b"\r\n\r\n", 1)[0]


# Re-export for tests that import MAX_QUEUED_BYTES from the legacy module path.
MAX_QUEUED_BYTES = DEFAULT_MAX_QUEUED_BYTES

__all__ = [
    "INITIAL_BACKOFF_S",
    "MAX_BACKOFF_S",
    "MAX_QUEUED_BYTES",
    "AuthFailed",
    "BoundedByteQueue",
    "FallbackToSource",
    "IcecastClient",
    "ProtocolError",
    "StreamError",
    "StreamStatus",
    "build_source_request",
    "next_backoff",
    "parse_status_code",
]
