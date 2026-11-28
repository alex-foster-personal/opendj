"""Bucket selection and pre-write safety checks for relink."""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence

from apps.reconcile import match
from apps.reconcile.relink_types import (
    APPLICABLE_BUCKETS,
    RelinkEntry,
    Rejection,
    _now_iso,
)


def select_entries(
    results: Sequence[match.RowResult],
    *,
    buckets: Iterable[str],
    min_confidence: float,
    limit: int | None = None,
    timestamp: str | None = None,
) -> list[RelinkEntry]:
    """Rows in ``buckets`` whose best candidate clears ``min_confidence``.

    Deterministically ordered by (-confidence, stable_id) so ``--limit`` takes
    the strongest evidence first and a repeat run with the same limit selects
    the same rows.
    """
    wanted = set(buckets)
    unknown = wanted - set(match.ALL_BUCKETS)
    if unknown:
        raise ValueError(f"unknown bucket(s): {sorted(unknown)}")
    forbidden = wanted - APPLICABLE_BUCKETS
    if forbidden:
        raise ValueError(f"bucket(s) {sorted(forbidden)} are never relinkable; allowed: {sorted(APPLICABLE_BUCKETS)}")
    stamp = timestamp or _now_iso()
    picked: list[RelinkEntry] = []
    for res in results:
        if res.bucket not in wanted:
            continue
        best = res.best
        if best is None or best.confidence < min_confidence:
            continue
        if not res.file_path:
            # A NULL/blank recorded path cannot be reversed to anything, so it
            # is not eligible even if a candidate exists. Those rows are
            # bucketed malformed-path anyway; this is belt and braces.
            continue
        picked.append(
            RelinkEntry(
                stable_id=res.stable_id,
                old_path=res.file_path,
                new_path=best.path,
                tier=best.tier,
                confidence=best.confidence,
                timestamp=stamp,
            )
        )
    picked.sort(key=lambda e: (-e.confidence, e.stable_id))
    return picked if limit is None else picked[:limit]


def reject_unsafe(
    entries: Sequence[RelinkEntry], *, all_recorded_paths: Iterable[str]
) -> tuple[list[RelinkEntry], list[Rejection]]:
    """Split ``entries`` into applicable and rejected, re-checking disk truth.

    The classifier's view can be stale by the time we write (a file moved, a
    volume unmounted, another agent relinked a row). These four checks are
    re-run against reality immediately before the log is written:

    1. the new path exists on disk NOW,
    2. the new path differs from the old path (an identical write is not a
       repair, it is noise in the events table),
    3. no OTHER track row already records that exact path -- including rows
       whose path does not currently resolve, which is stricter than the
       classifier's ``linked_paths`` and prevents resurrecting a duplicate,
    4. no two entries in this batch target the same file.
    """
    taken: dict[str, str] = {}
    recorded = set(all_recorded_paths)
    ok: list[RelinkEntry] = []
    rejected: list[Rejection] = []
    for entry in entries:
        if not os.path.exists(entry.new_path):
            rejected.append(
                Rejection(
                    entry.stable_id,
                    entry.new_path,
                    "candidate path no longer exists on disk",
                )
            )
            continue
        if entry.new_path == entry.old_path:
            rejected.append(Rejection(entry.stable_id, entry.new_path, "new path equals old path"))
            continue
        others = recorded - {entry.old_path}
        if entry.new_path in others:
            rejected.append(
                Rejection(
                    entry.stable_id,
                    entry.new_path,
                    "another track row already records this exact path",
                )
            )
            continue
        prior = taken.get(entry.new_path)
        if prior is not None:
            rejected.append(
                Rejection(
                    entry.stable_id,
                    entry.new_path,
                    f"path already claimed in this batch by {prior}",
                )
            )
            continue
        taken[entry.new_path] = entry.stable_id
        ok.append(entry)
    return ok, rejected
