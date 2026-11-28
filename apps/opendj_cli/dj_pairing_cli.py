"""``opendj dj pairing``: track pairings over the HTTP routes (AutoPlay PRD R-AUTO-2, issue #15303).

    opendj dj pairing list [--from SID] [--to SID]
    opendj dj pairing add <from_sid> <to_sid> [--both-ways] [--notes TEXT]
    opendj dj pairing remove <pairing_id> --etag ETAG

Every verb is one call to ``/api/v1/pairings``, the write path the library row
uses, so a CLI pairing and a UI pairing are the same row. ``add`` makes a loose
``manual`` pairing (no snapshot). ``remove`` sends the ETag as ``If-Match``; a
stale one is the route's refusal. Output is always JSON. A usage error exits 2
and sends nothing.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import quote, urlencode

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.dj_service import DjError
from apps.opendj_cli.origin import (
    EngineIdentityMismatch,
    EngineNotRunning,
    EngineOrigin,
    resolve_verified_origin,
    unreachable,
)

PAIRINGS_PATH = "/api/v1/pairings"
TIMEOUT_S = 10.0
EXIT_USAGE = 2


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _parser() -> _Parser:
    parser = _Parser(prog="opendj dj pairing", description="track pairings, through the same routes as the library")
    actions = parser.add_subparsers(dest="action", required=True, parser_class=_Parser)
    listing = actions.add_parser("list", help="list pairings, optionally from or to one track")
    listing.add_argument("--from", dest="from_id", help="outgoing track stable_id")
    listing.add_argument("--to", dest="to_id", help="incoming track stable_id")
    add = actions.add_parser("add", help="add a loose manual pairing")
    add.add_argument("from_id", help="outgoing track stable_id")
    add.add_argument("to_id", help="incoming track stable_id")
    add.add_argument("--both-ways", action="store_true", help="pair both directions (<->)")
    add.add_argument("--notes", help="free text")
    remove = actions.add_parser("remove", help="remove a pairing; needs its ETag")
    remove.add_argument("pairing_id")
    remove.add_argument("--etag", required=True, help="the pairing's ETag, sent as If-Match")
    for action in (listing, add, remove):
        action.add_argument("--json", action="store_true", help="accepted; output is always JSON")
    return parser


@dataclass
class DjPairingService:
    origin: EngineOrigin
    #: Tests hand a transport here.
    transport: httpx.BaseTransport | None = None

    def send(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        url = f"{self.origin.base_url}{path}"
        try:
            with httpx.Client(timeout=TIMEOUT_S, trust_env=False, transport=self.transport) as client:
                response = client.request(
                    method, url, json=None if body is None else dict(body), headers=dict(headers or {})
                )
        except httpx.TransportError as error:
            raise unreachable(self.origin, error) from error
        if response.is_success:
            return {"removed": True} if response.status_code == 204 else response.json()
        try:
            detail = response.json()
        except ValueError:
            detail = {}
        code = detail.get("error") if isinstance(detail, dict) else None
        raise DjError(
            code if isinstance(code, str) else "upstream_error",
            f"{method} {path} -> {response.status_code}: {response.text[:300]}",
            path=path,
            status_code=response.status_code,
        )


def _call(rest: Sequence[str]) -> Callable[[DjPairingService], Any]:
    args = _parser().parse_args(list(rest))
    if args.action == "list":
        filters = {"from_stable_id": args.from_id, "to_stable_id": args.to_id}
        query = urlencode({name: value for name, value in filters.items() if value is not None})
        path = f"{PAIRINGS_PATH}?{query}" if query else PAIRINGS_PATH
        return lambda service: service.send("GET", path)
    if args.action == "add":
        body: dict[str, Any] = {
            "from_stable_id": args.from_id,
            "to_stable_id": args.to_id,
            "direction": "<->" if args.both_ways else "->",
            "source": "manual",
        }
        if args.notes is not None:
            body["notes"] = args.notes
        return lambda service: service.send("POST", PAIRINGS_PATH, body=body)
    path = f"{PAIRINGS_PATH}/{quote(args.pairing_id, safe='')}"
    return lambda service: service.send("DELETE", path, headers={"If-Match": args.etag})


def _emit(document: Any) -> None:
    print(json.dumps(document, indent=2, sort_keys=True))


def run(
    rest: Sequence[str],
    *,
    lock: Path | None,
    service_factory: Callable[[Path | None], DjPairingService] | None = None,
) -> int:
    """Run one ``opendj dj pairing`` call; ``service_factory`` is the tests' seam."""
    try:
        call = _call(rest)
    except _UsageError as error:
        _emit({"error": "usage", "message": str(error)})
        return EXIT_USAGE
    try:
        service = (
            service_factory(lock)
            if service_factory is not None
            else DjPairingService(origin=resolve_verified_origin(lock))
        )
        document = call(service)
    except EngineIdentityMismatch as error:
        _emit({"error": "engine_identity_mismatch", "message": str(error)})
        return EXIT_NO_ENGINE
    except EngineNotRunning as error:
        _emit({"error": "engine_not_running", "message": str(error)})
        return EXIT_NO_ENGINE
    except DjError as error:
        _emit(error.document())
        return EXIT_FAILED
    _emit(document)
    return EXIT_CONFIRMED
