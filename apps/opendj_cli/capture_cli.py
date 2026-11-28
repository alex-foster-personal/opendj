"""``opendj capture still|frames``: save what the Open DJ window shows.

The engine orders the desktop shell (``POST /api/v1/shell/capture``); the
Electron main process captures its own window with ``capturePage()`` and
writes the PNGs, so no debugging port or macOS screen capture is needed and
it works on the installed, signed app. This verb waits for the result.

``still --out PATH [--scale N]`` writes one PNG. ``frames --out-dir DIR
--seconds N --fps N [--scale N]`` writes ``frame-00001.png`` ... plus
``frames.json`` (each frame's time and the achieved fps) into a new or empty
directory; turning them into a clip is ffmpeg's job, outside the app.

Paths are made absolute against the current directory and must lie inside
the home folder (the shell checks again, with symlinks resolved).

Requirements (mini-PRD):

- ✔︎ A relative path is resolved against the current directory before it is
  sent; a path outside home, a still not ending in .png, a missing flag or a
  bad number is refused with exit 1 and nothing is sent.
- ✔︎ The verb waits until the shell answers and exits 0 with the capture
  record, or 3 with the shell's reason; 2 when no app is running.

Acceptance tests (tests/opendj_cli/test_capture_cli.py):

- [if] ``capture still --out shots/a.png`` runs from a folder in home [then]
  the request carries that folder's absolute shots/a.png, else ⛔️
- [if] ``--out /etc/a.png`` or ``--fps 0`` is given [then] exit 1 before any
  request, else ⛔️
"""

from __future__ import annotations

import json
import math
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.origin import EngineNotRunning, resolve_origin
from apps.opendj_cli.refusal import fail as _fail

CAPTURE_PATH = "/api/v1/shell/capture"
EXIT_CAPTURED = 0
EXIT_USAGE = 1
EXIT_NO_ENGINE = 2
EXIT_NOT_CAPTURED = 3
STILL_TIMEOUT_S = 30.0
#: Frames wait their own length plus this for encoding and writing.
FRAMES_TIMEOUT_MARGIN_S = 90.0
POLL_S = 0.25
_USAGE = (
    "usage: opendj capture still --out PATH.png [--scale N] | "
    "opendj capture frames --out-dir DIR --seconds N --fps N [--scale N]"
)


class CaptureUsageError(ValueError):
    """The invocation is refused before anything is sent."""


@dataclass(frozen=True)
class CaptureRequest:
    body: dict[str, Any]
    timeout_s: float


# ----- argument handling ------------------------------------------------------
def _flags(tokens: Sequence[str], allowed: set[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    position = 0
    while position < len(tokens):
        flag = tokens[position]
        if flag not in allowed:
            raise CaptureUsageError(f"capture: unexpected argument {flag!r}; {_USAGE}")
        if position + 1 >= len(tokens):
            raise CaptureUsageError(f"capture: {flag} needs a value")
        values[flag] = tokens[position + 1]
        position += 2
    return values


def _number(raw: str, flag: str) -> float:
    try:
        value = float(raw)
    except ValueError:
        raise CaptureUsageError(f"capture: {flag} expects a number, got {raw!r}") from None
    if not math.isfinite(value):
        raise CaptureUsageError(f"capture: {flag} expects a finite number, got {raw!r}")
    return value


def _scale(values: dict[str, str]) -> float | None:
    if "--scale" not in values:
        return None
    scale = _number(values["--scale"], "--scale")
    if not 0.25 <= scale <= 4:
        raise CaptureUsageError(f"capture: --scale must be between 0.25 and 4, got {scale:g}")
    return scale


def resolve_inside_home(raw: str, *, cwd: Path, home: Path) -> Path:
    """``raw`` made absolute against ``cwd``; refused when it is not inside ``home``."""
    path = Path(os.path.normpath(cwd / Path(raw).expanduser()))
    real_home = home.resolve()
    if path in (real_home, home) or not (path.is_relative_to(home) or path.is_relative_to(real_home)):
        raise CaptureUsageError(f"capture: refusing to write outside the home folder {home}: {path}")
    return path


def parse_capture(tokens: Sequence[str], *, cwd: Path, home: Path) -> CaptureRequest:
    """The request body and wait for ``tokens``; raises :class:`CaptureUsageError`."""
    if not tokens:
        raise CaptureUsageError(_USAGE)
    mode, *rest = tokens
    if mode == "still":
        values = _flags(rest, {"--out", "--scale"})
        if "--out" not in values:
            raise CaptureUsageError("capture still: --out PATH.png is required")
        out = resolve_inside_home(values["--out"], cwd=cwd, home=home)
        if out.suffix.lower() != ".png":
            raise CaptureUsageError(f"capture still: --out must end in .png, got {out}")
        return CaptureRequest({"mode": "still", "out_path": str(out), "scale": _scale(values)}, STILL_TIMEOUT_S)
    if mode == "frames":
        values = _flags(rest, {"--out-dir", "--seconds", "--fps", "--scale"})
        missing = [flag for flag in ("--out-dir", "--seconds", "--fps") if flag not in values]
        if missing:
            raise CaptureUsageError(f"capture frames: {', '.join(missing)} required")
        seconds = _number(values["--seconds"], "--seconds")
        if not 0 < seconds <= 120:
            raise CaptureUsageError(f"capture frames: --seconds must be more than 0 and at most 120, got {seconds:g}")
        fps = _number(values["--fps"], "--fps")
        if not (fps.is_integer() and 1 <= fps <= 30):
            raise CaptureUsageError(f"capture frames: --fps must be a whole number from 1 to 30, got {fps:g}")
        out_dir = resolve_inside_home(values["--out-dir"], cwd=cwd, home=home)
        body = {"mode": "frames", "out_dir": str(out_dir), "seconds": seconds, "fps": int(fps), "scale": _scale(values)}
        return CaptureRequest(body, seconds + FRAMES_TIMEOUT_MARGIN_S)
    raise CaptureUsageError(f"capture: unknown mode {mode!r}; {_USAGE}")


# ----- engine round trip --------------------------------------------------------
def capture_via_engine(
    base_url: str,
    request: CaptureRequest,
    *,
    client: httpx.Client,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """POST the capture, then poll its status until the shell answers or the wait ends."""
    accepted = client.post(f"{base_url}{CAPTURE_PATH}", json=request.body, timeout=10)
    if accepted.status_code != 202:
        return {
            "state": "failed",
            "outcome": "refused",
            "error": f"engine answered {accepted.status_code}: {accepted.text}",
        }
    command_id = accepted.json()["command_id"]
    deadline = time.monotonic() + request.timeout_s
    while True:
        status = client.get(f"{base_url}{CAPTURE_PATH}/{command_id}", timeout=10)
        status.raise_for_status()
        current: dict[str, Any] = status.json()
        if current["state"] in {"succeeded", "failed"}:
            return current
        if time.monotonic() >= deadline:
            return {
                **current,
                "state": "failed",
                "outcome": "refused",
                "error": f"no capture result within {request.timeout_s:g} s (command {command_id} is {current['state']})",
            }
        sleep(POLL_S)


def _print_result(result: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    record = result.get("capture") or {}
    if record.get("mode") == "still":
        print(f"captured {record['path']} ({record['width']}x{record['height']}, scale {record['scale']})")
    else:
        print(
            f"captured {record['frames']} frames into {record['dir']} ({record['width']}x{record['height']}, "
            f"{record['fps_achieved']} fps achieved of {record['fps_requested']}); manifest {record['manifest']}"
        )


def run(tokens: Sequence[str], *, as_json: bool, lock: Path | None = None) -> int:
    """Dispatch ``opendj capture still|frames``."""
    try:
        request = parse_capture(tokens, cwd=Path.cwd(), home=Path.home())
    except CaptureUsageError as error:
        return _fail(as_json, "usage", str(error), EXIT_USAGE)
    try:
        origin = resolve_origin(lock)
    except EngineNotRunning as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    with httpx.Client() as client:
        result = capture_via_engine(origin.base_url, request, client=client)
    if result.get("state") != "succeeded":
        return _fail(as_json, "not_captured", str(result.get("error")), EXIT_NOT_CAPTURED)
    _print_result(result, as_json=as_json)
    return EXIT_CAPTURED


__all__ = ["CaptureRequest", "CaptureUsageError", "capture_via_engine", "parse_capture", "resolve_inside_home", "run"]
