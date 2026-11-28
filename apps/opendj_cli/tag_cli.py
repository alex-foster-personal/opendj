"""``opendj tag``: My Tags from the terminal (list, create, add or remove on tracks).

    opendj tag list
    opendj tag create <name> [--type T]
    opendj tag add <tag> <stable_id>...
    opendj tag remove <tag> <stable_id>...
    opendj tag rename <tag> <new> [--merge]
    opendj tag retype <tag> <type>
    opendj tag delete <tag>
    opendj tag suggest [<q>] [--type T] [--track ID]...

Each verb is one call to the undoable routes the tag popover and tag manager
use: ``GET /api/v1/mytags/catalog``, ``POST /api/v1/mytags``,
``POST /api/v1/mytags/assignments``, ``PATCH`` and ``DELETE
/api/v1/mytags/{name}`` and ``GET /api/v1/mytags/suggest``. Writes carry the
``opendj-cli`` undo session. Not ``opendj taglist``, which is the Tag List prep
list.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail

USAGE = (
    "usage: opendj tag list\n"
    "       opendj tag create <name> [--type T]\n"
    "       opendj tag add <tag> <stable_id>...\n"
    "       opendj tag remove <tag> <stable_id>...\n"
    "       opendj tag rename <tag> <new> [--merge]\n"
    "       opendj tag retype <tag> <type>\n"
    "       opendj tag delete <tag>\n"
    "       opendj tag suggest [<q>] [--type T] [--track ID]..."
)
CATALOG_PATH = "/api/v1/mytags/catalog"
CREATE_PATH = "/api/v1/mytags"
ASSIGN_PATH = "/api/v1/mytags/assignments"
SUGGEST_PATH = "/api/v1/mytags/suggest"
UNDO_SESSION = "opendj-cli"
REQUEST_TIMEOUT_S = 30.0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opendj tag", usage=USAGE, allow_abbrev=False)
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("list")
    create = verbs.add_parser("create")
    create.add_argument("name")
    create.add_argument("--type")
    for name in ("add", "remove"):
        change = verbs.add_parser(name)
        change.add_argument("tag")
        change.add_argument("stable_ids", nargs="+", metavar="stable_id")
    rename = verbs.add_parser("rename")
    rename.add_argument("tag")
    rename.add_argument("new")
    rename.add_argument("--merge", action="store_true")
    retype = verbs.add_parser("retype")
    retype.add_argument("tag")
    retype.add_argument("type")
    delete = verbs.add_parser("delete")
    delete.add_argument("tag")
    suggest = verbs.add_parser("suggest")
    suggest.add_argument("q", nargs="?")
    suggest.add_argument("--type")
    suggest.add_argument("--track", action="append", default=[], dest="tracks")
    return parser


def _tag_path(name: str) -> str:
    return f"{CREATE_PATH}/{quote(name, safe='')}"


def _suggest_path(args: argparse.Namespace) -> str:
    query: list[tuple[str, str]] = []
    if args.q is not None:
        query.append(("q", args.q))
    if args.type is not None:
        query.append(("type", args.type))
    query.extend(("track_id", track) for track in args.tracks)
    return f"{SUGGEST_PATH}?{urlencode(query)}" if query else SUGGEST_PATH


def request_for(args: argparse.Namespace) -> tuple[str, str, dict[str, Any] | None]:
    """(method, path, body) for one parsed ``opendj tag`` call."""
    if args.verb == "list":
        return "GET", CATALOG_PATH, None
    if args.verb == "create":
        body: dict[str, Any] = {"name": args.name}
        if args.type is not None:
            body["type"] = args.type
        return "POST", CREATE_PATH, body
    if args.verb == "rename":
        return "PATCH", _tag_path(args.tag), {"name": args.new, "merge": args.merge}
    if args.verb == "retype":
        return "PATCH", _tag_path(args.tag), {"type": args.type}
    if args.verb == "delete":
        return "DELETE", _tag_path(args.tag), None
    if args.verb == "suggest":
        return "GET", _suggest_path(args), None
    added = [args.tag] if args.verb == "add" else []
    removed = [args.tag] if args.verb == "remove" else []
    return "POST", ASSIGN_PATH, {"stable_ids": args.stable_ids, "add": added, "remove": removed}


def _refusal(as_json: bool, response: httpx.Response, method: str, path: str) -> int:
    try:
        detail = response.json().get("detail")
    except (json.JSONDecodeError, AttributeError):
        detail = None
    if isinstance(detail, dict) and (detail.get("error") or detail.get("code")):
        code = str(detail.get("error") or detail.get("code"))
        return _fail(as_json, code, f"{code}: {detail.get('message', '')}", EXIT_FAILED)
    return _fail(
        as_json, "request_failed", f"{method} {path} returned {response.status_code}: {response.text}", EXIT_FAILED
    )


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    try:
        args = _parser().parse_args(list(rest))
    except SystemExit as error:
        return int(error.code or 0)
    method, path, body = request_for(args)
    headers = {} if method == "GET" else {"X-Undo-Session": UNDO_SESSION}
    try:
        target = resolve_backend_base_url(lock_path=lock)
        with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
            response = client.request(method, f"{target.base_url.rstrip('/')}{path}", json=body, headers=headers)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    if not response.is_success:
        return _refusal(as_json, response, method, path)
    payload = response.json()
    if args.verb in ("list", "suggest"):
        tags = payload["tags" if args.verb == "list" else "suggestions"]
        if as_json:
            print(json.dumps(tags, indent=2, sort_keys=True))
        else:
            for tag in tags:
                print(f"{tag['name']}  ({tag['type']}, {tag['track_count']} tracks)")
        return EXIT_CONFIRMED
    print(
        json.dumps(payload, indent=2, sort_keys=True) if as_json else f"{args.verb}: ok (undo {payload.get('undo_id')})"
    )
    return EXIT_CONFIRMED
