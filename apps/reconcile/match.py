"""Candidate matcher + row classifier for state-layer link repair.

Entry point::

    python -m apps.reconcile.match --data-dir /Users/user/code/music-dj-tools/data
    python -m apps.reconcile.match --limit 200          # quick sample run
    python -m apps.reconcile.match --explain <stable_id>

THIS MODULE NEVER WRITES TO ``state.db``. It opens the state DB through
:func:`apps.shared.state.db.open_ro` (``mode=ro`` URI plus ``PRAGMA
query_only``), so an ``UPDATE`` raises at execute time rather than silently
landing. It never deletes, moves, renames or re-encodes an audio file and
never removes a track row. The only thing it produces is a set of report
artefacts under ``<data-dir>/reconcile/``:

* ``link-repair-classification.csv`` -- one line per track row: bucket, tier,
  confidence, recorded path, best candidate, reason.
* ``link-repair-plan.json``          -- the auto-applicable subset only, each
  entry carrying BOTH ``old_path`` and ``new_path`` so the eventual writer is
  reversible from this file alone.
* ``link-repair-review.csv``         -- ambiguous rows, one line per candidate,
  for human adjudication. Never auto-applied.

The apply step (a separate, future module) is the thing that carries the
``--live`` gate; there is deliberately no ``--live`` flag here, because a flag
that cannot mutate anything would be a lie about this module's blast radius.

Buckets
-------
Every row lands in exactly one bucket (checked by the sum invariant in
``private-path-redacted``), evaluated in this order:

1. ``present``              recorded path resolves on disk right now.
2. ``streaming``            recorded "path" is a service URI (``spotify:``,
   ``soundcloud:``, ``tidal:``, ``http(s)://``). Not a broken file link at all
   -- see the note below.
3. ``malformed-path``       NULL/blank, non-absolute, or a known-bad synthetic
   prefix (``/contents_<digits>/...``, a USB-export artefact).
4. ``awaiting-volume``      under ``/Volumes/<name>`` where ``<name>`` is not
   currently mounted. NOT a dead path: the file is presumed fine on an
   offline drive, so it is never relinked and never written off.
5. ``relinkable-auto``      exactly one candidate at or above
   :data:`AUTO_APPLY_THRESHOLD`, on a file no other row already resolves to,
   and not contested by another auto row.
6. ``relinkable-ambiguous`` everything else that has candidates. ``ambiguity``
   records which of the four reasons applies: ``multiple-above-threshold``
   (2+ strong candidates), ``below-auto-threshold`` (only weak evidence),
   ``target-already-linked`` (the target is another row's resolving file), or
   ``target-contested`` (2+ auto rows want the same file). All need a human.
7. ``absent-no-audio``      no candidate anywhere under the indexed roots.

``streaming`` is a SEVENTH bucket added beyond the six originally specified.
Reason: 387 rows in the real state.db hold ``spotify:``/``soundcloud:``/
``tidal:`` URIs. Those are legitimately non-local tracks (the repo already
models this as ``is_streaming`` in :mod:`apps.shared.rekordbox_db`); filing
them under ``malformed-path`` would assert something false about the data.

Requirements (mini-PRD)
-----------------------
1. Scored candidates per broken row via six ordered tiers, recording which
   tier fired.  OK
   - [if] exactly one disk file shares the basename [then] tier
     ``basename-exact-unique`` fires and no later tier is consulted.
   - [if] three disk files share the basename and one is within 2s of the
     recorded duration [then] tier ``basename-duration`` fires with one
     candidate.
   - [if] the recorded ISRC matches a tagged file but the basename differs
     [then] tier ``isrc`` fires.
2. Ambiguity is never auto-applied.  OK
   - [if] 2+ candidates score at/above the threshold [then] bucket is
     ``relinkable-ambiguous`` and the plan JSON excludes the row.
   - [if] the only candidate scores below the threshold [then] bucket is
     ``relinkable-ambiguous`` with ``ambiguity=below-auto-threshold``.
   - [if] the sole strong candidate is already another row's resolving file
     [then] ``ambiguity=target-already-linked`` and it stays out of the plan.
   - [if] two rows each have that same sole strong candidate [then] both are
     demoted with ``ambiguity=target-contested``.
3. Buckets are mutually exclusive and sum to the row total.  OK
   - [if] bucket counts do not sum to ``select count(*) from tracks`` [then]
     the classifier raises rather than reporting a plausible-looking lie.
4. Unmounted volumes are never treated as dead.  OK
   - [if] a row points at ``/Volumes/SLATER/...`` and SLATER is unmounted
     [then] bucket is ``awaiting-volume`` and candidates are not computed.

Status: OK ran-script works-as-expected, regression tests in
``private-path-redacted``.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from rich.console import Console

from apps.reconcile.index_disk import (
    CACHE_PATH,
    DEFAULT_ROOTS,
    DiskIndex,
    build_index,
    normalise_isrc,
    normalise_text,
)
from apps.shared import paths
from apps.shared.sandbox import refuse_if_sandboxed
from apps.shared.state import db as state_db_mod

console = Console(width=120)


def state_db_path(data_dir: Path) -> Path:
    """``<data-dir>/state/state.db``, the canonical state-layer database path."""
    return data_dir / "state" / "state.db"


# ----- tiers -------------------------------------------------------------

Tier = Literal[
    "basename-exact-unique",
    "basename-duration",
    "basename-size",
    "isrc",
    "title-artist-fuzzy",
    "duration-title-fuzzy",
]

# Evaluation order is exactly the order specified for this feature. The first
# tier that yields at least one candidate wins and later tiers are skipped, so
# the recorded tier is always the strongest evidence available for that row.
TIER_ORDER: tuple[Tier, ...] = (
    "basename-exact-unique",
    "basename-duration",
    "basename-size",
    "isrc",
    "title-artist-fuzzy",
    "duration-title-fuzzy",
)

# A candidate at or above this confidence, and alone in that, may be applied
# without a human. Everything below lands in review.
AUTO_APPLY_THRESHOLD: float = 0.85

CONF_BASENAME_UNIQUE: float = 0.95
CONF_BASENAME_DURATION: float = 0.90
CONF_BASENAME_SIZE: float = 0.88
CONF_ISRC: float = 0.92

# Fuzzy tiers are capped BELOW the auto-apply threshold on purpose: text
# similarity alone has never been strong enough to repoint a real library
# without eyes on it.
CONF_TITLE_ARTIST_BASE: float = 0.60
CONF_TITLE_ARTIST_SPAN: float = 0.20
CONF_DURATION_TITLE_BASE: float = 0.45
CONF_DURATION_TITLE_SPAN: float = 0.20

DURATION_TOLERANCE_S: float = 2.0
TITLE_SIMILARITY_MIN: float = 0.90  # tier e, title component
ARTIST_SIMILARITY_MIN: float = 0.85  # tier e, artist component
TITLE_ONLY_SIMILARITY_MIN: float = 0.85  # tier f, title vs tag-or-filename

# Blocking limits so the fuzzy tiers stay tractable over ~7k files x ~6.5k
# broken rows. A token appearing in more than MAX_TOKEN_POSTINGS files carries
# no discriminating power (think "remix", "mix").
MAX_TOKEN_POSTINGS: int = 300
MAX_FUZZY_CANDIDATES: int = 800

# ----- buckets -----------------------------------------------------------

Bucket = Literal[
    "present",
    "relinkable-auto",
    "relinkable-ambiguous",
    "awaiting-volume",
    "malformed-path",
    "absent-no-audio",
    "streaming",
]

ALL_BUCKETS: tuple[Bucket, ...] = (
    "present",
    "relinkable-auto",
    "relinkable-ambiguous",
    "awaiting-volume",
    "malformed-path",
    "absent-no-audio",
    "streaming",
)

Ambiguity = Literal[
    "multiple-above-threshold",
    "below-auto-threshold",
    "target-already-linked",
    "target-contested",
]

ALL_AMBIGUITIES: tuple[Ambiguity, ...] = (
    "multiple-above-threshold",
    "below-auto-threshold",
    "target-already-linked",
    "target-contested",
)

_STREAMING_SCHEME = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)
_SYNTHETIC_CONTENTS = re.compile(r"^/contents_\d+/")
_VOLUME_PATH = re.compile(r"^/Volumes/([^/]+)")


def mounted_volume_names() -> frozenset[str]:
    """Names currently present under ``/Volumes`` (Macintosh HD included).

    Computed at runtime, never cached across a run's lifetime longer than one
    classification pass: a drive plugged in mid-run must not be mistaken for
    an offline one on the next row.
    """
    # SAND-02. A sandboxed process cannot LIST /Volumes, and the failure is
    # silent: is_dir() is False or iterdir() raises, and both fall through to
    # the empty set below. Empty means "every external drive is offline", so
    # every row on a USB drive would be reclassified as awaiting-volume and a
    # user would be told their library had gone missing. Refuse first.
    # No ``instead``: there is no way to do this from inside a store build
    # today, and the two candidates are both wrong to ship. Naming the direct
    # download is the guideline 3.2.2(vi) pattern; naming the file picker
    # would advertise SAND-03, which is not built. See
    # apps.shared.sandbox.store_build_refusal_message.
    refuse_if_sandboxed(
        "Scanning attached drives",
        because="the sandbox does not permit listing /Volumes at all, so "
        "this build cannot see attached drives whether or not any are "
        "plugged in.",
    )
    root = Path("/Volumes")
    if not root.is_dir():
        return frozenset()
    try:
        return frozenset(p.name for p in root.iterdir())
    except OSError:
        return frozenset()


def unmounted_volume_of(path: str | None, mounted: frozenset[str]) -> str | None:
    """Volume name in ``path`` that is NOT currently mounted, else ``None``.

    Public because the apply/undo side (:mod:`apps.reconcile.relink`) has to
    make the same offline-volume judgement when it counts availability, and two
    copies of this regex would be two chances to disagree about a real drive.
    """
    if not path:
        return None
    vol = _VOLUME_PATH.match(path)
    if vol is None or vol.group(1) in mounted:
        return None
    return vol.group(1)


# ----- rows --------------------------------------------------------------


@dataclass(slots=True)
class TrackRow:
    """One ``tracks`` row, plus the vendor-sourced expected file size."""

    stable_id: str
    title: str | None
    artist: str | None
    isrc: str | None
    duration_ms: int | None
    file_path: str | None
    expected_size_bytes: int | None = None

    @property
    def duration_s(self) -> float | None:
        return None if not self.duration_ms else self.duration_ms / 1000.0

    @property
    def basename(self) -> str:
        return os.path.basename(self.file_path) if self.file_path else ""

    @property
    def title_key(self) -> str:
        return normalise_text(self.title)

    @property
    def artist_key(self) -> str:
        return normalise_text(self.artist)

    @property
    def stem_key(self) -> str:
        return normalise_text(os.path.splitext(self.basename)[0])


def _artist_from_json(raw: str | None) -> str | None:
    """``artists_json`` is a JSON list; join to one comparison string."""
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw.strip() or None
    if isinstance(parsed, list):
        joined = ", ".join(str(a).strip() for a in parsed if str(a).strip())
        return joined or None
    text = str(parsed).strip()
    return text or None


def load_track_rows(state_db: Path, *, rb_db: Path | None = None) -> list[TrackRow]:
    """Read every ``tracks`` row read-only, enriched with rekordbox FileSize.

    ``rb_db`` is the decrypted rekordbox working copy
    (``private-path-redacted``); it is the only place a per-track expected file
    size exists, since ``tracks`` has no size column. When it is absent the
    ``basename-size`` tier simply cannot fire -- that is reported loudly by
    the CLI rather than silently defaulted.
    """
    conn = state_db_mod.open_ro(state_db)
    try:
        cur = conn.execute(
            "SELECT stable_id, title, artists_json, isrc, duration_ms, file_path FROM tracks WHERE deleted_at IS NULL"
        )
        rows = [
            TrackRow(
                stable_id=r[0],
                title=r[1],
                artist=_artist_from_json(r[2]),
                isrc=normalise_isrc(r[3]),
                duration_ms=r[4],
                file_path=r[5],
            )
            for r in cur.fetchall()
        ]
        vendor_ids = dict(
            conn.execute("SELECT stable_id, vendor_id FROM track_vendor_ids WHERE vendor = 'rekordbox'").fetchall()
        )
    finally:
        conn.close()

    if rb_db is not None and rb_db.exists() and vendor_ids:
        sizes = _rekordbox_file_sizes(rb_db)
        for row in rows:
            vid = vendor_ids.get(row.stable_id)
            if vid is not None:
                row.expected_size_bytes = sizes.get(str(vid))
    return rows


def _rekordbox_file_sizes(rb_db: Path) -> dict[str, int]:
    """``{djmdContent.ID: FileSize}`` from the decrypted rekordbox copy."""
    conn = sqlite3.connect(f"file:{rb_db}?mode=ro", uri=True)
    try:
        cur = conn.execute("SELECT ID, FileSize FROM djmdContent WHERE FileSize IS NOT NULL")
        return {str(cid): int(size) for cid, size in cur.fetchall() if size}
    finally:
        conn.close()


# ----- candidates --------------------------------------------------------


@dataclass(slots=True)
class Candidate:
    """One scored replacement path for one row."""

    path: str
    tier: Tier
    confidence: float
    reason: str

    @property
    def auto_applicable(self) -> bool:
        return self.confidence >= AUTO_APPLY_THRESHOLD


from apps.reconcile.match_tiers import TIER_FNS  # noqa: E402


def _dedupe_candidates_by_path(hits: list[Candidate]) -> list[Candidate]:
    """Per-path dedupe, keeping the strongest confidence, stable sort."""
    best: dict[str, Candidate] = {}
    for cand in hits:
        prior = best.get(cand.path)
        if prior is None or cand.confidence > prior.confidence:
            best[cand.path] = cand
    return sorted(best.values(), key=lambda c: (-c.confidence, len(c.path), c.path))


def find_candidates(row: TrackRow, index: DiskIndex) -> list[Candidate]:
    """Candidates from the FIRST tier that fires, best confidence first.

    Tiers are consulted in :data:`TIER_ORDER` and evaluation stops at the
    first tier producing a hit, so ``candidate.tier`` is always the strongest
    signal that was available for this row.
    """
    for tier in TIER_ORDER:
        hits = TIER_FNS[tier](row, index)
        if hits:
            return _dedupe_candidates_by_path(hits)
    return []


from apps.reconcile.match_classify import (  # noqa: E402
    RowResult,
    bucket_counts,
    classify_row,
    classify_rows,
    demote_contested_targets,
    tier_counts,
)
from apps.reconcile.match_cli import main  # noqa: E402
from apps.reconcile.match_report import (  # noqa: E402
    CLASSIFICATION_COLUMNS,
    REVIEW_COLUMNS,
    build_plan,
    write_classification_csv,
    write_plan_json,
    write_review_csv,
)

if __name__ == "__main__":
    raise SystemExit(main())
