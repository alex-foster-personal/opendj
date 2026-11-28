"""``opendj playlist add`` and ``opendj playlist remove``: tracks in and out of a playlist.

    opendj playlist add <playlist_id> <stable_id>... [--at N]
    opendj playlist remove <playlist_id> <item_id>...

The CLI twin of the drag and drop's O(1) primitives,
``POST /api/v1/playlists/{id}/items:add`` and ``.../items:remove``. Each verb
is one call to the running engine; a refusal prints the route's
``detail.code``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail

ADD_VERB = "add"
REMOVE_VERB = "remove"
USAGE = (
    "usage: opendj playlist add <playlist_id> <stable_id>... [--at N]\n"
    "       opendj playlist remove <playlist_id> <item_id>..."
)
REQUEST_TIMEOUT_S = 60.0


def items_path(playlist_id: str, action: str) -> str:
    return f"/api/v1/playlists/{quote(playlist_id, safe='')}/items:{action}"


def _parser(verb: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"opendj playlist {verb}", usage=USAGE, allow_abbrev=False)
    parser.add_argument("playlist_id")
    if verb == ADD_VERB:
        parser.add_argument("stable_ids", nargs="+", metavar="stable_id")
        parser.add_argument("--at", type=int, metavar="N", help="insert at this position (default: the end)")
    else:
        parser.add_argument("item_ids", nargs="+", metavar="item_id")
    return parser


def _refusal_code(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return "request_failed"
    if isinstance(detail, dict):
        return str(detail.get("code") or detail.get("error") or "request_failed")
    return "request_failed"


def _post(path: str, body: dict[str, Any], *, as_json: bool, lock: Path | None) -> dict[str, Any] | int:
    """POST ``body`` to the running engine: its answer, or the CLI exit code of the failure."""
    try:
        target = resolve_backend_base_url(lock_path=lock)
        with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
            response = client.post(f"{target.base_url.rstrip('/')}{path}", json=body)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    if not response.is_success:
        code = _refusal_code(response)
        return _fail(as_json, code, f"POST {path} returned {response.status_code} {code}: {response.text}", EXIT_FAILED)
    return response.json()


def run(verb: str, rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj playlist add|remove``; a malformed call exits 2 with the usage line and sends nothing."""
    try:
        args = _parser(verb).parse_args(list(rest))
    except SystemExit as error:
        return int(error.code or 0)
    if verb == ADD_VERB:
        body: dict[str, Any] = {"stable_ids": args.stable_ids}
        if args.at is not None:
            body["position"] = args.at
    else:
        body = {"item_ids": args.item_ids}
    answer = _post(items_path(args.playlist_id, verb), body, as_json=as_json, lock=lock)
    if isinstance(answer, int):
        return answer
    if as_json:
        print(json.dumps(answer, indent=2, sort_keys=True))
    elif verb == ADD_VERB:
        print(f"added {len(answer['added'])} to {answer['name']} ({answer['playlist_id']})")
        for member in answer["added"]:
            print(f"  {member['item_id']}: {member['stable_id']}")
    else:
        print(
            f"removed {len(args.item_ids)} from {answer['name']} ({answer['playlist_id']}): "
            f"{answer['track_count']} tracks left"
        )
    return EXIT_CONFIRMED
