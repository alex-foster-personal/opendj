from __future__ import annotations

import json
import os
from dataclasses import dataclass
import queue
import select
import sys
import termios
import time
import tty
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from capture_decode import decode_message, is_note_release
from capture_model import (
    Decoded,
    CC_WINDOW_S,
    KEY_ACTIONS,
    NOTE_RELEASE_TIMEOUT_S,
    POLL_INTERVAL_S,
    ExpectedControl,
)


@dataclass
class _KeyPoller:
    """Poll one keystroke without blocking the MIDI queue drain."""

    enabled: bool = True

    def poll(self, timeout: float) -> str | None:
        if not self.enabled:
            time.sleep(timeout)
            return None
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if not ready:
            return None
        raw = os.read(sys.stdin.fileno(), 1)
        if not raw:
            # EOF (piped stdin already drained). Stop selecting on it, or the
            # loop spins at 100% CPU.
            self.enabled = False
            return None
        return raw.decode("utf-8", "replace")


@contextmanager
def _cbreak_stdin() -> Any:
    """Single-keypress stdin on a tty; a no-op anywhere else."""
    if not sys.stdin.isatty():
        yield
        return
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


# ------------------------------------------------------------- capture output


def _observed_record(stamp: str, data: Sequence[int], decoded: Decoded) -> dict[str, Any]:
    return {
        "t_utc": stamp,
        "bytes": list(data),
        "status": decoded.status,
        "ch": decoded.channel,
        "code": decoded.code,
        "value": decoded.value,
    }


def _write_capture(path: Path, doc: Mapping[str, Any]) -> None:
    """Write atomically, so a crash mid-walk cannot truncate the record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _prompt_for(control: ExpectedControl, position: int, total: int) -> str:
    deck = f"deck {control.deck}" if control.deck is not None else "no deck"
    shift = ", +SHIFT" if control.shift else ""
    return (
        f"[{position}/{total}] Press: {control.name} ({deck}{shift}) "
        f"expecting {control.kind} ch{control.ch} code {control.code}"
    )


def _drain(events: queue.Queue[tuple[str, tuple[int, ...]]]) -> None:
    while True:
        try:
            events.get_nowait()
        except queue.Empty:
            return


def _ingest_pending(
    control: ExpectedControl,
    events: queue.Queue[tuple[str, tuple[int, ...]]],
    observed: list[dict[str, Any]],
    seen_pairs: set[tuple[int, int]],
) -> bool:
    """Drain the queue into ``observed``; report whether a note release landed.

    The release must not be the step's FIRST message: a button let go during the
    previous prompt would otherwise end this step before it began.
    """
    release_seen = False
    while True:
        try:
            stamp, data = events.get_nowait()
        except queue.Empty:
            return release_seen
        decoded = decode_message(data)
        if decoded is None:
            continue
        if control.kind == "cc":
            # One record per DISTINCT wire pair: a 14-bit control sends its MSB
            # and LSB on two different CC numbers, and both matter.
            pair = (decoded.status, decoded.code)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            observed.append(_observed_record(stamp, data, decoded))
            continue
        first = not observed
        observed.append(_observed_record(stamp, data, decoded))
        if not first and is_note_release(decoded):
            release_seen = True


def _await_control(
    control: ExpectedControl,
    events: queue.Queue[tuple[str, tuple[int, ...]]],
    keys: _KeyPoller,
) -> tuple[str, list[dict[str, Any]]]:
    """Collect one control's traffic. Returns an action plus what was observed.

    Actions: ``captured``, ``skipped``, ``quit``, ``back``.
    """
    observed: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()
    deadline: float | None = None
    window = CC_WINDOW_S if control.kind == "cc" else NOTE_RELEASE_TIMEOUT_S
    while True:
        key = keys.poll(POLL_INTERVAL_S)
        action = KEY_ACTIONS.get(key) if key is not None else None
        if action == "quit":
            return "quit", observed
        if action == "back":
            return "back", observed
        if action == "skip":
            return ("captured" if observed else "skipped"), observed
        released = _ingest_pending(control, events, observed, seen_pairs)
        if observed and deadline is None:
            deadline = time.monotonic() + window
        if released:
            return "captured", observed
        if deadline is not None and time.monotonic() >= deadline:
            return "captured", observed
