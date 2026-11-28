"""MCP ingest enrichment tools (ENRICH-09, LIBM-189): batch status, rerun, store cover consent.

Each tool is one call to the running engine's ``/api/v1/ingest/enrichment``
routes, so MCP, HTTP and ``opendj enrichment`` return the same documents. A
non-2xx answer is a tool error carrying the engine's ``code``. The
``ahead_analysis_*`` tools (NATIVE-21) reach the standing analysis drain under
``/api/v1/ahead-analysis`` the way ``apps/webui/ahead_analysis_cli.py`` does.
The ``analysis_backfill_*`` tools (issue #15898) enqueue, watch, cancel and
resume a re-analysis batch under ``/api/v1/analysis/backfill``, with the same
documents ``python -m apps.analysis.queue_cli`` prints.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from apps.opendj_cli.mcp_safety import engine_error_code
from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

ENRICHMENT_PATH = "/api/v1/ingest/enrichment"
SUGGESTIONS_PATH = "/api/v1/artwork/suggestions"
AHEAD_ANALYSIS_PATH = "/api/v1/ahead-analysis"
BACKFILL_PATH = "/api/v1/analysis/backfill"
TIMEOUT_S = 30.0
DECIDE_TIMEOUT_S = 120.0
_READ_ONLY = ToolAnnotations(read_only_hint=True)
_MUTATING = ToolAnnotations(read_only_hint=False, destructive_hint=False)


def register_enrichment_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register the ``ingest_enrichment_*`` tools on ``server``."""

    def call(
        method: str, path: str, json_body: Any = None, *, root: str = ENRICHMENT_PATH, timeout: float = TIMEOUT_S
    ) -> Any:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.request(method, f"{origin.base_url}{root}{path}", json=json_body)
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        body = response.json()
        if not response.is_success:
            detail = body.get("detail") if isinstance(body, dict) else None
            raise tool_error(
                {
                    "error": engine_error_code(detail, response.status_code),
                    "status_code": response.status_code,
                    "detail": detail or body,
                }
            )
        return body

    @server.tool(annotations=_READ_ONLY)
    def ingest_enrichment_status(batch_id: str | None = None) -> dict[str, Any]:
        """What each recent import batch still lacks, lane by lane in priority order.

        Lanes run in ``lane_priority`` order: tags, waveform, beatgrid, key and
        loudness for every track of a batch, then identify (fingerprint lookup
        for untagged rows), artwork and genre (each waits until the prior lanes
        settle). ``warnings`` names any lane that cannot run
        here and where to set what is missing. With ``batch_id``, every
        track's state and reason per lane is included.
        """
        return call("GET", "" if batch_id is None else f"/{quote(batch_id, safe='')}")

    @server.tool(annotations=_MUTATING)
    def ingest_enrichment_rerun(batch_id: str | None = None, playlist_id: str | None = None) -> dict[str, Any]:
        """Enrich one import batch or one playlist again: forget its failures and cover misses, move it to the front.

        Name exactly one of ``batch_id`` or ``playlist_id``.
        """
        return call("POST", "/rerun", {"batch_id": batch_id, "playlist_id": playlist_id})

    @server.tool(annotations=_READ_ONLY)
    def artwork_suggestions_list() -> dict[str, Any]:
        """Covers Deezer or iTunes has for tracks MusicBrainz lacked, waiting on the user's consent.

        Nothing from a store is saved until accepted: their terms do not allow
        caching their content, so only accept covers for tracks the user owns
        and bought on that platform (``note``).
        """
        return call("GET", "", root=SUGGESTIONS_PATH)

    @server.tool(annotations=_MUTATING)
    def artwork_suggestions_decide(
        accept: list[str] | None = None,
        skip: list[str] | None = None,
        accept_all: bool = False,
        skip_all: bool = False,
    ) -> dict[str, Any]:
        """Save (``accept``) or never suggest again (``skip``) store covers, per stable_id or all.

        Only on the user's say-so: they must own the tracks, bought on that store.
        """
        body = {"accept": accept or [], "skip": skip or [], "accept_all": accept_all, "skip_all": skip_all}
        return call("POST", "/decide", body, root=SUGGESTIONS_PATH, timeout=DECIDE_TIMEOUT_S)

    @server.tool(annotations=_READ_ONLY)
    def ahead_analysis_coverage() -> dict[str, Any]:
        """Per-lane coverage of the ahead-of-use analysis drain: how much of the library is analysed ahead of use."""
        return call("GET", "/coverage", root=AHEAD_ANALYSIS_PATH)

    @server.tool(annotations=_MUTATING)
    def ahead_analysis_retry() -> dict[str, Any]:
        """Retry every track the ahead-analysis drain marked failed."""
        return call("POST", "/retry", root=AHEAD_ANALYSIS_PATH)

    @server.tool(annotations=_MUTATING)
    def ahead_analysis_bump(stable_id: str) -> dict[str, Any]:
        """Move one track to the front of the ahead-analysis drain, e.g. before loading it."""
        return call("POST", f"/bump/{quote(stable_id, safe='')}", root=AHEAD_ANALYSIS_PATH)

    @server.tool(annotations=_MUTATING)
    def analysis_backfill_enqueue(
        stable_ids: list[str], lane: str, backend: str, note: str | None = None, drain: bool = False
    ) -> dict[str, Any]:
        """Plan a re-analysis batch of ``stable_ids`` on one ``lane`` with one ``backend`` (``own_<lane>.<producer>``).

        Answers the plan: ``batch_id``, how many were admitted or refused, the
        worker count and band. ``drain`` also starts the runner; without it the
        batch waits for ``queue_cli run``.
        """
        body = {"stable_ids": stable_ids, "lane": lane, "backend": backend, "note": note, "drain": drain}
        return call("POST", "/enqueue", body, root=BACKFILL_PATH)

    @server.tool(annotations=_READ_ONLY)
    def analysis_backfill_progress(batch_id: str) -> dict[str, Any]:
        """One backfill batch's state, counts per item state and per-item progress."""
        return call("GET", f"/progress?{urlencode({'batch_id': batch_id})}", root=BACKFILL_PATH)

    @server.tool(annotations=_READ_ONLY)
    def analysis_backfill_batches(limit: int = 20) -> dict[str, Any]:
        """The most recent backfill batches (``limit`` 1..200), newest first, with their counts."""
        return call("GET", f"/batches?{urlencode({'limit': limit})}", root=BACKFILL_PATH)

    @server.tool(annotations=_MUTATING)
    def analysis_backfill_cancel(batch_id: str) -> dict[str, Any]:
        """Cancel a backfill batch's open items, pending and in flight."""
        return call("POST", "/cancel", {"batch_id": batch_id}, root=BACKFILL_PATH)

    @server.tool(annotations=_MUTATING)
    def analysis_backfill_resume(batch_id: str) -> dict[str, Any]:
        """Put a backfill batch's cancelled and abandoned items back and re-plan from what is left."""
        return call("POST", "/resume", {"batch_id": batch_id}, root=BACKFILL_PATH)


__all__ = ["register_enrichment_tools"]
