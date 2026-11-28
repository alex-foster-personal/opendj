"""Loopback fake Icecast server for STREAM-10349 tests (raw sockets, no mocks)."""

from __future__ import annotations

import base64
import contextlib
import socket
import socketserver
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import parse_qs, urlsplit

Mode = Literal["put", "source_only", "put_close"]


@dataclass
class RecordedRequest:
    verb: str
    path: str
    version: str
    headers: dict[str, str]
    body: bytearray = field(default_factory=bytearray)


class FakeIcecast:
    def __init__(self, mode: Mode = "put", *, password: str = "hackme", auth_ok: bool = True) -> None:
        self.mode = mode
        self.password = password
        self.auth_ok = auth_ok
        self.requests: list[RecordedRequest] = []
        self.metadata_queries: list[dict[str, str]] = []
        self.metadata_raw: list[str] = []
        self._lock = threading.Lock()
        self._active: list[socket.socket] = []
        self._refuse = 0
        fake = self

        class _Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                fake._handle(self.request)

        class _Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = _Server(("127.0.0.1", 0), _Handler)
        self.port: int = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> FakeIcecast:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.drop_active()
        self._server.shutdown()
        self._server.server_close()

    def drop_active(self) -> None:
        with self._lock:
            active, self._active = self._active, []
        for sock in active:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            sock.close()

    def refuse_next(self, count: int) -> None:
        with self._lock:
            self._refuse = count

    def source_requests(self) -> list[RecordedRequest]:
        with self._lock:
            return [r for r in self.requests if r.verb in ("PUT", "SOURCE")]

    def wait_for(self, predicate: Callable[[], bool], timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                raise AssertionError("fake icecast: condition not met in time")
            time.sleep(0.01)

    def _handle(self, sock: socket.socket) -> None:
        buf = b""
        while b"\r\n\r\n" not in buf:
            data = sock.recv(4096)
            if not data:
                return
            buf += data
        head, rest = buf.split(b"\r\n\r\n", 1)
        lines = head.decode("utf-8").split("\r\n")
        verb, path, version = lines[0].split(" ", 2)
        headers = {k.strip().lower(): v.strip() for k, v in (ln.split(":", 1) for ln in lines[1:])}
        req = RecordedRequest(verb, path, version, headers)
        with self._lock:
            self.requests.append(req)
        expected = "Basic " + base64.b64encode(f"source:{self.password}".encode()).decode()
        if not self.auth_ok or headers.get("authorization") != expected:
            sock.sendall(b"HTTP/1.0 401 Unauthorized\r\n\r\n")
            return
        if verb == "GET" and path.startswith("/admin/metadata"):
            query = urlsplit(path).query
            with self._lock:
                self.metadata_raw.append(query)
                self.metadata_queries.append({k: v[0] for k, v in parse_qs(query).items()})
            body = b'<?xml version="1.0"?><iceresponse><return>1</return></iceresponse>'
            sock.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            return
        with self._lock:
            refuse = self._refuse > 0
            self._refuse -= int(refuse)
        if refuse:
            sock.sendall(b"HTTP/1.0 503 Service Unavailable\r\n\r\n")
            return
        if verb == "PUT" and self.mode != "put":
            if self.mode == "source_only":
                sock.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            return
        if verb == "PUT":
            sock.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
        elif verb == "SOURCE":
            sock.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
        else:
            sock.sendall(b"HTTP/1.0 400 Bad Request\r\n\r\n")
            return
        req.body.extend(rest)
        self._read_body(sock, req)

    def _read_body(self, sock: socket.socket, req: RecordedRequest) -> None:
        with self._lock:
            self._active.append(sock)
        while True:
            try:
                data = sock.recv(65536)
            except OSError:
                return
            if not data:
                return
            with self._lock:
                req.body.extend(data)
