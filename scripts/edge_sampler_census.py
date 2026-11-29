#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""
edge_sampler_census.py - read-only census of loop hot cues and clip lengths (issue #10777).

Goal: measure how many loop hot cues, memory loops and gridded tracks the real
library holds, and how long the loops are, so the edge-sampler footprint and
warm-cache budgets (private-path-redacted sections 5.1 and 5.3) come from data
rather than estimates.

Usage:
  cp <data dir>/master.plain.db /tmp/census-copy.db
  uv run scripts/edge_sampler_census.py --library /tmp/census-copy.db --dry-run
  uv run scripts/edge_sampler_census.py --library /tmp/census-copy.db \\
      --out private-path-redacted

The script only ever reads a COPY of the library. It opens it with the SQLite
``mode=ro`` URI plus ``PRAGMA query_only``, and refuses any path that resolves
to the live Open DJ store or sits inside the rekordbox app dir (exit 3).

Counting rules:
  - a cue is a loop when OutMsec > 0 (apps/adapters/rekordbox/cues.py _cue_view)
  - Kind 0 is a memory cue, Kinds 1-8 are hot cues, Kind >= 9 is unmapped
    (apps/shared/rekordbox_cue_kind.py)
  - a track has no grid when djmdContent.AnalysisDataPath is NULL or empty
  - only rows with rb_local_deleted = 0 count, on both tables
  - a loop with InMsec NULL or OutMsec <= InMsec is counted only as invalid
  - clip stats cover valid hot loops plus valid memory loops on gridded tracks,
    percentiles by nearest rank

REQUIREMENTS:
  ✔︎ census counts loop hot cues, memory loops and tracks skipped for no grid
    - [if] a fixture holds 3 gridded hot loops [then ⛔️ if loop_hot_cues != 3]
    - [if] a no-grid track carries loops [then ⛔️ if tracks_skipped_no_grid misses it]
    - [if] a cue's track is deleted [then ⛔️ if that cue is counted]
  ✔︎ p50 / p95 clip length by nearest rank
    - [if] clips are [500, 1000, 2000, 4000, 8000] [then ⛔️ if p50 != 2000 or p95 != 8000]
    - [if] no valid loop exists [then ⛔️ if clip_ms is not null]
    - [if] a loop has OutMsec <= InMsec [then ⛔️ if it enters the clip stats]
  ✔︎ read-only, never the live library
    - [if] a write is attempted through the connection [then ⛔️ if it succeeds]
    - [if] --library resolves to $MDT_DATA_DIR/master.plain.db [then ⛔️ if exit != 3]
    - [if] a run finishes [then ⛔️ if the library file bytes changed]
  ✔︎ --dry-run writes no file; otherwise --out gets the JSON summary
    - [if] --dry-run is given [then ⛔️ if any file is written]
    - [if] neither --out nor --dry-run is given [then ⛔️ if exit != 2]
  ✔︎ --out never names a library (issue #16868)
    - [if] --out resolves to a live library or into the rekordbox app dir [then ⛔️ if exit != 3 or it was written]
    - [if] --out is the --library copy, a symlink to it or a hard link of it [then ⛔️ if exit != 3 or it was written]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import statistics
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

# Kind constants mirror apps/shared/rekordbox_cue_kind.py (MEMORY_KIND, HOT_CUE_KINDS);
# re-derived inline because a PEP 723 run cannot import apps.*.
MEMORY_KIND = 0
HOT_CUE_KINDS = range(1, 9)
SCHEMA_VERSION = 1
EXIT_USAGE = 2
EXIT_LIVE_LIBRARY = 3


class LiveLibraryError(RuntimeError):
    """Raised when --library resolves to the live library, or --out names a library."""


@dataclass
class ClipStats:
    count: int
    p50: float
    p95: float
    mean: float
    min: int
    max: int
    method: str = "nearest-rank"


@dataclass
class Census:
    tracks_total: int
    tracks_no_grid: int
    tracks_with_loops: int
    tracks_skipped_no_grid: int
    loop_hot_cues: int
    memory_loops: int
    unmapped_kind_loops: int
    loops_skipped_no_grid: int
    invalid_loops: int
    orphan_cues: int
    clip_ms: ClipStats | None


# ----------------------------------------------------------------------------- live-library guard


def rekordbox_app_dir() -> Path | None:
    """Platform rekordbox app dir, as apps/shared/platform_paths.py rekordbox_app_dir.

    Returns None on win32 with APPDATA unset, so the other candidates still guard.
    """
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Pioneer" / "rekordbox"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        return Path(appdata) / "Pioneer" / "rekordbox" if appdata else None
    return home / ".Pioneer" / "rekordbox"


def live_library_paths() -> list[Path]:
    """Live store candidates: apps/adapters/rekordbox/config.py MASTER_PLAIN_DB and REKORDBOX_LIVE_DB."""
    repo_root = Path(__file__).resolve().parents[1]
    candidates = [repo_root / "data" / "master.plain.db"]
    data_dir = os.environ.get("MDT_DATA_DIR")
    if data_dir:
        candidates.append(Path(data_dir) / "master.plain.db")
    rb_dir = rekordbox_app_dir()
    if rb_dir is not None:
        candidates.append(rb_dir / "master.db")
    return [candidate.resolve() for candidate in candidates]


def refuse_live_library(path: Path) -> None:
    resolved = path.resolve()
    rb_dir = rekordbox_app_dir()
    inside_rekordbox = rb_dir is not None and rb_dir.resolve() in resolved.parents
    if resolved in live_library_paths() or inside_rekordbox:
        raise LiveLibraryError(
            f"refusing to open the live library at {path}; copy it first "
            "(cp master.plain.db /tmp/census-copy.db) and pass the copy"
        )


def _same_file(a: Path, b: Path) -> bool:
    """True when both exist and are one file (a symlink or a hard link of the other)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def refuse_library_output(out: Path, library: Path) -> None:
    """Refuse an --out that would overwrite a library (issue #16868).

    The read-only connection does not cover the JSON write, so an --out naming
    the input copy or a live store would truncate it. Checked before anything
    is read or written: a live-library path (resolved, so symlinks count) or
    one inside the rekordbox app dir, the --library path itself, and any
    existing file that is the same file as the input or a live store (a hard
    link).
    """
    resolved = out.resolve()
    rb_dir = rekordbox_app_dir()
    inside_rekordbox = rb_dir is not None and rb_dir.resolve() in resolved.parents
    live = live_library_paths()
    if resolved in live or inside_rekordbox or any(_same_file(out, path) for path in live):
        raise LiveLibraryError(f"refusing to write --out {out}: it is the live library")
    if resolved == library.resolve() or _same_file(out, library):
        raise LiveLibraryError(f"refusing to write --out {out}: it is the --library input {library}")


# ----------------------------------------------------------------------------- census


def open_library_readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"library copy not found: {path}")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def percentile(values: list[int], q: float) -> float:
    """Nearest-rank percentile of ``values`` for ``q`` in (0, 1]."""
    if not 0 < q <= 1:
        raise ValueError(f"q must be in (0, 1], got {q}")
    if not values:
        raise ValueError("percentile of an empty list")
    ordered = sorted(values)
    return float(ordered[math.ceil(q * len(ordered)) - 1])


def clip_stats(lengths: list[int]) -> ClipStats | None:
    if not lengths:
        return None
    return ClipStats(
        count=len(lengths),
        p50=percentile(lengths, 0.5),
        p95=percentile(lengths, 0.95),
        mean=float(statistics.fmean(lengths)),
        min=min(lengths),
        max=max(lengths),
    )


def _scalar(conn: sqlite3.Connection, sql: str) -> int:
    return int(conn.execute(sql).fetchone()[0])


_NO_GRID = "(c.AnalysisDataPath IS NULL OR c.AnalysisDataPath = '')"
_LIVE_LOOPS = f"""
    SELECT q.ContentID, q.Kind, q.InMsec, q.OutMsec, {_NO_GRID} AS no_grid
    FROM djmdCue q JOIN djmdContent c ON c.ID = q.ContentID
    WHERE q.rb_local_deleted = 0 AND c.rb_local_deleted = 0
      AND q.OutMsec IS NOT NULL AND q.OutMsec > 0
"""


def collect_census(conn: sqlite3.Connection) -> Census:
    tracks_total = _scalar(conn, "SELECT COUNT(*) FROM djmdContent c WHERE c.rb_local_deleted = 0")
    tracks_no_grid = _scalar(conn, f"SELECT COUNT(*) FROM djmdContent c WHERE c.rb_local_deleted = 0 AND {_NO_GRID}")
    orphan_cues = _scalar(
        conn,
        "SELECT COUNT(*) FROM djmdCue q WHERE q.rb_local_deleted = 0 "
        "AND NOT EXISTS (SELECT 1 FROM djmdContent c WHERE c.ID = q.ContentID)",
    )
    hot = memory = unmapped = skipped = invalid = 0
    lengths: list[int] = []
    tracks_with_loops: set[str] = set()
    tracks_skipped: set[str] = set()
    for content_id, kind, in_ms, out_ms, no_grid in conn.execute(_LIVE_LOOPS):
        if no_grid:
            skipped += 1
            tracks_skipped.add(content_id)
        elif in_ms is None or out_ms <= in_ms:
            invalid += 1
        elif kind == MEMORY_KIND:
            memory += 1
            lengths.append(out_ms - in_ms)
            tracks_with_loops.add(content_id)
        elif kind in HOT_CUE_KINDS:
            hot += 1
            lengths.append(out_ms - in_ms)
            tracks_with_loops.add(content_id)
        else:
            unmapped += 1
    return Census(
        tracks_total=tracks_total,
        tracks_no_grid=tracks_no_grid,
        tracks_with_loops=len(tracks_with_loops),
        tracks_skipped_no_grid=len(tracks_skipped),
        loop_hot_cues=hot,
        memory_loops=memory,
        unmapped_kind_loops=unmapped,
        loops_skipped_no_grid=skipped,
        invalid_loops=invalid,
        orphan_cues=orphan_cues,
        clip_ms=clip_stats(lengths),
    )


# ----------------------------------------------------------------------------- CLI


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--library", type=Path, required=True, help="path to a COPY of master.plain.db")
    parser.add_argument("--out", type=Path, help="where to write the JSON summary")
    parser.add_argument("--dry-run", action="store_true", help="print the summary, write nothing")
    args = parser.parse_args(argv)
    if args.out is None and not args.dry_run:
        parser.error("pass --out PATH, or --dry-run to only print")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        refuse_live_library(args.library)
        if args.out is not None and not args.dry_run:
            refuse_library_output(args.out, args.library)
    except LiveLibraryError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_LIVE_LIBRARY
    conn = open_library_readonly(args.library)
    try:
        census = collect_census(conn)
    finally:
        conn.close()
    summary = {
        "schema": SCHEMA_VERSION,
        "library": str(args.library),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        **asdict(census),
    }
    text = json.dumps(summary, indent=2, sort_keys=True)
    print(text)
    if not args.dry_run:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
