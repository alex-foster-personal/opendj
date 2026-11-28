"""``opendj dj reorder`` and ``opendj dj score-order``: PLAY IT on the command line (issue #15708).

    opendj dj reorder <playlist_id> [--dry-run | --apply]
    opendj dj score-order <playlist_id> --order a,b,c

``reorder`` posts ``/api/v1/play-it/<id>/solve`` and prints the solve as the
route returned it (proposed order, per-edge costs); a dry run is the default and
writes nothing. ``--apply`` maps the proposed tracks to their memberships and
posts ``/api/v1/playlists/<id>/items:save-order`` once, with the solve's ETag as
``If-Match``, so a playlist changed since the solve answers 412: that is reported
as ``stale_solve``, never retried. ``score-order`` posts ``{order}`` to
``/api/v1/play-it/<id>/score``. Output is always JSON. A usage error exits 2 and
sends nothing.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import quote

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.dj_service import DjError
from apps.opendj_cli.mcp_play_it_tools import _membership_order
from apps.opendj_cli.origin import (
    EngineIdentityMismatch,
    EngineNotRunning,
    EngineOrigin,
    resolve_verified_origin,
    unreachable,
)
from apps.opendj_cli.playlist_cli import PLAYLISTS_PATH

PLAY_IT_PATH = "/api/v1/play-it"
TIMEOUT_S = 30.0
EXIT_USAGE = 2
STALE_SOLVE_STATUS = 412


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _reorder_parser() -> _Parser:
    parser = _Parser(prog="opendj dj reorder", description="preview or apply a PLAY IT reorder of a playlist")
    parser.add_argument("playlist_id")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print the proposed order and edge costs (default)")
    mode.add_argument("--apply", action="store_true", help="save the proposed order under the solve's ETag")
    parser.add_argument("--json", action="store_true", help="accepted; output is always JSON")
    return parser


def _score_parser() -> _Parser:
    parser = _Parser(prog="opendj dj score-order", description="score a track order through PLAY IT")
    parser.add_argument("playlist_id")
    parser.add_argument("--order", required=True, help="comma-separated track stable_ids")
    parser.add_argument("--json", action="store_true", help="accepted; output is always JSON")
    return parser


@dataclass(frozen=True)
class _Answer:
    document: Any
    headers: httpx.Headers


@dataclass
class DjPlayItService:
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
    ) -> _Answer:
        url = f"{self.origin.base_url}{path}"
        try:
            with httpx.Client(timeout=TIMEOUT_S, trust_env=False, transport=self.transport) as client:
                response = client.request(
                    method, url, json=None if body is None else dict(body), headers=dict(headers or {})
                )
        except httpx.TransportError as error:
            raise unreachable(self.origin, error) from error
        if response.is_success:
            document = response.json()
            if not isinstance(document, dict):
                raise DjError("invalid_play_it_response", f"{method} {path} answered a non-object", path=path)
            return _Answer(document, response.headers)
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


# ----- verbs -----


def _reorder(service: DjPlayItService, playlist_id: str, *, apply: bool) -> dict[str, Any]:
    encoded = quote(playlist_id, safe="")
    solve = service.send("POST", f"{PLAY_IT_PATH}/{encoded}/solve", body={}).document
    if not apply:
        return solve
    etag, order = solve.get("etag"), solve.get("proposed_order")
    if not isinstance(etag, str) or not etag:
        raise DjError("invalid_play_it_response", "Solve must provide a non-empty etag before applying")
    if not isinstance(order, list) or any(not isinstance(sid, str) or not sid for sid in order):
        raise DjError("invalid_play_it_response", "Solve must provide proposed_order as non-empty stable ids")
    playlist_path = f"{PLAYLISTS_PATH}/{encoded}"
    detail = service.send("GET", playlist_path).document
    try:
        item_ids = _membership_order(order, detail)
    except (TypeError, ValueError) as error:
        raise DjError("invalid_play_it_response", str(error)) from error
    saved = service.send(
        "POST", f"{playlist_path}/items:save-order", body={"item_ids": item_ids}, headers={"If-Match": etag}
    )
    new_etag = saved.headers.get("ETag")
    if not new_etag:
        raise DjError("invalid_play_it_response", "save-order answered without an ETag header")
    return {"applied": True, "etag": new_etag, "saved": saved.document, "solve": solve}


def _score(service: DjPlayItService, playlist_id: str, order: list[str]) -> dict[str, Any]:
    path = f"{PLAY_IT_PATH}/{quote(playlist_id, safe='')}/score"
    return service.send("POST", path, body={"order": order}).document


def _reorder_call(rest: Sequence[str]) -> Callable[[DjPlayItService], dict[str, Any]]:
    args = _reorder_parser().parse_args(list(rest))
    return lambda service: _reorder(service, args.playlist_id, apply=args.apply)


def _score_call(rest: Sequence[str]) -> Callable[[DjPlayItService], dict[str, Any]]:
    args = _score_parser().parse_args(list(rest))
    order = [sid.strip() for sid in args.order.split(",")]
    if not order or any(not sid for sid in order):
        raise _UsageError("--order needs comma-separated stable ids")
    return lambda service: _score(service, args.playlist_id, order)


# ----- runner -----


def _emit(document: Any) -> None:
    print(json.dumps(document, indent=2, sort_keys=True))


def _run(
    build_call: Callable[[Sequence[str]], Callable[[DjPlayItService], dict[str, Any]]],
    rest: Sequence[str],
    lock: Path | None,
    service_factory: Callable[[Path | None], DjPlayItService] | None,
) -> int:
    try:
        call = build_call(rest)
    except _UsageError as error:
        _emit({"error": "usage", "message": str(error)})
        return EXIT_USAGE
    try:
        service = (
            service_factory(lock)
            if service_factory is not None
            else DjPlayItService(origin=resolve_verified_origin(lock))
        )
        document = call(service)
    except EngineIdentityMismatch as error:
        _emit({"error": "engine_identity_mismatch", "message": str(error)})
        return EXIT_NO_ENGINE
    except EngineNotRunning as error:
        _emit({"error": "engine_not_running", "message": str(error)})
        return EXIT_NO_ENGINE
    except DjError as error:
        if error.fields.get("status_code") == STALE_SOLVE_STATUS:
            _emit(
                {
                    "error": "stale_solve",
                    "message": "the playlist changed since the solve; run opendj dj reorder again",
                    "status_code": STALE_SOLVE_STATUS,
                    "detail": error.document(),
                }
            )
        else:
            _emit(error.document())
        return EXIT_FAILED
    _emit(document)
    return EXIT_CONFIRMED


def run_reorder(
    rest: Sequence[str],
    *,
    lock: Path | None,
    service_factory: Callable[[Path | None], DjPlayItService] | None = None,
) -> int:
    """Run one ``opendj dj reorder`` call; ``service_factory`` is the tests' seam."""
    return _run(_reorder_call, rest, lock, service_factory)


def run_score_order(
    rest: Sequence[str],
    *,
    lock: Path | None,
    service_factory: Callable[[Path | None], DjPlayItService] | None = None,
) -> int:
    """Run one ``opendj dj score-order`` call; ``service_factory`` is the tests' seam."""
    return _run(_score_call, rest, lock, service_factory)
