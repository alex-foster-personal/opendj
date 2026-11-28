"""Rating diff computation for Phase 2 cautious sync (SYNC-06).

Given a :class:`apps.sync.matcher.MatchResult` we emit a list of
:class:`RatingDiff` records describing the proposed write for each
matched pair. This layer is **pure**: no DB access, no FS mutation.

Direction policy (Phase 2 cautious; Phase 4 will revisit):

======  =======  =========  ===========
   RB    djay      Dir      Action
======  =======  =========  ===========
   0       0      nop       skip
  >0       0      rb->djay  write djay = rb
   0      >0      djay->rb  SKIP (Phase 4)
  >0      >0 eq   nop       skip
  >0      >0 ne   policy    see below
======  =======  =========  ===========

Both rated, values differ: :func:`apps.sync.conflict.resolve_conflict`
with ``prefer`` (``rb`` | ``djay`` | ``newest``) and ``newest_window_days``
(``window_days``). Same scalar rules as Phase 4 metadata sync (see
``private-path-redacted`` "Conflict policy").

Rated tracks with no matched pair (``rb_only`` / ``djay_only``) get a
``direction == "unmatched"`` no-write row so the report accounts for
every rated track that is intentionally not written (SYNC-12985).

Only ``direction == "rb->djay"`` records carry a non-None
``new_djay_rating`` and are eligible for a live write.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from apps.sync.conflict import DEFAULT_WINDOW_DAYS, resolve_conflict
from apps.sync.matcher import MatchedPair, MatchResult


@dataclass(slots=True)
class RatingDiff:
    """Proposed (or reported) rating delta for one matched pair."""

    djay_uuid: str
    rb_id: str
    rb_rating: int
    djay_rating: int
    direction: str  # "rb->djay" | "djay->rb" | "conflict" | "nop" | "unmatched"
    new_djay_rating: int | None
    new_rb_rating: int | None
    rationale: str
    rb_modified_at: datetime | None = None
    djay_modified_at: datetime | None = None


def _modified_at(track: Any) -> datetime | None:
    """Return a track's modification timestamp, or None when it exposes none."""
    for attr in ("modified_at", "updated_at"):
        value = getattr(track, attr, None)
        if isinstance(value, datetime):
            return value
    return None


_RESOLUTION_RATIONALE: dict[str, str] = {
    "accept_rb": "accept RB rating",
    "accept_djay": "accept djay rating",
    "conflict": "conflicting ratings; no automatic write",
    "no_change": "ratings already match",
}


def _diff_from_conflict_resolution(
    rb_rating: int,
    dj_rating: int,
    rb_mtime: datetime | None,
    dj_mtime: datetime | None,
    *,
    prefer: Literal["rb", "djay", "newest"],
    window_days: int,
) -> tuple[str, int | None, int | None, str]:
    """Map :func:`resolve_conflict` to Phase 2 ``RatingDiff`` direction fields."""
    resolution = resolve_conflict(
        "rating",
        rb_rating,
        dj_rating,
        rb_mtime,
        dj_mtime,
        prefer=prefer,
        newest_window_days=window_days,
    )
    base = f"RB={rb_rating} vs djay={dj_rating}"
    hint = _RESOLUTION_RATIONALE.get(resolution, resolution)
    rationale = f"{base}; {hint} (prefer={prefer}, window_days={window_days})"
    if resolution == "accept_rb":
        return "rb->djay", rb_rating, None, rationale
    if resolution == "accept_djay":
        return "djay->rb", None, dj_rating, rationale
    if resolution == "conflict":
        return "conflict", None, None, rationale
    return "nop", None, None, rationale


def compute_rating_diffs(
    match_result: MatchResult,
    *,
    rb_tracks_by_id: dict[str, Any] | None = None,
    dj_tracks_by_uuid: dict[str, Any] | None = None,
    include_review: bool = True,
    include_unmatched: bool = True,
    window_days: int = DEFAULT_WINDOW_DAYS,
    prefer: Literal["rb", "djay", "newest"] = "newest",
) -> list[RatingDiff]:
    """Compute one :class:`RatingDiff` per matched pair.

    Parameters
    ----------
    match_result
        Output of :func:`apps.sync.matcher.match_tracks`. Only the
        matched (and optionally review) buckets are considered.
    rb_tracks_by_id, dj_tracks_by_uuid
        Optional lookups so we can read ``rating`` off the original
        track objects. If omitted, the ``rb_rating`` / ``djay_rating``
        fields fall back to 0 (useful in tests where pairs are built
        directly with ratings already embedded).
    include_review
        When True (default since SYNC-12985), also emit diffs for pairs in the review bucket (they
        are always ``direction == "conflict"`` even if the ratings match,
        because we don't trust the weak-signal pairing enough to write).
    include_unmatched
        When True (default), also emit a no-write ``"unmatched"`` diff
        for every rated track in ``rb_only`` / ``djay_only``.
    window_days
        Last-modified-wins window for pairs whose ratings differ.
    prefer
        Conflict tie-break when newest-wins does not decide (``rb`` | ``djay`` |
        ``newest``); passed to :func:`apps.sync.conflict.resolve_conflict`.
    """
    diffs: list[RatingDiff] = []
    pairs: Iterable[MatchedPair] = match_result.matched
    if include_review:
        pairs = [*match_result.matched, *match_result.review]

    for pair in pairs:
        rb = (rb_tracks_by_id or {}).get(pair.rb_id)
        dj = (dj_tracks_by_uuid or {}).get(pair.djay_uuid)
        rb_rating = int(getattr(rb, "rating", 0) or 0)
        dj_rating = int(getattr(dj, "rating", 0) or 0)
        rb_mtime = _modified_at(rb)
        dj_mtime = _modified_at(dj)

        # Pair is only in the review bucket -> always conflict/no-write.
        if pair.status == "review":
            why = "review-bucket pair; manual confirmation required"
            if rb_rating != dj_rating:
                why = f"review-bucket pair with RB={rb_rating} vs djay={dj_rating}; manual confirmation required"
            diffs.append(
                RatingDiff(
                    djay_uuid=pair.djay_uuid,
                    rb_id=pair.rb_id,
                    rb_rating=rb_rating,
                    djay_rating=dj_rating,
                    direction="conflict",
                    new_djay_rating=None,
                    new_rb_rating=None,
                    rationale=why,
                    rb_modified_at=rb_mtime,
                    djay_modified_at=dj_mtime,
                )
            )
            continue

        if rb_rating == 0 and dj_rating == 0:
            direction, new_dj, new_rb, why = "nop", None, None, "both unrated"
        elif rb_rating > 0 and dj_rating == 0:
            direction, new_dj, new_rb, why = (
                "rb->djay",
                rb_rating,
                None,
                f"RB has {rb_rating}-star; djay is unrated",
            )
        elif rb_rating == 0 and dj_rating > 0:
            direction, new_dj, new_rb, why = (
                "djay->rb",
                None,
                dj_rating,
                "djay has rating; RB write path is Phase 4",
            )
        elif rb_rating == dj_rating:
            direction, new_dj, new_rb, why = (
                "nop",
                None,
                None,
                f"both rated {rb_rating}-star",
            )
        else:
            direction, new_dj, new_rb, why = _diff_from_conflict_resolution(
                rb_rating,
                dj_rating,
                rb_mtime,
                dj_mtime,
                prefer=prefer,
                window_days=window_days,
            )

        diffs.append(
            RatingDiff(
                djay_uuid=pair.djay_uuid,
                rb_id=pair.rb_id,
                rb_rating=rb_rating,
                djay_rating=dj_rating,
                direction=direction,
                new_djay_rating=new_dj,
                new_rb_rating=new_rb,
                rationale=why,
                rb_modified_at=rb_mtime,
                djay_modified_at=dj_mtime,
            )
        )

    if include_unmatched:
        rb_only = {str(getattr(t, "id", "")): int(getattr(t, "rating", 0) or 0) for t in match_result.rb_only}
        dj_only = {str(getattr(t, "uuid", "")): int(getattr(t, "rating", 0) or 0) for t in match_result.djay_only}
        diffs.extend(unmatched_rating_diffs(rb_only, dj_only, []))

    return diffs


def unmatched_rating_diffs(
    rb_rating_by_id: Mapping[str, int],
    djay_rating_by_uuid: Mapping[str, int],
    pairs: Iterable[tuple[str, str]],
) -> list[RatingDiff]:
    """Return a no-write ``"unmatched"`` diff for every rated track absent from ``pairs``."""
    pair_list = list(pairs)
    paired_rb = {rb_id for rb_id, _ in pair_list}
    paired_dj = {djay_uuid for _, djay_uuid in pair_list}
    diffs: list[RatingDiff] = []
    for rb_id, rating in rb_rating_by_id.items():
        if rb_id and int(rating or 0) > 0 and rb_id not in paired_rb:
            diffs.append(
                RatingDiff(
                    djay_uuid="",
                    rb_id=rb_id,
                    rb_rating=int(rating),
                    djay_rating=0,
                    direction="unmatched",
                    new_djay_rating=None,
                    new_rb_rating=None,
                    rationale=f"RB has {int(rating)}-star but no matched djay track; not written",
                )
            )
    for djay_uuid, rating in djay_rating_by_uuid.items():
        if djay_uuid and int(rating or 0) > 0 and djay_uuid not in paired_dj:
            diffs.append(
                RatingDiff(
                    djay_uuid=djay_uuid,
                    rb_id="",
                    rb_rating=0,
                    djay_rating=int(rating),
                    direction="unmatched",
                    new_djay_rating=None,
                    new_rb_rating=None,
                    rationale=f"djay has {int(rating)}-star but no matched RB track; not written",
                )
            )
    return diffs


def summarise_diffs(diffs: list[RatingDiff]) -> dict[str, int]:
    """Return counts per direction for summary output."""
    out: dict[str, int] = {}
    for d in diffs:
        out[d.direction] = out.get(d.direction, 0) + 1
    out["total"] = len(diffs)
    return out


__all__ = [
    "RatingDiff",
    "compute_rating_diffs",
    "summarise_diffs",
    "unmatched_rating_diffs",
]
