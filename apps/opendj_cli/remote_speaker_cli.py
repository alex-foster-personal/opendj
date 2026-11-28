"""``opendj remote speaker``: be a remote speaker, or send MAIN to one.

    opendj remote speaker start [--port N]
    opendj remote speaker stop
    opendj remote speaker status
    opendj remote speaker send <host:port> <code>
    opendj remote speaker unlink
    opendj remote speaker link-status

Each verb is one call to ``/api/v1/performance/remote-speaker`` (issue #15244),
the CLI twin of the PRD's "Be a speaker / Send to speaker" row. A malformed
address or code exits 2 with the usage line and sends nothing; a refusal from
the route exits non-zero with its code and message.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail
from apps.opendj_cli.remote_cli import RemoteRequestFailed, _request
from apps.webui.server.remote_speaker import parse_speaker_address, parse_speaker_code

BASE = "/api/v1/performance/remote-speaker"
USAGE = "usage: opendj remote speaker start [--port N] | stop | status | send <host:port> <code> | unlink | link-status"
EXIT_USAGE = 2

# verb -> (method, path under BASE)
SPEAKER_VERBS: dict[str, tuple[str, str]] = {
    "start": ("POST", "/speaker/start"),
    "stop": ("POST", "/speaker/stop"),
    "status": ("GET", "/speaker"),
    "send": ("POST", "/link"),
    "unlink": ("POST", "/unlink"),
    "link-status": ("GET", "/link"),
}


def _parse(rest: Sequence[str]) -> tuple[str, dict[str, Any] | None]:
    """The verb and its request body; raises ValueError for a malformed line."""
    if not rest or rest[0] not in SPEAKER_VERBS:
        raise ValueError("unknown verb")
    verb, args = rest[0], list(rest[1:])
    if verb == "start":
        if not args:
            return verb, {}
        if len(args) != 2 or args[0] != "--port" or not args[1].isdigit():
            raise ValueError("start takes only --port N")
        return verb, {"port": int(args[1])}
    if verb == "send":
        if len(args) != 2:
            raise ValueError("send takes <host:port> <code>")
        address = parse_speaker_address(args[0])
        return verb, {"address": str(address), "code": parse_speaker_code(args[1])}
    if args:
        raise ValueError(f"{verb} takes no arguments")
    return verb, {} if SPEAKER_VERBS[verb][0] == "POST" else None


def _refusal(error: RemoteRequestFailed) -> tuple[str, str]:
    """The route's ``detail.code`` and message, or ``http_<status>`` and its text."""
    try:
        detail = json.loads(error.detail).get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, dict) and isinstance(detail.get("code"), str):
        return detail["code"], str(detail.get("message") or detail["code"])
    message = detail if isinstance(detail, str) else error.detail
    return f"http_{error.status_code}", str(message)


def text_state(doc: dict[str, Any]) -> str:
    lines = [f"remote-speaker: {doc.get('status', '?')}"]
    lines += [f"{key}: {value}" for key, value in doc.items() if key != "status" and value not in (None, "")]
    return "\n".join(lines)


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    try:
        verb, body = _parse(rest)
    except ValueError as error:
        return _fail(as_json, "usage", f"{error}\n{USAGE}", EXIT_USAGE)
    method, path = SPEAKER_VERBS[verb]
    try:
        target = resolve_backend_base_url(lock_path=lock)
        doc = _request(target.base_url, method, BASE + path, body)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except RemoteRequestFailed as error:
        code, message = _refusal(error)
        return _fail(as_json, code, f"{error.status_code} {code}: {message}", EXIT_FAILED)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    print(json.dumps(doc, indent=2, sort_keys=True) if as_json else text_state(doc))
    return EXIT_CONFIRMED
