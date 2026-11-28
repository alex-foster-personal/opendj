"""LEDBAT-style receive window pacing and door round-trip probing."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from time import perf_counter
from typing import Any

import httpx

from .booth_transfer_config import CFG
from .peer_usb import PeerUsbError


class Pacer:
    """The delay-based window shared by every range stream of every booth transfer.

    Streams ``acquire(n)`` before requesting ``n`` bytes and ``release`` them as they arrive,
    so bytes requested-but-not-received never exceed ``window``. ``on_rtt`` feeds door round
    trips (ms) and moves the window. Disabled, it still records round trips (the instrument),
    and ``BoothTransfers`` does not gate on it at all (one request per range)."""

    def __init__(self, *, enabled: bool, clock: Callable[[], float] = time.monotonic) -> None:
        self.enabled = enabled
        self._clock = clock
        self._cond = threading.Condition()
        self.window = CFG.WINDOW_START_BYTES
        self.outstanding = 0
        self._peak = 0
        self._minutes: dict[int, float] = {}
        self._recent: deque[float] = deque(maxlen=CFG.DELAY_FILTER)
        self._arrivals: deque[tuple[float, int]] = deque()
        self._active = 0
        self.samples = 0
        self.cuts = 0
        self.last_rtt_ms: float | None = None
        self.qdelay_ms: float | None = None

    # -- round trips and the controller

    def base_rtt_ms(self) -> float | None:
        with self._cond:
            return min(self._minutes.values()) if self._minutes else None

    def on_rtt(self, rtt_ms: float) -> None:
        if not (math.isfinite(rtt_ms) and rtt_ms >= 0):
            raise ValueError(f"a round trip must be a finite non-negative ms value, got {rtt_ms!r}")
        now = self._clock()
        with self._cond:
            minute = int(now // 60)
            self._minutes[minute] = min(self._minutes.get(minute, rtt_ms), rtt_ms)
            for old in [m for m in self._minutes if m <= minute - CFG.BASE_HISTORY_MIN]:
                del self._minutes[old]
            self._recent.append(rtt_ms)
            self.samples += 1
            self.last_rtt_ms = rtt_ms
            base = min(self._minutes.values())
            self.qdelay_ms = min(self._recent) - base
            used, self._peak = self._peak, self.outstanding
            if not (self.enabled and self._active and len(self._recent) == CFG.DELAY_FILTER):
                return
            if self.qdelay_ms > CFG.TARGET_QDELAY_MS:
                over = min(1.0, (self.qdelay_ms - CFG.TARGET_QDELAY_MS) / CFG.TARGET_QDELAY_MS)
                self.cuts += 1
                self.window = max(CFG.WINDOW_MIN_BYTES, round(self.window * (1 - CFG.DECREASE_GAIN * over)))
                return
            if used >= CFG.VALIDATION_SHARE * self.window and self.qdelay_ms < CFG.TARGET_QDELAY_MS:
                under = (CFG.TARGET_QDELAY_MS - self.qdelay_ms) / CFG.TARGET_QDELAY_MS
                self.window = round(min(CFG.WINDOW_MAX_BYTES, self.window * (1 + CFG.INCREASE_GAIN * under)))
                self._cond.notify_all()

    def begin(self) -> None:
        with self._cond:
            self._active += 1

    def end(self) -> None:
        with self._cond:
            if self._active <= 0:
                raise RuntimeError("Pacer.end without a begin")
            self._active -= 1

    @property
    def active(self) -> bool:
        return self._active > 0

    def _delivered_bps_locked(self, now: float) -> float:
        while self._arrivals and self._arrivals[0][0] < now - CFG.DELIVERY_WINDOW_S:
            self._arrivals.popleft()
        return sum(n for _t, n in self._arrivals) / CFG.DELIVERY_WINDOW_S

    # -- the window (peer_usb_cache.RangeWindow)

    def chunk_bytes(self, streams: int) -> int:
        """Bytes one range request asks for: the window split across the streams."""
        return max(CFG.CHUNK_MIN_BYTES, min(CFG.CHUNK_MAX_BYTES, self.window // max(1, streams)))

    def acquire(self, nbytes: int, cancel: threading.Event | None = None) -> None:
        """Block until ``nbytes`` more may be requested (always at once when nothing is
        outstanding, so a grant larger than the window never deadlocks)."""
        with self._cond:
            while self.outstanding and self.outstanding + nbytes > self.window:
                if cancel is not None and cancel.is_set():
                    raise PeerUsbError(
                        "VUSB_PEER_UNREACHABLE", "the transfer was cancelled while waiting for the window"
                    )
                self._cond.wait(CFG.WAIT_SLICE_S)
            self.outstanding += nbytes
            self._peak = max(self._peak, self.outstanding)

    def release(self, nbytes: int) -> None:
        """``nbytes`` of a grant arrived (or never will): room for the next request."""
        with self._cond:
            if nbytes > self.outstanding:
                raise RuntimeError(f"release of {nbytes} bytes with only {self.outstanding} outstanding")
            self.outstanding -= nbytes
            self._arrivals.append((self._clock(), nbytes))
            self._cond.notify_all()

    def status(self) -> dict[str, Any]:
        base = self.base_rtt_ms()
        if not self.enabled:
            mode = "off"
        elif base is None:
            mode = "unmeasured (no door round trip yet): held at the start window"
        else:
            mode = "delay-based window"
        with self._cond:
            delivered = self._delivered_bps_locked(self._clock())
        return {
            "enabled": self.enabled,
            "mode": mode,
            "window_bytes": self.window if self.enabled else None,
            "outstanding_bytes": self.outstanding,
            "delivered_bytes_per_s": round(delivered),
            "target_qdelay_ms": CFG.TARGET_QDELAY_MS,
            "base_rtt_ms": None if base is None else round(base, 2),
            "last_rtt_ms": None if self.last_rtt_ms is None else round(self.last_rtt_ms, 2),
            "qdelay_ms": None if self.qdelay_ms is None else round(self.qdelay_ms, 2),
            "samples": self.samples,
            "cuts": self.cuts,
            "active": self.active,
        }


class RttProbe:
    """Door round trips at ``PROBE_ACTIVE_HZ`` while a transfer runs, ``PROBE_IDLE_HZ`` otherwise
    (the idle samples are what make the base round trip a no-transfer one). One keep-alive
    connection, as a control lane holds one."""

    def __init__(self, pacer: Pacer, peer: Callable[[], tuple[str, dict[str, str]]]) -> None:
        self._pacer = pacer
        self._peer = peer
        self._stop = threading.Event()
        self.errors = 0
        self.last_error: str | None = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="booth-rtt-probe")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=CFG.PROBE_TIMEOUT_S + 1)

    def _run(self) -> None:
        with httpx.Client(timeout=CFG.PROBE_TIMEOUT_S) as client:
            while not self._stop.is_set():
                started = perf_counter()
                try:
                    base, _headers = self._peer()
                    client.get(f"{base}{CFG.PROBE_PATH}").raise_for_status()
                    self._pacer.on_rtt((perf_counter() - started) * 1000.0)
                except (httpx.HTTPError, PeerUsbError) as exc:
                    self.errors += 1
                    self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                hz = CFG.PROBE_ACTIVE_HZ if self._pacer.active else CFG.PROBE_IDLE_HZ
                self._stop.wait(max(0.0, 1.0 / hz - (perf_counter() - started)))
