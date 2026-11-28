"""``opendj notes``: the Set notes pad and its notes, the twin of every pad action in the UI (SETNOTE-16252).

    opendj notes pad                       what the pad shows (GET /api/v1/set-notes-pad)
    opendj notes show [SCOPE]              open the pad, on SCOPE when given
    opendj notes hide                      close the pad
    opendj notes toggle                    open the pad when closed, close it when open (the right Option tap)
    opendj notes size W H                  resize the pad (at least 220 x 160)
    opendj notes move X Y                  move the pad
    opendj notes get [SCOPE]               a note's markdown (the shown scope by default)
    opendj notes put SCOPE (--file PATH | --text TEXT)
                                           replace a note's markdown, keeping its pad size and place
    opendj notes link STABLE_ID [--stem STEM]
                                           the track link to write into a note

SCOPE is ``scratch``, ``playlist:<id>`` or ``playlist_set:<int>``.

A track link is the note chip of ADR-0134: ``[[track:STABLE_ID|Artist - Title]]``,
or ``[[stem:STABLE_ID:STEM|label]]`` to load with stems. It is keyed by the
stable id, so it survives a rename; the label is only what the chip reads.
In the pad, hover + 1-4 loads it onto that deck and Cmd/Ctrl-click onto deck 1
(while the performance page is open); elsewhere a click opens the track.
``link`` builds it from the library's current artist and title and refuses an
id the library does not have. ``put`` reads
the note's rev first and sends it as ``base_rev``; a 409 means someone saved in
between and the verb fails rather than overwrite them.

Requirements (mini-PRD):

- ✔︎ Each pad verb is one PUT /api/v1/set-notes-pad with ``source: agent``,
  so the open window applies it; bad numbers are refused before any request.
- ✔︎ ``put`` keeps the note's x/y/w/h and visible, creates an unsaved scope at
  base_rev 0, and exits non-zero on a 409 or any refusal.
- ✔︎ ``toggle`` (SETNOTE-17115) reads the pad, then PUTs the opposite ``open``;
  it refuses, sending nothing, while the window has not reported the pad
  (``reported_by_ui`` false), because then the engine does not know which way to flip.

Acceptance tests (tests/opendj_cli/test_notes_cli_mcp.py):

- [if] ``notes size 500 400`` runs [then] the pad PUT carries w 500, h 400, source agent, else ⛔️
- [if] ``notes put playlist:42 --text X`` runs on a saved note at rev 3 [then] the PUT carries base_rev 3 and the stored geometry, else ⛔️
- [if] ``notes size 10 10`` runs [then] exit 1 and nothing is sent, else ⛔️
- [if] ``notes toggle`` runs on an open, reported pad [then] one PUT carries open false, else ⛔️
- [if] ``notes toggle`` runs before the window reported [then] exit 1 and no PUT is sent, else ⛔️

-Claude
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail

PAD_PATH = "/api/v1/set-notes-pad"
NOTES_PATH = "/api/v1/set-notes"
MIN_PAD_W = 220
MIN_PAD_H = 160
REQUEST_TIMEOUT_S = 15.0
TRACKS_PATH = "/api/v1/tracks"
#: The note chip's own id and stem grammar (set-notes editor/schema.ts STABLE_ID).
STABLE_ID_RE = re.compile(r"[^\s:|\[\]()\\]+")
STEM_RE = re.compile(r"[a-z]+")
USAGE = (
    "usage: opendj notes pad | show [SCOPE] | hide | toggle | size W H | move X Y | get [SCOPE]"
    " | put SCOPE (--file PATH | --text TEXT) | link STABLE_ID [--stem STEM]"
)


class EngineRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# ----- request shapes (pure) -------------------------------------------------


def _ints(values: Sequence[str], names: tuple[str, str]) -> tuple[int, int]:
    try:
        a, b = (int(v) for v in values)
    except ValueError as error:
        raise ValueError(f"{names[0]} and {names[1]} must be whole numbers, got {' '.join(values)!r}") from error
    return a, b


def pad_request(args: Sequence[str]) -> dict[str, Any] | None:
    """The pad PUT body for a pad verb, None for ``pad`` (a GET); ValueError on bad usage."""
    verb, rest = args[0], list(args[1:])
    if verb == "pad" and not rest:
        return None
    if verb == "show" and len(rest) <= 1:
        return {"open": True, "source": "agent", **({"scope": rest[0]} if rest else {})}
    if verb == "hide" and not rest:
        return {"open": False, "source": "agent"}
    if verb == "size" and len(rest) == 2:
        w, h = _ints(rest, ("W", "H"))
        if w < MIN_PAD_W or h < MIN_PAD_H:
            raise ValueError(f"the pad is at least {MIN_PAD_W} x {MIN_PAD_H}, got {w} x {h}")
        return {"w": w, "h": h, "source": "agent"}
    if verb == "move" and len(rest) == 2:
        x, y = _ints(rest, ("X", "Y"))
        return {"x": x, "y": y, "source": "agent"}
    raise ValueError(USAGE)


def put_body_text(rest: Sequence[str]) -> tuple[str, str]:
    """(scope, markdown) for ``put SCOPE --file PATH | --text TEXT``; ValueError on bad usage."""
    if len(rest) != 3 or rest[1] not in ("--file", "--text"):
        raise ValueError(USAGE)
    scope, flag, value = rest
    return scope, Path(value).read_text(encoding="utf-8") if flag == "--file" else value


# ----- engine calls -----------------------------------------------------------


def _request(method: str, path: str, body: Any = None, *, lock: Path | None) -> httpx.Response:
    base = resolve_backend_base_url(lock_path=lock).base_url.rstrip("/")
    with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
        return client.request(method, f"{base}{path}", json=body)


def _ok(response: httpx.Response, method: str, path: str) -> Any:
    if response.is_success:
        return response.json()
    try:
        detail = response.json().get("detail")
    except (json.JSONDecodeError, AttributeError):
        detail = None
    code = (
        str(detail.get("error") or detail.get("code") or "request_failed")
        if isinstance(detail, dict)
        else "request_failed"
    )
    raise EngineRefused(code, f"{method} {path} returned {response.status_code}: {detail or response.text}")


def note_path(scope: str) -> str:
    return f"{NOTES_PATH}/{quote(scope, safe=':')}"


def read_note(scope: str, *, lock: Path | None) -> dict[str, Any] | None:
    response = _request("GET", note_path(scope), lock=lock)
    return None if response.status_code == 404 else _ok(response, "GET", note_path(scope))


def write_note(scope: str, body_md: str, *, lock: Path | None) -> dict[str, Any]:
    """Replace ``scope``'s markdown at its current rev, keeping geometry and visible."""
    current = read_note(scope, lock=lock) or {"x": None, "y": None, "w": None, "h": None, "visible": False, "rev": 0}
    payload = {k: current[k] for k in ("x", "y", "w", "h", "visible")} | {
        "body_md": body_md,
        "base_rev": current["rev"],
    }
    return _ok(_request("PUT", note_path(scope), payload, lock=lock), "PUT", note_path(scope))


def pad_call(body: dict[str, Any] | None, *, lock: Path | None) -> dict[str, Any]:
    """GET the pad when ``body`` is None, else PUT it; answers what the pad shows."""
    method = "GET" if body is None else "PUT"
    return _ok(_request(method, PAD_PATH, body, lock=lock), method, PAD_PATH)


def toggle_pad(*, lock: Path | None) -> dict[str, Any]:
    """Flip the pad's ``open``, like a right Option tap; refuses while the window has not reported the pad."""
    pad = pad_call(None, lock=lock)
    if pad.get("reported_by_ui") is not True:
        raise EngineRefused(
            "pad_not_reported",
            "the window has not reported the pad yet, so open or closed is unknown; use notes show or notes hide",
        )
    return pad_call({"open": not pad["open"], "source": "agent"}, lock=lock)


def track_link(stable_id: str, *, stem: str | None = None, lock: Path | None) -> dict[str, str]:
    """The note chip for ``stable_id`` labelled with the library's artist and title; refuses an unknown id."""
    if not STABLE_ID_RE.fullmatch(stable_id):
        raise ValueError(f"not a stable id: {stable_id!r}")
    if stem is not None and not STEM_RE.fullmatch(stem):
        raise ValueError(f"a stem is lower-case letters (vocals, drums, bass, other), got {stem!r}")
    path = f"{TRACKS_PATH}/{quote(stable_id, safe='')}"
    response = _request("GET", path, lock=lock)
    if response.status_code == 404:
        raise EngineRefused("unknown_track", f"no track {stable_id} in this library")
    track = _ok(response, "GET", path)
    label = " - ".join(str(part) for part in (track.get("artist"), track.get("title")) if part) or stable_id
    label = re.sub(r"[\]\n]", " ", label)
    target = f"stem:{stable_id}:{stem}" if stem else f"track:{stable_id}"
    return {"link": f"[[{target}|{label}]]", "stable_id": stable_id, "label": label}


def _link_args(rest: Sequence[str]) -> tuple[str, str | None]:
    if len(rest) == 1:
        return rest[0], None
    if len(rest) == 3 and rest[1] == "--stem":
        return rest[0], rest[2]
    raise ValueError(USAGE)


def _shown_scope(lock: Path | None) -> str:
    return str(pad_call(None, lock=lock)["scope"])


def _run_verb(args: Sequence[str], lock: Path | None) -> Any:
    verb = args[0]
    if verb in ("pad", "show", "hide", "size", "move"):
        return pad_call(pad_request(args), lock=lock)
    if verb == "toggle" and len(args) == 1:
        return toggle_pad(lock=lock)
    if verb == "get" and len(args) <= 2:
        scope = args[1] if len(args) == 2 else _shown_scope(lock)
        note = read_note(scope, lock=lock)
        if note is None:
            raise EngineRefused("not_found", f"no note saved for {scope}")
        return note
    if verb == "put":
        scope, text = put_body_text(args[1:])
        return write_note(scope, text, lock=lock)
    if verb == "link":
        stable_id, stem = _link_args(args[1:])
        return track_link(stable_id, stem=stem, lock=lock)
    raise ValueError(USAGE)


def _text(verb: str, payload: dict[str, Any]) -> str:
    if verb == "link":
        return str(payload["link"])
    if verb == "get":
        return str(payload["body_md"])
    if verb == "put":
        return f"saved {payload['scope']} at rev {payload['rev']}"
    size = f"{payload['w']}x{payload['h']}" if payload.get("w") else "default size"
    return f"pad {'open' if payload['open'] else 'closed'} on {payload['scope']}, {size}"


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    if not rest:
        return _fail(as_json, "usage", USAGE, EXIT_FAILED)
    try:
        payload = _run_verb(rest, lock)
    except (ValueError, OSError) as error:
        return _fail(as_json, "usage", str(error), EXIT_FAILED)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    except EngineRefused as error:
        return _fail(as_json, error.code, str(error), EXIT_FAILED)
    print(json.dumps(payload, indent=2, sort_keys=True) if as_json else _text(rest[0], payload))
    return EXIT_CONFIRMED
