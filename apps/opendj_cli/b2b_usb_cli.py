"""``opendj b2b_usb``: VUSB-08 agent parity for the virtual USB (private-path-redacted).

    opendj b2b_usb shares                 GET    /api/v1/b2b/usb/shares          (Lend to peer list)
    opendj b2b_usb share <playlist_id>    PUT    /api/v1/b2b/usb/shares/{id}     (Lend)
    opendj b2b_usb unshare <playlist_id>  DELETE /api/v1/b2b/usb/shares/{id}     (Stop)
    opendj b2b_usb peer                   GET    /api/v1/b2b/usb/volumes         (the Peer row)
    opendj b2b_usb library                GET    /api/v1/b2b/usb/volumes/{id}/library (open the peer stick)
    opendj b2b_usb fetch <track_id>       POST   /api/v1/b2b/usb/tracks/{id}/fetch    (pre-cache)
    opendj b2b_usb cache [--clear]        GET|DELETE /api/v1/b2b/usb/cache

Prints exactly one JSON document on stdout: the answer, or on failure an ``error`` object
(with the engine's ``answer`` when there is one); the human line goes to stderr. Exits
non-zero on any HTTP failure, and ``peer`` / ``library`` exit non-zero naming the reason
when no peer stick is available (never a silent empty list).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from apps.opendj_cli import EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, exit_for_status, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning

BASE = "/api/v1/b2b/usb"
#: Metadata verbs (shares, peer, library, cache).
REQUEST_TIMEOUT_S = 120.0
#: ``fetch`` copies a whole file: outlast the engine's own transfer deadline
#: (``peer_usb_cache.DOWNLOAD_DEADLINE_S``, 300 s) so the CLI never gives up first.
FETCH_TIMEOUT_S = 360.0
USAGE = (
    "b2b_usb shares | share <playlist_id> | unshare <playlist_id> | peer | library | fetch <track_id> | cache [--clear]"
)


def _fail(code: str, message: str, exit_code: int, answer: Any = None) -> int:
    """Print the one stdout JSON document for a failure; ``answer`` is the engine's body."""
    doc: dict[str, Any] = {"error": {"code": code, "message": message}, "exit_code": exit_code}
    if answer is not None:
        doc["answer"] = answer
    print(json.dumps(doc, indent=2, sort_keys=True))
    print(f"opendj: {message}", file=sys.stderr)
    return exit_code


class NotJsonAnswer(Exception):
    """A 2xx answer that is not JSON: the route broke its contract."""


def _request(method: str, path: str, lock: Path | None, timeout: float = REQUEST_TIMEOUT_S) -> tuple[int, Any]:
    target = resolve_backend_base_url(lock_path=lock)
    with httpx.Client(timeout=timeout) as client:
        response = client.request(method, f"{target.base_url.rstrip('/')}{path}")
    try:
        return response.status_code, response.json()
    except json.JSONDecodeError as exc:
        if response.status_code < 300:
            raise NotJsonAnswer(
                f"{method} {path} answered {response.status_code} with a non-JSON body: {response.text[:300]!r}"
            ) from exc
        return response.status_code, {"raw": response.text}


def _route(rest: Sequence[str]) -> tuple[str, str] | None:
    """``(method, path)`` for every one-request subcommand; None for usage errors."""
    match list(rest):
        case ["shares"]:
            return "GET", f"{BASE}/shares"
        case ["share", playlist_id]:
            return "PUT", f"{BASE}/shares/{quote(playlist_id, safe='')}"
        case ["unshare", playlist_id]:
            return "DELETE", f"{BASE}/shares/{quote(playlist_id, safe='')}"
        case ["peer"]:
            return "GET", f"{BASE}/volumes"
        case ["fetch", track_id]:
            return "POST", f"{BASE}/tracks/{quote(track_id, safe='')}/fetch"
        case ["cache"]:
            return "GET", f"{BASE}/cache"
        case ["cache", "--clear"]:
            return "DELETE", f"{BASE}/cache"
        case _:
            return None


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    del as_json  # always JSON: this verb is for agents
    try:
        if list(rest) == ["library"]:
            status, volumes = _request("GET", f"{BASE}/volumes", lock)
            if status >= 300:
                print(json.dumps(volumes, indent=2, sort_keys=True))
                return exit_for_status(status)
            if not volumes.get("volumes"):
                return _fail(
                    str(volumes.get("reason")), f"no peer stick: {volumes.get('message')}", EXIT_FAILED, volumes
                )
            volume_id = quote(volumes["volumes"][0]["id"], safe="")
            status, payload = _request("GET", f"{BASE}/volumes/{volume_id}/library", lock)
        else:
            route = _route(rest)
            if route is None:
                return _fail("usage", f"usage: opendj {USAGE}", EXIT_FAILED)
            status, payload = _request(
                *route, lock, FETCH_TIMEOUT_S if list(rest)[:1] == ["fetch"] else REQUEST_TIMEOUT_S
            )
    except (UsageError, EngineNotRunning) as error:
        return _fail("engine_not_running", str(error), EXIT_NO_ENGINE)
    except httpx.HTTPError as error:
        return _fail("request_failed", str(error), EXIT_FAILED)
    except NotJsonAnswer as error:
        return _fail("not_json", str(error), EXIT_FAILED)
    if status < 300 and list(rest) == ["peer"] and not payload.get("volumes"):
        return _fail(str(payload["reason"]), f"no peer stick: {payload.get('message')}", EXIT_FAILED, payload)
    print(json.dumps(payload, indent=2, sort_keys=True))
    return exit_for_status(status)
