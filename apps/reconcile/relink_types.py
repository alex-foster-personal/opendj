"""Types and constants for track ``file_path`` relink operations."""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Literal

from apps.reconcile import match

# Default confidence floor for an applied relink.
#
# Justification: this is exactly :data:`match.AUTO_APPLY_THRESHOLD` (0.85), the
# line the matcher draws between IDENTITY evidence and RESEMBLANCE evidence.
# The tiers that can reach it all matched a filename or a content fact --
# basename-exact-unique 0.95, isrc 0.92, basename-duration 0.90,
# basename-size 0.88. The fuzzy tiers are capped by construction at
# 0.60 + 0.20 = 0.80 (title/artist) and 0.45 + 0.20 = 0.65 (duration/title), so
# no amount of text similarity can cross this line. Re-deriving the number here
# instead of hardcoding 0.85 keeps the two in lockstep if the matcher moves.
DEFAULT_MIN_CONFIDENCE: float = match.AUTO_APPLY_THRESHOLD

# Buckets a relink may target at all. The excluded four are excluded for
# reasons, not for tidiness:
#   present          -- the recorded path already resolves; nothing to repair.
#   awaiting-volume  -- the file is presumed intact on an unplugged drive.
#                       Repointing it at a same-named file on the internal SSD
#                       would silently swap one library's track for another's.
#   streaming        -- spotify:/soundcloud:/tidal: rows have no local file.
#   absent-no-audio  -- by definition there is no candidate to point at.
APPLICABLE_BUCKETS: frozenset[str] = frozenset({"relinkable-auto", "relinkable-ambiguous"})

# ``relinkable-ambiguous`` is selectable but never by accident: a live run over
# it demands the risk flag AND still filters per-row on --min-confidence.
BUCKETS_NEEDING_RISK_FLAG: frozenset[str] = frozenset({"relinkable-ambiguous"})

LOG_COLUMNS: tuple[str, ...] = (
    "stable_id",
    "old_path",
    "new_path",
    "tier",
    "confidence",
    "timestamp",
)

DRY_RUN_LOG_SUFFIX: str = ".dryrun.csv"

# Columns that a relink is allowed to change. Everything else in ``tracks`` is
# asserted byte-identical after each write.
MUTABLE_COLUMNS: frozenset[str] = frozenset({"file_path", "updated_at"})

TRACK_COLUMNS: tuple[str, ...] = (
    "stable_id",
    "stable_id_tier",
    "title",
    "artists_json",
    "album",
    "isrc",
    "duration_ms",
    "file_path",
    "content_hash",
    "created_at",
    "updated_at",
)

UpdateOutcome = Literal["changed", "already", "conflict"]


def _now_iso() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")


@dataclass(slots=True)
class RelinkEntry:
    """One intended ``file_path`` change, and the log line that records it."""

    stable_id: str
    old_path: str
    new_path: str
    tier: str
    confidence: float
    timestamp: str

    def as_log_row(self) -> list[str]:
        return [
            self.stable_id,
            self.old_path,
            self.new_path,
            self.tier,
            f"{self.confidence:.3f}",
            self.timestamp,
        ]


@dataclass(slots=True)
class Rejection:
    """A row that passed selection but failed a pre-write safety re-check."""

    stable_id: str
    new_path: str
    reason: str


@dataclass(slots=True)
class Outcome:
    """What actually happened to one row during a live pass."""

    stable_id: str
    outcome: UpdateOutcome
    detail: str = ""
