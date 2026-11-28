"""Infer each track's genre: cached web search -> JEV + DeepSeek -> fused finding in state.db.

One run (:func:`infer_tracks`) for a list of stable_ids:

0. Duplicates are asked ONCE (GENRE-08): the requested tracks are folded into
   duplicate groups (:mod:`apps.genre_infer.groups`), one member is asked, and
   every other requested member shares its result at no cost.
1. Build each track's text: what the library knows (``jev.build_state``), up to
   10 of the artist's other library titles (never their genres), then the web
   search snippets for the frozen query (from ``genre_search_cache`` when the
   query was searched before, else one paid search).
2. If the stored ``odj-fused`` finding was made from the same request digest
   (text + taxonomy + models + prompt version), the track is ``up_to_date`` and
   costs nothing. ``force`` re-asks anyway.
3. Ask JEV and DeepSeek concurrently, fuse (:func:`providers.fuse`) and store
   three findings (``jev``, ``deepseek``, ``odj-fused``) plus JEV's full vector.

Network work runs on a thread pool; every database write happens on the caller's
connection, on the caller's thread, after the calls return.

-Claude
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterable, Mapping

from . import findings, providers
from .pipeline_context import _bind_legacy, _plan
from .pipeline_lock import (
    CROSS_PROCESS_WAIT_S,
    InferenceBusy,
    InferenceLock,
    inference_lock,
)
from .pipeline_selection import (
    attention_infer_ids,
    eligible_ids,
    genre_attention_skip_reason,
    missing_fused_ids,
)
from .pipeline_types import (  # noqa: F401  # re-exported: the public surface callers import from apps.genre_infer.pipeline
    COST_CEILING_USD_PER_1K,
    DEFAULT_WORKERS,
    FAIL_RETAGGED,
    OUTCOME_CANCELLED,
    OUTCOME_DONE,
    OUTCOME_FAILED,
    OUTCOME_SKIPPED,
    OUTCOME_UP_TO_DATE,
    SKIP_GENRE_JOB_ACTIVE,
    SKIP_HAS_CHOSEN_GENRE,
    SKIP_NO_ARTIST_TITLE,
    SKIP_NOT_A_TRACK,
    RunSummary,
    TrackResult,
)
from .pipeline_context import full_state, request_digest, searchable_ids  # noqa: F401
from .pipeline_work import _ask_all, _store_alone, _store_and_settle, required_keys  # noqa: F401

log = logging.getLogger("apps.genre_infer.pipeline")


def infer_tracks(
    conn: sqlite3.Connection,
    stable_ids: Iterable[str],
    *,
    force: bool = False,
    keys: Mapping[str, str] | None = None,
    workers: int = DEFAULT_WORKERS,
    settle: Callable[[TrackResult], bool] | None = None,
) -> RunSummary:
    """Infer and store genres for ``stable_ids``; each group's result is committed as it is stored.

    Duplicates among ``stable_ids`` are asked once (GENRE-08): the first member
    of a group carries the result and its cost, the others get the same outcome
    with ``shared_from`` naming it and no cost.

    ``settle`` (the genre lane's queue settlement) runs inside the SAME write
    transaction as each asked track's findings; when it returns False (the job
    was cancelled meanwhile) that track's findings are rolled back, so a cancel
    can never interleave with the store. It needs an autocommit connection.

    Raises :class:`providers.ProviderUnavailable` before any call when a key is missing.
    """
    keys = dict(keys) if keys is not None else required_keys()
    providers.serper_usd_per_search()  # a malformed price fails here, before anything is paid for
    findings.ensure_schema(conn)
    ids = list(dict.fromkeys(stable_ids))
    with inference_lock(conn):
        _bind_legacy(conn)
        contexts, skipped = _plan(conn, ids)
        asked = _ask_all(conn, contexts, keys, force=force, workers=workers)
        summary = RunSummary([TrackResult(sid, OUTCOME_SKIPPED, reason) for sid, reason in skipped.items()])
        conn.commit()
        for a in asked:
            summary.results.extend(_store_alone(conn, a) if settle is None else _store_and_settle(conn, a, settle))
        # Nothing is left open: a search cached after a cancelled group is written outside its transaction.
        conn.commit()
    per_1k = summary.cost_per_1k_usd
    if per_1k is not None and per_1k > COST_CEILING_USD_PER_1K:
        log.warning("genre inference cost $%.4f per 1k tracks, over the $%.2f ceiling", per_1k, COST_CEILING_USD_PER_1K)
    log.info("genre inference: %s", {k: v for k, v in summary.as_dict().items() if k != "results"})
    return summary


__all__ = [
    "COST_CEILING_USD_PER_1K",
    "CROSS_PROCESS_WAIT_S",
    "FAIL_RETAGGED",
    "OUTCOME_CANCELLED",
    "OUTCOME_DONE",
    "OUTCOME_FAILED",
    "OUTCOME_SKIPPED",
    "OUTCOME_UP_TO_DATE",
    "SKIP_GENRE_JOB_ACTIVE",
    "SKIP_HAS_CHOSEN_GENRE",
    "SKIP_NO_ARTIST_TITLE",
    "InferenceBusy",
    "InferenceLock",
    "RunSummary",
    "TrackResult",
    "attention_infer_ids",
    "eligible_ids",
    "full_state",
    "genre_attention_skip_reason",
    "infer_tracks",
    "inference_lock",
    "missing_fused_ids",
    "request_digest",
    "required_keys",
    "searchable_ids",
]
