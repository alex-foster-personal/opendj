"""``opendj crashes``: the local crash list (CRASH-16130), ``GET /api/v1/crashes``.

    opendj [--json] crashes [--unseen] [--limit N] [--mark-seen]

``--json`` prints the route's document. Text mode prints one line per crash.
``--mark-seen`` marks the listed crashes as offered, after printing them.

-Claude
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail

USAGE = "usage: opendj crashes [--unseen] [--limit N] [--mark-seen]"
CRASHES_PATH = "/api/v1/crashes"
REQUEST_TIMEOUT_S = 10.0
_REASON_WIDTH = 120


class _ArgvParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(f"{message}; {USAGE}")


def _parser() -> _ArgvParser:
    parser = _ArgvParser(prog="opendj crashes", add_help=False)
    parser.add_argument("--unseen", action="store_true")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--mark-seen", dest="mark_seen", action="store_true")
    return parser


class CrashesRequestFailed(RuntimeError):
    pass


def _request(client: httpx.Client, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    response = client.request(method, url, headers={"Accept": "application/json"}, **kwargs)
    if not response.is_success:
        raise CrashesRequestFailed(f"{method} {url} returned {response.status_code}: {response.text[:500]}")
    body = response.json()
    if not isinstance(body, dict):
        raise CrashesRequestFailed(f"{method} {url} returned a body that is not an object")
    return body


def fetch_crashes(base_url: str, *, unseen: bool, limit: int, mark_seen: bool) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}{CRASHES_PATH}"
    with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
        document = _request(client, "GET", url, params={"unseen": str(unseen).lower(), "limit": limit})
        ids = [c["id"] for c in document["crashes"]]
        if mark_seen and ids:
            document["marked_seen"] = _request(client, "POST", f"{url}/seen", json={"ids": ids})["newly_seen"]
    return document


def _text_line(row: dict[str, Any]) -> str:
    reason = str(row.get("reason", "")).splitlines()[0] if row.get("reason") else ""
    if len(reason) > _REASON_WIDTH:
        reason = reason[: _REASON_WIDTH - 3] + "..."
    build = row.get("build") or {}
    sha = str(build.get("git_sha") or "-")[:10]
    seen = "seen" if row.get("seen") else "NEW"
    return f"{row.get('at')}  {seen:4}  {sha:10}  {row.get('mode') or '-':18}  {row.get('kind')}  {row['id']}  {reason}"


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    try:
        args = _parser().parse_args(list(rest))
        if args.limit < 1:
            raise UsageError(f"--limit must be at least 1; {USAGE}")
        target = resolve_backend_base_url(lock_path=lock)
        document = fetch_crashes(target.base_url, unseen=args.unseen, limit=args.limit, mark_seen=args.mark_seen)
    except UsageError as error:
        return _fail(as_json, "usage", str(error), EXIT_FAILED)
    except EngineNotRunning as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except (CrashesRequestFailed, httpx.HTTPError) as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    if as_json:
        print(json.dumps(document, indent=2, sort_keys=True))
    elif document["crashes"]:
        print(f"{document['unseen_count']} unseen of {document['total']} in {document['path']}")
        print("\n".join(_text_line(row) for row in document["crashes"]))
    else:
        print(f"no crashes recorded ({document['path']})")
    return EXIT_CONFIRMED
