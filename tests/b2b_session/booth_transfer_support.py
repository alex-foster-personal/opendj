"""Shared helpers for booth transfer tests (``apps.b2b_session.booth_transfer``).

Split from the former ``test_booth_transfer.py`` monolith (issue #11003). Tests live
in ``test_booth_transfer_*.py`` siblings; the ``lender`` fixture is in
``tests/b2b_session/conftest.py``.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from apps.b2b_session import booth_transfer as bt

LENDER_ID = "0123456789ab"
EPOCH_A = "a" * 16
EPOCH_B = "b" * 16
SID = "owner-track-1"
_RANGE = re.compile(r"^bytes=(\d+)-(\d+)$")


# ---------------------------------------------------------------- a real lender


@dataclass
class Lender:
    """What the fake lender serves and what it saw. Knobs are read per request."""

    files: dict[str, bytes]
    corrupt: bool = False
    #: Close each response after this many body bytes (a broken stream), when set.
    cut_after: int | None = None
    #: Answer 404 until this monotonic time (the lender has not applied the commit yet).
    not_found_until: float = 0.0
    #: Sleep this long per 64 KiB written (a slow link), when set.
    drip_s: float = 0.0
    #: Once this many body bytes have gone out, hold every response until ``release`` is set, then cut it.
    hold_after: int | None = None
    release: threading.Event = field(default_factory=threading.Event)
    requests: list[str] = field(default_factory=list)
    served: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)


def _handler(lender: Lender) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args: Any) -> None:
            return

        def do_GET(self) -> None:
            with lender.lock:
                lender.requests.append(self.path)
            if self.path == "/b2b-pair/hello":
                self._send(200, b'{"v":1}', "application/json")
                return
            match = re.fullmatch(r"/api/v1/b2b/usb/export/tracks/([A-Za-z0-9_-]+)/audio", self.path)
            body = lender.files.get(match.group(1)) if match else None
            if body is None or time.monotonic() < lender.not_found_until:
                self._send(404, b'{"detail":{"code":"VUSB_NOT_SHARED"}}', "application/json")
                return
            if lender.corrupt:
                body = bytes([body[0] ^ 0xFF]) + body[1:]
            wanted = _RANGE.fullmatch(self.headers.get("Range", ""))
            if wanted is None:
                self._send(200, body, "audio/mpeg")
                return
            start, end = int(wanted.group(1)), int(wanted.group(2))
            chunk = body[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
            self.end_headers()
            limit = len(chunk) if lender.cut_after is None else min(len(chunk), lender.cut_after)
            for i in range(0, limit, 65536):
                if lender.hold_after is not None and lender.served >= lender.hold_after:
                    lender.release.wait(timeout=30)
                    limit = i
                    break
                piece = chunk[i : min(limit, i + 65536)]
                self.wfile.write(piece)
                with lender.lock:
                    lender.served += len(piece)
                if lender.drip_s:
                    time.sleep(lender.drip_s)
            if limit < len(chunk):
                self.close_connection = True
                self.connection.shutdown(2)

        def _send(self, status: int, body: bytes, media: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def _audio(size: int, seed: int = 7) -> bytes:
    return (hashlib.sha256(str(seed).encode()).digest() * (size // 32 + 1))[:size]


def _load(seq: int, by: str, deck: int, body: bytes, sid: str = SID) -> dict[str, Any]:
    return {
        "seq": seq,
        "by": by,
        "pid": None,
        "op": {
            "op": "load",
            "deck": deck,
            "track": {
                "sha256": hashlib.sha256(body).hexdigest(),
                "bytes": len(body),
                "title": "T",
                "artist": "A",
                "bpm": 124.0,
                "key": "8A",
                "duration_s": 200.0,
                "owner_track_id": sid,
            },
        },
    }


def _end(seq: int) -> dict[str, Any]:
    return {"seq": seq, "by": "inviter", "pid": None, "op": {"op": "end"}}


def _transfers(tmp_path: Path, base: str, owned: dict[str, str] | None = None, **kw: Any) -> bt.BoothTransfers:
    return bt.BoothTransfers(
        tmp_path,
        peer=lambda: (base, {"Authorization": "Bearer t"}),
        find_owned=lambda sha, _size: (owned or {}).get(sha),
        peer_lender_id=lambda: LENDER_ID,
        probe=False,
        **kw,
    )


def _wait(transfers: bt.BoothTransfers, deck: int, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = transfers.deck_resolution(deck)
        if res is not None and res["state"] in ("ready", "owned", "local", "failed"):
            return res
        time.sleep(0.02)
    raise AssertionError(f"deck {deck} did not settle: {transfers.status()}")


def _booth_files(tmp_path: Path) -> list[Path]:
    root = bt.booth_root(tmp_path)
    return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []


class _RecordingWindow(bt.Pacer):
    """The real window, recording the most bytes ever outstanding."""

    def __init__(self) -> None:
        super().__init__(enabled=True)
        self.window = 300_000
        self.peak = 0

    def acquire(self, nbytes: int, cancel: threading.Event | None = None) -> None:
        super().acquire(nbytes, cancel)
        self.peak = max(self.peak, self.outstanding)
