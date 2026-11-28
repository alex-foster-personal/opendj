"""``opendj playlist new``, ``rename``, ``move`` and ``delete``: lists and folders in the sidebar.

    opendj playlist new <name> [--folder] [--parent ID]
    opendj playlist rename <playlist_id> <name>
    opendj playlist move <playlist_id> (--parent ID | --root) [--index N]
    opendj playlist delete <playlist_id>

The CLI twin of the sidebar's undoable routes: ``POST /api/v1/playlists``,
``PATCH`` and ``DELETE /api/v1/playlists/{id}``, and ``PUT
/api/v1/playlists/{id}/organization`` for the parent, kind and position. A
new folder or sub-list is the create and then the organization call. Rename
and delete read the list's current ``ETag`` first and send it as
``If-Match``; a 409 answers with a fresh one, which is retried once. A
refusal prints the route's code (``conflict``, ``not_found``,
``library_locked``).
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

VERBS = ("new", "rename", "move", "delete")
USAGE = (
    "usage: opendj playlist new <name> [--folder] [--parent ID]\n"
    "       opendj playlist rename <playlist_id> <name>\n"
    "       opendj playlist move <playlist_id> (--parent ID | --root) [--index N]\n"
    "       opendj playlist delete <playlist_id>"
)
PLAYLISTS_PATH = "/api/v1/playlists"
UNDO_HEADERS = {"X-Undo-Session": "opendj-cli"}
REQUEST_TIMEOUT_S = 60.0


class _Refused(Exception):
    """A route answered a non-2xx; carries the request and the response."""

    def __init__(self, method: str, path: str, response: httpx.Response) -> None:
        super().__init__(f"{method} {path} returned {response.status_code}")
        self.method = method
        self.path = path
        self.response = response


def playlist_path(playlist_id: str) -> str:
    return f"{PLAYLISTS_PATH}/{quote(playlist_id, safe='')}"


def _parser(verb: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"opendj playlist {verb}", usage=USAGE, allow_abbrev=False)
    if verb == "new":
        parser.add_argument("name")
        parser.add_argument("--folder", action="store_true", help="make a folder, not a list")
        parser.add_argument("--parent", metavar="ID")
        return parser
    parser.add_argument("playlist_id")
    if verb == "rename":
        parser.add_argument("name")
    elif verb == "move":
        place = parser.add_mutually_exclusive_group(required=True)
        place.add_argument("--parent", metavar="ID")
        place.add_argument("--root", action="store_true", help="move to the top level")
        parser.add_argument("--index", type=int, metavar="N", help="position among its siblings")
    return parser


def _refusal_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "request_failed"
    if not isinstance(body, dict):
        return "request_failed"
    detail = body.get("detail")
    source = detail if isinstance(detail, dict) else body
    return str(source.get("code") or source.get("error") or "request_failed")


def _checked(client: httpx.Client, method: str, path: str, **kwargs: Any) -> httpx.Response:
    response = client.request(method, path, **kwargs)
    if not response.is_success:
        raise _Refused(method, path, response)
    return response


def _with_etag(client: httpx.Client, method: str, path: str, body: dict[str, Any] | None) -> httpx.Response:
    """``method`` under the list's current etag, retried once with the fresh one a 409 carries."""
    etag = _checked(client, "GET", path).headers.get("ETag", "")
    response = client.request(method, path, json=body, headers={**UNDO_HEADERS, "If-Match": etag})
    fresh = response.headers.get("ETag")
    if response.status_code == 409 and fresh:
        response = client.request(method, path, json=body, headers={**UNDO_HEADERS, "If-Match": fresh})
    if not response.is_success:
        raise _Refused(method, path, response)
    return response


def _organize(client: httpx.Client, playlist_id: str, place: dict[str, Any]) -> dict[str, Any]:
    path = f"{playlist_path(playlist_id)}/organization"
    return _checked(client, "PUT", path, json=place, headers=UNDO_HEADERS).json()


def _new(client: httpx.Client, args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    created = _checked(client, "POST", PLAYLISTS_PATH, json={"name": args.name}, headers=UNDO_HEADERS).json()
    place: dict[str, Any] = {}
    if args.parent is not None:
        place["parent_id"] = args.parent
    if args.folder:
        place["kind"] = "folder"
    if place:
        _organize(client, created["playlist_id"], place)
    return created, f"created {created['name']} ({created['playlist_id']})"


def _apply(client: httpx.Client, verb: str, args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    """One verb against the engine: its answer and the line to print."""
    if verb == "new":
        return _new(client, args)
    path = playlist_path(args.playlist_id)
    if verb == "rename":
        answer = _with_etag(client, "PATCH", path, {"name": args.name}).json()
        return answer, f"renamed {args.playlist_id} to {answer['name']}"
    if verb == "delete":
        _with_etag(client, "DELETE", path, None)
        return {"playlist_id": args.playlist_id, "deleted": True}, f"deleted {args.playlist_id}"
    place: dict[str, Any] = {"parent_id": None if args.root else args.parent}
    if args.index is not None:
        place["sort_index"] = args.index
    return _organize(client, args.playlist_id, place), f"moved {args.playlist_id} to {args.parent or 'the top level'}"


def run(verb: str, rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj playlist new|rename|move|delete``; a malformed call exits 2 with the usage line and sends nothing."""
    try:
        args = _parser(verb).parse_args(list(rest))
    except SystemExit as error:
        return int(error.code or 0)
    try:
        target = resolve_backend_base_url(lock_path=lock)
        with httpx.Client(base_url=target.base_url.rstrip("/"), timeout=REQUEST_TIMEOUT_S) as client:
            answer, line = _apply(client, verb, args)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    except _Refused as refused:
        code = _refusal_code(refused.response)
        message = f"{refused} {code}: {refused.response.text}"
        return _fail(as_json, code, message, EXIT_FAILED)
    print(json.dumps(answer, indent=2, sort_keys=True) if as_json else line)
    return EXIT_CONFIRMED
