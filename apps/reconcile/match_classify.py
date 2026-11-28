"""Per-row bucket assignment for :mod:`apps.reconcile.match`.

:class:`~apps.reconcile.match.RowResult` and :func:`~apps.reconcile.match.classify_rows`
implement the ordered bucket rules documented in the matcher module docstring.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field

from apps.reconcile import match as _match
from apps.reconcile.index_disk import DiskIndex

Bucket = _match.Bucket
Ambiguity = _match.Ambiguity
Tier = _match.Tier
TrackRow = _match.TrackRow
Candidate = _match.Candidate


@dataclass(slots=True)
class RowResult:
    """Classification outcome for exactly one ``tracks`` row."""

    stable_id: str
    file_path: str | None
    bucket: Bucket
    reason: str
    tier: Tier | None = None
    ambiguity: Ambiguity | None = None
    candidates: list[Candidate] = field(default_factory=list)

    @property
    def best(self) -> Candidate | None:
        return self.candidates[0] if self.candidates else None


def _pre_match_bucket(row: TrackRow, mounted: frozenset[str]) -> tuple[Bucket, str] | None:
    """Bucket a row without consulting the disk index, or ``None`` to match.

    Ordered exactly as documented in the matcher module docstring.
    """
    path = row.file_path
    if path and os.path.exists(path):
        return ("present", "recorded path resolves on disk")
    if path is None or not path.strip():
        return ("malformed-path", "file_path is NULL or blank")
    if not path.startswith("/"):
        if _match._STREAMING_SCHEME.match(path):
            scheme = path.split(":", 1)[0].lower()
            return ("streaming", f"streaming URI ({scheme}:), no local file expected")
        return ("malformed-path", "file_path is not absolute")
    if _match._SYNTHETIC_CONTENTS.match(path):
        return (
            "malformed-path",
            "synthetic /contents_<digits>/ prefix (USB export artefact)",
        )
    offline = _match.unmounted_volume_of(path, mounted)
    if offline is not None:
        return (
            "awaiting-volume",
            f"volume '{offline}' is not mounted; presumed intact offline",
        )
    return None


def classify_row(
    row: TrackRow,
    index: DiskIndex,
    mounted: frozenset[str],
    *,
    linked_paths: frozenset[str] = frozenset(),
) -> RowResult:
    """Put ``row`` in exactly one bucket, with candidates where relevant.

    ``linked_paths`` are files that already resolve for some OTHER track row.
    A candidate pointing at one of those is kept in the report but barred from
    auto-apply: repointing a second row at an already-linked file would quietly
    create two rows sharing one file, which is corruption dressed as a repair.
    Measured on the real library: 226 of 420 otherwise-auto candidates hit this.
    """
    pre = _pre_match_bucket(row, mounted)
    if pre is not None and pre[0] != "malformed-path":
        return RowResult(
            stable_id=row.stable_id,
            file_path=row.file_path,
            bucket=pre[0],
            reason=pre[1],
        )

    candidates = _match.find_candidates(row, index) if row.basename else []

    if pre is not None:
        # Malformed rows still get candidates reported (their basename can be
        # perfectly usable) but the bucket keeps them out of the auto plan.
        return RowResult(
            stable_id=row.stable_id,
            file_path=row.file_path,
            bucket="malformed-path",
            reason=pre[1],
            tier=candidates[0].tier if candidates else None,
            candidates=candidates,
        )

    if not candidates:
        return RowResult(
            stable_id=row.stable_id,
            file_path=row.file_path,
            bucket="absent-no-audio",
            reason="no candidate under the indexed roots",
        )

    above = [c for c in candidates if c.auto_applicable]
    if len(above) == 1:
        if above[0].path in linked_paths:
            return RowResult(
                stable_id=row.stable_id,
                file_path=row.file_path,
                bucket="relinkable-ambiguous",
                reason=("sole strong candidate is already the resolving path of another track row"),
                tier=above[0].tier,
                ambiguity="target-already-linked",
                candidates=candidates,
            )
        return RowResult(
            stable_id=row.stable_id,
            file_path=row.file_path,
            bucket="relinkable-auto",
            reason=above[0].reason,
            tier=above[0].tier,
            candidates=candidates,
        )
    ambiguity: Ambiguity = "multiple-above-threshold" if len(above) > 1 else "below-auto-threshold"
    return RowResult(
        stable_id=row.stable_id,
        file_path=row.file_path,
        bucket="relinkable-ambiguous",
        reason=(
            f"{len(above)} candidates at/above {_match.AUTO_APPLY_THRESHOLD}"
            if above
            else f"best candidate scores {candidates[0].confidence} (below {_match.AUTO_APPLY_THRESHOLD})"
        ),
        tier=candidates[0].tier,
        ambiguity=ambiguity,
        candidates=candidates,
    )


def demote_contested_targets(results: list[RowResult]) -> int:
    """Demote auto rows that fight over one file. Returns how many moved.

    Per-row scoring cannot see reverse ambiguity: two different track rows can
    each have exactly one strong candidate and it can be the SAME file (real
    library: 21 files claimed by 46 rows, one file wanted by 4 rows). Applying
    those would fan several rows onto one path, so all contenders go to review.
    """
    claimants: dict[str, list[RowResult]] = {}
    for res in results:
        if res.bucket == "relinkable-auto" and res.best is not None:
            claimants.setdefault(res.best.path, []).append(res)
    moved = 0
    for path, rows in claimants.items():
        if len(rows) < 2:
            continue
        for res in rows:
            res.bucket = "relinkable-ambiguous"
            res.ambiguity = "target-contested"
            res.reason = f"{len(rows)} track rows each score '{path}' as their sole strong candidate"
            moved += 1
    return moved


def classify_rows(
    rows: Sequence[TrackRow], index: DiskIndex, *, mounted: frozenset[str] | None = None
) -> list[RowResult]:
    """Classify every row. Asserts the bucket sum invariant before returning.

    Three passes, because auto-apply safety is not a per-row property:
    1. which recorded paths currently resolve (those files are taken),
    2. per-row tiering/bucketing, barring candidates on taken files,
    3. demote auto rows that contest the same target.
    """
    volumes = _match.mounted_volume_names() if mounted is None else mounted
    linked_paths = frozenset(row.file_path for row in rows if row.file_path and os.path.exists(row.file_path))
    results = [_match.classify_row(row, index, volumes, linked_paths=linked_paths) for row in rows]
    demote_contested_targets(results)
    counts = bucket_counts(results)
    total = sum(counts.values())
    if total != len(rows):
        raise AssertionError(f"bucket counts sum to {total} but {len(rows)} rows were classified")
    return results


def bucket_counts(results: Sequence[RowResult]) -> dict[str, int]:
    """Counts for every bucket in :data:`~apps.reconcile.match.ALL_BUCKETS` (zeros included)."""
    counts = {b: 0 for b in _match.ALL_BUCKETS}
    for res in results:
        if res.bucket not in counts:
            raise AssertionError(f"unknown bucket {res.bucket!r}")
        counts[res.bucket] += 1
    return counts


def tier_counts(results: Sequence[RowResult]) -> dict[str, int]:
    counts: dict[str, int] = {t: 0 for t in _match.TIER_ORDER}
    for res in results:
        if res.tier is not None:
            counts[res.tier] += 1
    return counts
