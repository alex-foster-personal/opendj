"""Apply (and undo) ``tracks.file_path`` relinks -- dry-run by default.

Entry points::

    # Dry-run (DEFAULT): classify, select, write the reversal log, change nothing.
    python -m apps.reconcile relink --data-dir /path/to/data

    # Live: same selection, then write through the state writer.
    python -m apps.reconcile relink --live --i-understand-the-risks

    # Undo a live run from its reversal log (dry-run by default too).
    python -m apps.reconcile relink-undo --log <log.csv> --live \\
        --i-understand-the-risks

Blast radius
------------
The ONLY column this module ever changes is ``tracks.file_path`` (plus the
``updated_at`` stamp and the ``events`` row that
:class:`apps.shared.state.writer.StateWriter` appends -- that writer is the
repo's single supported mutation surface and we do not bypass it). It never
deletes, moves, renames or re-encodes an audio file, and it never removes a
track row. A post-write readback asserts every other column is byte-identical
to what it was before the update; a single mismatch rolls the whole batch back.

Reversibility
-------------
Three independent layers, in this order:

1. A reversal log CSV (``stable_id, old_path, new_path, tier, confidence,
   timestamp``) is written and flushed BEFORE the first UPDATE. If the process
   dies mid-batch the log still describes every intended change, and
   ``relink-undo`` is a no-op for rows that never landed.
2. A timestamped copy of ``state.db`` under ``<data-dir>/reconcile/backups/``.
3. The ``events`` table, which records one ``track.update`` per row.

Requirements (mini-PRD)
-----------------------
1. Dry-run is the default; only ``--live --i-understand-the-risks`` writes. OK
   - [if] no flags are passed [then] state.db's mtime is unchanged afterwards.
   - [if] ``--live`` is passed without ``--i-understand-the-risks`` [then] the
     command exits 2 and writes nothing.
2. The reversal log is written before any UPDATE. OK
   - [if] the log file cannot be written [then] no UPDATE is attempted.
   - [if] a live run applies N rows [then] the log holds exactly N rows with
     both old and new path.
3. Selection is filtered by bucket, confidence and limit, and re-checked on
   disk at apply time. OK
   - [if] a candidate path no longer exists at apply time [then] the row is
     rejected, not applied.
   - [if] two selected rows target one file [then] both are rejected.
   - [if] a bucket is ``awaiting-volume`` / ``streaming`` / ``present`` /
     ``absent-no-audio`` [then] ``--bucket`` refuses it outright.
4. ``relink-undo`` restores old paths and never overwrites drift. OK
   - [if] a row's current path is neither the log's new nor old path [then] it
     is reported as a conflict and left alone.
   - [if] undo runs twice [then] the second run reports every row as already
     reverted and changes nothing.

Status: OK ran-script works-as-expected, regression tests in
``private-path-redacted``.
"""

from __future__ import annotations

from apps.reconcile.relink_availability import (  # noqa: F401  # re-exported: public surface
    Availability,
    measure_availability,
)
from apps.reconcile.relink_cli import (  # noqa: F401  # re-exported: public surface
    cmd_relink,
    cmd_relink_undo,
)
from apps.reconcile.relink_log import (  # noqa: F401  # re-exported: public surface
    log_path_for,
    read_log,
    write_log,
)
from apps.reconcile.relink_select import (  # noqa: F401  # re-exported: public surface
    reject_unsafe,
    select_entries,
)
from apps.reconcile.relink_types import (  # re-exported: the public surface callers import from apps.reconcile.relink
    APPLICABLE_BUCKETS,
    BUCKETS_NEEDING_RISK_FLAG,
    DEFAULT_MIN_CONFIDENCE,
    DRY_RUN_LOG_SUFFIX,
    LOG_COLUMNS,
    MUTABLE_COLUMNS,
    TRACK_COLUMNS,
    Outcome,
    RelinkEntry,
    Rejection,
    UpdateOutcome,
)
from apps.reconcile.relink_writer import (  # noqa: F401  # re-exported: public surface
    apply_entries,
    backup_state_db,
    update_file_path,
)

if __name__ == "__main__":
    raise SystemExit(cmd_relink())
