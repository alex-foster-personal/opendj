"""Phase 4 SYNC-06 bulk ratings sync CLI."""
from __future__ import annotations

import argparse
import contextlib
import json
import shlex
import sqlite3
import sys
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from apps.shared import paths
from apps.shared.rekordbox_writeback import require_writeback_enabled
from apps.sync.diff_csv import (
    DiffSchemaError,
    load_diff_rows,
    match_provenance,
    require_diff_columns,
)
from apps.sync.safety import LiveWriteSession, SafetyAbort, live_rb_db_path

ExecutionMap = dict[tuple[str, str], dict[str, str]]
_DJAY_OPERATION_ERRORS = (
    AttributeError,
    KeyError,
    LookupError,
    OSError,
    RuntimeError,
    sqlite3.Error,
    TypeError,
    ValueError,
)
_DJAY_BATCH_ERRORS = (SafetyAbort, *_DJAY_OPERATION_ERRORS)


@dataclass(slots=True)
class _ApplyState:
    written_rb: set[str]
    written_djay: set[str]
    execution: ExecutionMap

#: Columns _plan_rating_targets reads; a diff lacking or repeating one is refused.
RATINGS_DIFF_REQUIRED_COLUMNS: tuple[str, ...] = (
    "rb_content_id",
    "djay_uuid",
    "field",
    "rb_value",
    "djay_value",
    "resolution",
)

# ----- Path resolution (mirrors playlist_apply._live_db_path) -----------


def _live_rb_db_path(live: bool) -> Path:
    """Return the Rekordbox DB path we will open.

    ``--live`` MUST resolve to :data:`paths.REKORDBOX_LIVE_DB`; otherwise
    we open the working copy under ``data/``.
    """
    return live_rb_db_path(live, lambda: require_writeback_enabled("module.sync.apply_ratings"))


def _live_djay_db_path(live: bool) -> Path:
    """Return the djay DB path we will open.

    ``--live`` MUST resolve to :data:`paths.DJAY_LIVE_DB`; otherwise we
    open the working copy under ``data/``.
    """
    return paths.DJAY_LIVE_DB if live else paths.DJAY_WORKING_DB


def _summarise_plan(rows: list[dict]) -> dict[str, int]:
    counts = Counter(r.get("resolution", "") for r in rows)
    return dict(counts)


def dry_run(rows: list[dict]) -> int:
    if not rows:
        print("[apply_ratings] no rows in ratings-diff.csv (dry-run).")
        return 0
    summary = _summarise_plan(rows)
    print("[apply_ratings] dry-run summary (resolution -> count):")
    for k, v in sorted(summary.items()):
        print(f"  {k}: {v}")
    return 0


def _rb_content(db: object, content_id: str) -> object | None:
    """Read one Rekordbox content row across scalar and query APIs."""
    try:
        content = db.get_content(ID=str(content_id))  # type: ignore[attr-defined]
        one = getattr(content, "one", None)
        if callable(one):
            content = one()
    except (
        AttributeError,
        LookupError,
        OSError,
        RuntimeError,
        SQLAlchemyError,
        TypeError,
        ValueError,
    ):
        return None
    return content


def _vendor_rating(value: object) -> int | None:
    """Return a valid vendor rating; malformed values never become zero."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        rating = value
    elif isinstance(value, str) and value.strip().isdigit():
        rating = int(value.strip())
    else:
        return None
    return rating if 0 <= rating <= 5 else None


def _write_rb_rating(db, content_id: str, rating: int) -> bool:
    """Stage one Rekordbox Rating change without committing (batch commits once).

    Returns ``False`` when the content row is absent.
    """
    content = _rb_content(db, content_id)
    if content is None:
        return False
    try:
        content.Rating = int(rating)
    except (AttributeError, TypeError, ValueError):
        return False
    return True


def _read_rb_rating(db, content_id: str) -> int | None:
    """Read a current Rekordbox rating, or ``None`` when it is unreadable."""
    content = _rb_content(db, content_id)
    if content is None:
        return None
    return _vendor_rating(getattr(content, "Rating", None))


def _verify_rb_rating(db, content_id: str, expected: int) -> bool:
    """Rail 4 (post-write verify): re-read the Rating and compare.

    Returns ``True`` iff the row exists and its ``Rating`` matches.
    A write session that receives a ``False`` here will prompt the
    user to abort/skip/continue (non-tty defaults to abort, matching
    :class:`apps.sync.safety.LiveWriteSession`).
    """
    again = _read_rb_rating(db, content_id)
    return again is not None and again == int(expected)


def _lookup_djay_user_data(con, uuid: str):
    """Return the unique djay user-data row for ``uuid``, or ``None``.

    A duplicate ``mediaItemUserData`` key is ambiguous and raises
    :class:`SafetyAbort` before any caller can read or write a row.
    """
    rows = con.execute(
        "SELECT data FROM database2 "
        "WHERE collection = 'mediaItemUserData' AND key = ?",
        (uuid,),
    ).fetchmany(2)
    if len(rows) > 1:
        raise SafetyAbort(
            "duplicate or ambiguous mediaItemUserData rows for djay uuid "
            f"{uuid!r}; refusing to choose a row"
        )
    return rows[0] if rows else None


def _write_djay_rating(
    db_path: Path,
    uuid: str,
    rating: int,
    *,
    expected_prior: int | None = None,
) -> bool:
    """Write a djay rating only when ``uuid`` has one user-data row.

    Duplicate ``mediaItemUserData`` keys raise :class:`SafetyAbort` before
    patching, updating, or committing the database.
    """
    con = sqlite3.connect(str(db_path))
    try:
        con.execute("BEGIN IMMEDIATE")
        prior = _stage_djay_rating(
            con, uuid, rating, expected_prior=expected_prior
        )
        if prior is None:
            con.rollback()
            return False
        con.commit()
        return _verify_djay_rating(db_path, uuid, rating)
    except _DJAY_BATCH_ERRORS:
        with suppress(_DJAY_OPERATION_ERRORS):
            con.rollback()
        raise
    finally:
        with suppress(_DJAY_OPERATION_ERRORS):
            con.close()


def _stage_djay_rating(
    con: sqlite3.Connection,
    uuid: str,
    rating: int,
    *,
    expected_prior: int | None = None,
) -> int | None:
    """Stage one djay rating on an already-open transaction.

    The caller owns transaction lifetime and must roll back when ``None`` is
    returned or an exception escapes.  The returned prior is deliberately
    ``None``-sensitive so an explicit unrated value of zero is preserved.
    """
    from apps.sync.djay_writer import AmbiguousRatingFieldError, is_patchable_tsaf_blob, patch_rating

    row = _lookup_djay_user_data(con, uuid)
    if not row or not isinstance(row[0], bytes):
        if expected_prior is not None:
            _raise_stale_rating("djay", uuid, int(expected_prior), None)
        return None
    blob = row[0]
    try:
        current_rating = _djay_blob_rating(blob)
    except (TypeError, ValueError):
        if expected_prior is not None:
            _raise_stale_rating("djay", uuid, int(expected_prior), None)
        return None
    prior = _vendor_rating(current_rating)
    if prior is None:
        if expected_prior is not None:
            _raise_stale_rating("djay", uuid, int(expected_prior), None)
        return None
    if expected_prior is not None and prior != int(expected_prior):
        _raise_stale_rating("djay", uuid, int(expected_prior), prior)
    if not is_patchable_tsaf_blob(blob):
        return None
    try:
        new_blob = patch_rating(blob, rating)
    except AmbiguousRatingFieldError:
        return None
    cursor = con.execute(
        "UPDATE database2 SET data = ? "
        "WHERE collection = 'mediaItemUserData' AND key = ?",
        (new_blob, uuid),
    )
    if cursor.rowcount != 1:
        return None
    return prior


def _verify_djay_rating(db_path: Path, uuid: str, expected: int) -> bool:
    """Rail 4 (post-write verify): re-read the TSAF rating and compare.

    Opens the DB read-only and checks that the patched rating field
    round-trips through the schema-aware TSAF reader.
    """
    rating = _read_djay_rating(db_path, uuid)
    return rating is not None and rating == int(expected)


def _djay_blob_rating(blob: bytes) -> int | None:
    """Read a TSAF rating using the same field locator as ``patch_rating``."""
    from apps.shared.djay_db import read_rating_value_from_tsaf

    return read_rating_value_from_tsaf(blob)


def _read_djay_rating(db_path: Path, uuid: str) -> int | None:
    """Read a unique djay TSAF rating, or ``None`` if the row is absent.

    Duplicate ``mediaItemUserData`` keys raise :class:`SafetyAbort` rather
    than silently selecting SQLite's first row.
    """
    import sqlite3

    from apps.sync.djay_writer import is_patchable_tsaf_blob

    con = None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        row = _lookup_djay_user_data(con, uuid)
    except SafetyAbort:
        raise
    except (OSError, sqlite3.Error):
        return None
    finally:
        if con is not None:
            con.close()
    if not row:
        return None
    blob = row[0]
    if not isinstance(blob, bytes) or not is_patchable_tsaf_blob(blob):
        return None
    try:
        return _djay_blob_rating(blob)
    except (TypeError, ValueError):
        return None


def restore_djay_rating(db_path: str | Path, uuid: str, prior: int) -> bool:
    """Write ``prior`` back as the djay rating for ``uuid`` and verify it."""
    return _write_djay_rating(Path(db_path), str(uuid), int(prior))


def _djay_reverse_command(db_path: Path, uuid: str, prior: int) -> str:
    """Return the reverse.sh line that restores one djay rating."""
    code = (
        "import sys; from apps.sync.apply_ratings import restore_djay_rating; "
        "sys.exit(0 if restore_djay_rating(sys.argv[1], sys.argv[2], "
        "int(sys.argv[3])) else 1)"
    )
    args = " ".join(shlex.quote(a) for a in (str(db_path), uuid, str(prior)))
    return f"uv run python -c {shlex.quote(code)} {args}"


def replay_djay_rating_reversal(records_path: Path, db_path: Path) -> int:
    """Replay djay rating records from ``reverse.jsonl``; return rows restored."""
    restored = 0
    lines = records_path.read_text(encoding="utf-8").splitlines()
    for line in reversed(lines):
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("target") != "djay" or rec.get("field") != "rating":
            continue
        if restore_djay_rating(db_path, str(rec["track_id"]), int(rec["prior"])):
            restored += 1
    return restored


_CANONICAL_RATING_STRINGS = frozenset("012345")
_PLANNED_RESOLUTIONS = frozenset({"accept_rb", "accept_djay", "conflict"})


@dataclass(frozen=True, slots=True)
class _RatingPrecondition:
    """The vendor values recorded when one actionable diff row was made."""

    rb_content_id: str
    djay_uuid: str
    rb_rating: int
    djay_rating: int
    target: str


def _rating_int(value: object, *, field: str, row_id: str) -> int:
    """Parse one diff cell as a canonical single-digit rating string ``0``..``5``."""
    if not isinstance(value, str) or value not in _CANONICAL_RATING_STRINGS:
        raise ValueError(
            f"[apply_ratings] {field}={value!r} for {row_id!r} "
            "is not a canonical 0..5 rating string"
        )
    return ord(value) - ord("0")


def _rating_int_lenient(value: object, *, field: str, row_id: str) -> int | None:
    """Like :func:`_rating_int`, but treats a missing vendor cell as absent (not unrated)."""
    if value is None or value == "":
        return None
    return _rating_int(value, field=field, row_id=row_id)


def _rating_int_provenance(value: object) -> int:
    """Provenance-only normalization (SYNC-16044); planning uses :func:`_rating_int` instead."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _require_rating_domain(value: int, field: str, row_id: str) -> int:
    if not 0 <= value <= 5:
        raise ValueError(
            f"[apply_ratings] {field}={value} for {row_id!r} is outside the 0..5 rating domain"
        )
    return value


def _resolve_with_prefer(res: str, rb_val: int, djay_val: int, prefer: str) -> str:
    """Turn a planned ``conflict`` into a side when ``--prefer`` names one.

    The diff CSV carries no per-side timestamps, so ``newest`` has no
    evidence to act on and a ``conflict`` row stays unwritten. Only rows
    where both sides hold differing non-zero ratings are resolved.
    """
    if res != "conflict" or not rb_val or not djay_val or rb_val == djay_val:
        return res
    if prefer == "rb":
        return "accept_rb"
    if prefer == "djay":
        return "accept_djay"
    return res


def _actionable_rating_preconditions(
    rows: list[dict],
    only_tracks: set[str] | None,
    prefer: str,
) -> list[_RatingPrecondition]:
    """Return both recorded vendor values for each selected, writable row."""
    preconditions: list[_RatingPrecondition] = []
    for row in rows:
        if row.get("field") != "rating":
            continue
        rb_id = str(row.get("rb_content_id") or "")
        djay_uuid = str(row.get("djay_uuid") or "")
        if only_tracks is not None and djay_uuid not in only_tracks and rb_id not in only_tracks:
            continue
        resolution = row.get("resolution", "")
        if resolution not in _PLANNED_RESOLUTIONS:
            continue
        row_id = djay_uuid or rb_id
        rb_val = _require_rating_domain(
            _rating_int(row.get("rb_value"), field="rb_value", row_id=row_id),
            "rb_value",
            row_id,
        )
        djay_val = _require_rating_domain(
            _rating_int(row.get("djay_value"), field="djay_value", row_id=row_id),
            "djay_value",
            row_id,
        )
        target = _resolve_with_prefer(resolution, rb_val, djay_val, prefer)
        if target == "accept_rb":
            # A missing destination UUID is a refused report row, not a stale
            # write: _row_provenance records it as refused_invalid_target and
            # no vendor operation can be planned for it. A missing source ID,
            # on the other hand, cannot be fresh-checked for a real write.
            if not djay_uuid:
                continue
            if not rb_id:
                _raise_stale_rating("Rekordbox", "<missing content id>", rb_val, None)
            preconditions.append(
                _RatingPrecondition(rb_id, djay_uuid, rb_val, djay_val, "djay")
            )
        elif target == "accept_djay":
            # Symmetrically, a missing Rekordbox destination is reported as
            # refused_invalid_target; a missing djay source still aborts.
            if not rb_id:
                continue
            if not djay_uuid:
                _raise_stale_rating("djay", "<missing uuid>", djay_val, None)
            preconditions.append(
                _RatingPrecondition(rb_id, djay_uuid, rb_val, djay_val, "rekordbox")
            )
    return preconditions


def _raise_stale_rating(
    vendor: str,
    track_id: str,
    expected: int,
    actual: int | None,
) -> None:
    current = "unreadable or missing" if actual is None else str(actual)
    raise SafetyAbort(
        f"stale ratings diff: {vendor} {track_id} expected {expected}, "
        f"current {current}; regenerate the ratings diff before writing."
    )


def _check_rating(
    vendor: str,
    track_id: str,
    expected: int,
    actual: int | None,
) -> None:
    if actual is None or actual != expected:
        _raise_stale_rating(vendor, track_id, expected, actual)


def _rb_read_context(db: object):
    """Expire ORM state before a freshness read when pyrekordbox exposes it."""
    session = getattr(db, "session", None)
    if session is None:
        return contextlib.nullcontext()
    expire_all = getattr(session, "expire_all", None)
    if callable(expire_all):
        expire_all()
    return getattr(session, "no_autoflush", None) or contextlib.nullcontext()


def _validate_rating_precondition(
    precondition: _RatingPrecondition,
    *,
    rb_db: object,
    djay_db_path: Path,
) -> None:
    if not precondition.rb_content_id:
        _raise_stale_rating(
            "Rekordbox", "<missing content id>", precondition.rb_rating, None
        )
    _check_rating(
        "Rekordbox",
        precondition.rb_content_id,
        precondition.rb_rating,
        _read_rb_rating(rb_db, precondition.rb_content_id),
    )
    if not precondition.djay_uuid:
        _raise_stale_rating("djay", "<missing uuid>", precondition.djay_rating, None)
    _check_rating(
        "djay",
        precondition.djay_uuid,
        precondition.djay_rating,
        _read_djay_rating(djay_db_path, precondition.djay_uuid),
    )


def _validate_preconditions(
    preconditions: list[_RatingPrecondition],
    *,
    rb_db_path: Path,
    djay_db_path: Path,
    scope: str = "all",
    rb_db: object | None = None,
) -> None:
    """Refuse a stale plan before any vendor writer is called."""
    selected = [p for p in preconditions if scope in ("all", p.target)]
    if not selected:
        return
    if not djay_db_path.is_file():
        detail = (
            "missing"
            if not djay_db_path.exists()
            else "not a regular file"
        )
        raise SafetyAbort(
            f"stale ratings diff: djay database is {detail} or unreadable at "
            f"{djay_db_path}; "
            "regenerate the ratings diff before writing."
        )
    if not (djay_db_path.stat().st_mode & 0o444):
        raise SafetyAbort(
            f"stale ratings diff: djay database is not readable at {djay_db_path}; "
            "regenerate the ratings diff before writing."
        )
    if not rb_db_path.is_file():
        detail = "missing" if not rb_db_path.exists() else "not a regular file"
        raise SafetyAbort(
            f"stale ratings diff: Rekordbox database is {detail} or unreadable at "
            f"{rb_db_path}; "
            "regenerate the ratings diff before writing."
        )
    if not (rb_db_path.stat().st_mode & 0o444):
        raise SafetyAbort(
            f"stale ratings diff: Rekordbox database is not readable at {rb_db_path}; "
            "regenerate the ratings diff before writing."
        )

    opened_here = rb_db is None
    if opened_here:
        from apps.shared.rekordbox_db import open_db

        try:
            rb_db = open_db(rb_db_path)
        except (
            OSError,
            RuntimeError,
            SQLAlchemyError,
            TypeError,
            ValueError,
        ) as exc:
            raise SafetyAbort(
                "stale ratings diff: Rekordbox database is unreadable; "
                "regenerate the ratings diff before writing."
            ) from exc
    try:
        with _rb_read_context(rb_db):
            for precondition in selected:
                _validate_rating_precondition(
                    precondition,
                    rb_db=rb_db,
                    djay_db_path=djay_db_path,
                )
    finally:
        if opened_here:
            with contextlib.suppress(
                OSError, RuntimeError, TypeError, SQLAlchemyError
            ):
                close = getattr(rb_db, "close", None)
                if callable(close):
                    close()


def _plan_rating_targets(
    rows: list[dict],
    only_tracks: set[str] | None,
    prefer: str = "newest",
) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Plan rating writes; refuse blank IDs and contradictory duplicate targets.

    Only rows whose ``field`` is exactly ``rating`` are planned (SYNC-12989).
    Report-only resolutions such as ``unmatched`` are skipped before rating
    validation: they deliberately carry an absent vendor cell and never become
    vendor targets.
    A vendor target (RB content ID or djay UUID) planned twice with the same
    rating is written once; planned twice with different ratings raises
    :class:`SafetyAbort` before either database is opened. Whitespace-only
    destination identifiers raise :class:`ValueError` before vendor access.
    Accepted rows missing the required destination identifier are not planned;
    provenance records them as ``refused_invalid_target``.
    """
    targets_rb: list[tuple[str, int]] = []
    targets_djay: list[tuple[str, int]] = []
    seen_rb: dict[str, int] = {}
    seen_djay: dict[str, int] = {}
    for precondition in _actionable_rating_preconditions(rows, only_tracks, prefer):
        if precondition.target == "djay":
            _add_rating_target(
                targets_djay,
                seen_djay,
                "djay uuid",
                precondition.djay_uuid,
                precondition.rb_rating,
            )
        else:
            _add_rating_target(
                targets_rb,
                seen_rb,
                "rekordbox content id",
                precondition.rb_content_id,
                precondition.djay_rating,
            )
    return targets_rb, targets_djay


def _add_rating_target(
    targets: list[tuple[str, int]],
    seen: dict[str, int],
    label: str,
    target_id: str,
    rating: int,
) -> None:
    """Append one target, refusing blank IDs and conflicting repeats."""
    key = str(target_id)
    if not key.strip():
        raise ValueError(f"whitespace-only {label} {key!r} in ratings diff")
    if key in seen:
        if seen[key] != rating:
            raise SafetyAbort(
                f"conflicting duplicate {label} {key} in ratings diff: "
                f"planned ratings {seen[key]} and {rating}"
            )
        return
    seen[key] = rating
    targets.append((key, rating))


def _row_provenance(
    row: dict, only_tracks: set[str] | None, prefer: str = "newest"
) -> dict[str, object]:
    """Describe the write decision for one ratings-diff row and why it was made.

    Mirrors :func:`_plan_rating_targets`: a row whose ``field`` is not
    ``rating`` is never written, and a ``conflict`` row that ``prefer``
    settles is a write from the preferred side (``resolution`` keeps the
    planned ``conflict`` so the record shows the policy made the call).
    The ``*_value_raw`` fields preserve the original diff cells, while the
    existing numeric fields describe the normalized planning semantics. For
    report-only rows, an absent vendor value is ``None`` rather than the
    distinct explicit unrated value ``0``.
    ``refused_invalid_target`` mirrors planning: ``accept_rb`` without a djay
    UUID or ``accept_djay`` without a Rekordbox content ID cannot be written.
    """
    rb_id = row.get("rb_content_id", "")
    djay_uuid = row.get("djay_uuid", "")
    row_id = djay_uuid or rb_id
    res = row.get("resolution", "")
    if res in _PLANNED_RESOLUTIONS:
        rb_val = _rating_int_provenance(row.get("rb_value"))
        djay_val = _rating_int_provenance(row.get("djay_value"))
    else:
        rb_val = _rating_int_lenient(row.get("rb_value"), field="rb_value", row_id=row_id)
        djay_val = _rating_int_lenient(row.get("djay_value"), field="djay_value", row_id=row_id)
    record: dict[str, object] = {
        "rb_content_id": rb_id,
        "djay_uuid": djay_uuid,
        "resolution": res,
        "rb_value_raw": row.get("rb_value"),
        "djay_value_raw": row.get("djay_value"),
        "rb_rating": rb_val,
        "djay_rating": djay_val,
        **match_provenance(row),
        "source": None,
        "target": None,
        "source_rating": None,
        "target_rating_before": None,
        "planned_target_rating": None,
    }
    planned = _resolve_with_prefer(res, rb_val, djay_val, prefer)
    if row.get("field") != "rating":
        record["decision"] = "skip"
    elif only_tracks is not None and djay_uuid not in only_tracks and rb_id not in only_tracks:
        record["decision"] = "filtered"
    elif planned == "accept_rb" and djay_uuid:
        record.update(
            decision="write", source="rekordbox", target="djay",
            source_rating=rb_val, target_rating_before=djay_val,
            planned_target_rating=rb_val,
        )
    elif planned == "accept_djay" and rb_id:
        record.update(
            decision="write", source="djay", target="rekordbox",
            source_rating=djay_val, target_rating_before=rb_val,
            planned_target_rating=djay_val,
        )
    elif (planned == "accept_rb" and not djay_uuid) or (
        planned == "accept_djay" and not rb_id
    ):
        record["decision"] = "refused_invalid_target"
    elif planned == "conflict":
        record["decision"] = "refused_conflict"
    else:
        record["decision"] = "skip"
    return record


def _write_provenance(
    out_path: Path,
    rows: list[dict],
    only_tracks: set[str] | None,
    *,
    prefer: str,
    state: _ApplyState,
    aborted: bool = False,
    abort_reason: str | None = None,
    planning_error: dict[str, str] | None = None,
) -> None:
    """Write the machine-readable per-decision ratings apply result artifact."""
    decisions = []
    for row in rows:
        record = _row_provenance(row, only_tracks, prefer)
        if record["decision"] == "write":
            if record["target"] == "djay":
                record["written"] = record["djay_uuid"] in state.written_djay
                execution_key = ("djay", str(record["djay_uuid"]))
            else:
                record["written"] = record["rb_content_id"] in state.written_rb
                execution_key = ("rekordbox", str(record["rb_content_id"]))
            if execution_key in state.execution:
                result = state.execution[execution_key]
                record["execution_status"] = result["status"]
                record["execution_reason"] = result["reason"]
        decisions.append(record)
    payload = {
        "kind": "ratings-apply-result",
        "version": 1,
        "prefer": prefer,
        "written": {
            "rekordbox": len(state.written_rb),
            "djay": len(state.written_djay),
        },
        "aborted": aborted,
        "abort_reason": abort_reason,
        "decisions": decisions,
    }
    if planning_error is not None:
        payload["planning_error"] = planning_error
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _write_bulk_abort_provenance(
    out_path: Path,
    rows: list[dict],
    only_tracks: set[str] | None,
    *,
    prefer: str,
    abort_reason: str,
) -> None:
    """Record a cautious-gate refusal without resolving or opening vendor paths."""
    state = _ApplyState(set(), set(), {})
    planning_error: dict[str, str] | None = None
    try:
        targets_rb, targets_djay = _plan_rating_targets(rows, only_tracks, prefer)
    except (ValueError, SafetyAbort) as exc:
        planning_error = {
            "type": type(exc).__name__,
            "message": str(exc),
        }
    else:
        state.execution = _pending_execution(targets_rb, targets_djay)
        _finalize_execution(state.execution, aborted=True)
    _write_provenance(
        out_path,
        rows,
        only_tracks,
        prefer=prefer,
        state=state,
        aborted=True,
        abort_reason=abort_reason,
        planning_error=planning_error,
    )


def _rb_rating_verifier(db, expected: dict[str, int]):
    def _verify(track_id: str, _unused: object = None) -> bool:
        return _verify_rb_rating(db, track_id, expected[str(track_id)])

    return _verify


def _djay_rating_verifier(db_path: Path, expected: dict[str, int]):
    def _verify(track_id: str, _unused: object = None) -> bool:
        return _verify_djay_rating(db_path, track_id, expected[str(track_id)])

    return _verify


def _set_execution(
    execution: ExecutionMap | None,
    vendor: str,
    target_id: str,
    status: str,
    reason: str,
) -> None:
    if execution is not None:
        execution[(vendor, str(target_id))] = {"status": status, "reason": reason}


def _pending_execution(
    targets_rb: list[tuple[str, int]], targets_djay: list[tuple[str, int]]
) -> ExecutionMap:
    return {
        (vendor, str(target_id)): {"status": "pending", "reason": ""}
        for vendor, targets in (("rekordbox", targets_rb), ("djay", targets_djay))
        for target_id, _rating in targets
    }


def _finalize_execution(
    execution: ExecutionMap,
    *,
    aborted: bool,
) -> None:
    for result in execution.values():
        if result["status"] == "pending":
            if aborted:
                result["status"] = "not_attempted"
                result["reason"] = "session_aborted"
            else:
                result["status"] = "failed"
                result["reason"] = "write_failed"


def _mark_rb_targets_failed(
    execution: ExecutionMap | None, target_ids: list[str]
) -> None:
    for target_id in target_ids:
        _set_execution(execution, "rekordbox", target_id, "failed", "write_failed")


def _stage_rb_rating_targets(
    db: object,
    targets_rb: list[tuple[str, int]],
    execution: ExecutionMap | None,
) -> None:
    """Stage and commit the all-or-nothing Rekordbox batch."""
    staged_ids: list[str] = []
    for content_id, rating in targets_rb:
        if not _write_rb_rating(db, content_id, rating):
            _set_execution(execution, "rekordbox", content_id, "failed", "write_failed")
            rollback = getattr(db, "rollback", None)
            if callable(rollback):
                try:
                    rollback()
                except (
                    AttributeError,
                    KeyError,
                    LookupError,
                    OSError,
                    RuntimeError,
                    sqlite3.Error,
                    TypeError,
                    ValueError,
                ) as rollback_error:
                    _mark_rb_targets_failed(execution, staged_ids)
                    raise SafetyAbort(
                        f"Rekordbox content row {content_id} not found and "
                        f"batch rollback failed: {rollback_error}"
                    ) from rollback_error
                for staged_id in staged_ids:
                    _set_execution(
                        execution,
                        "rekordbox",
                        staged_id,
                        "rolled_back",
                        "batch_rolled_back",
                    )
            else:
                _mark_rb_targets_failed(execution, staged_ids)
            raise SafetyAbort(
                f"Rekordbox content row {content_id} not found; "
                "batch aborted before commit."
            )
        staged_ids.append(str(content_id))
    try:
        db.commit()
    except (
        AttributeError,
        KeyError,
        LookupError,
        OSError,
        RuntimeError,
        sqlite3.Error,
        TypeError,
        ValueError,
    ):
        _mark_rb_targets_failed(execution, staged_ids)
        raise
    for content_id, _rating in targets_rb:
        _set_execution(
            execution,
            "rekordbox",
            content_id,
            "written_unverified",
            "verification_not_reached",
        )


def _apply_one_rb_rating_target(
    sess: LiveWriteSession,
    content_id: str,
    rating: int,
    execution: ExecutionMap | None,
) -> bool:
    try:
        with sess.per_track(content_id) as writer:
            writer.write(rating)
            verified = writer.verify_readback()
            if not verified:
                _set_execution(
                    execution, "rekordbox", content_id, "failed", "verify_failed"
                )
            else:
                writer.append_reverse(f"# revert RB rating for ContentID={content_id}")
    except SafetyAbort:
        if execution is not None:
            result = execution[("rekordbox", str(content_id))]
            if result["status"] == "written_unverified":
                _set_execution(
                    execution, "rekordbox", content_id, "failed", "verify_failed"
                )
        raise
    except (
        AttributeError,
        KeyError,
        LookupError,
        OSError,
        RuntimeError,
        sqlite3.Error,
        TypeError,
        ValueError,
    ):
        _set_execution(execution, "rekordbox", content_id, "failed", "write_failed")
        raise
    if verified:
        _set_execution(execution, "rekordbox", content_id, "verified", "")
    return verified


def _apply_rb_rating_targets(
    targets_rb: list[tuple[str, int]],
    *,
    rb_db_path: Path,
    flag_ok: bool,
    written_ids: set[str] | None = None,
    execution: ExecutionMap | None = None,
    preconditions: list[_RatingPrecondition] | None = None,
    djay_db_path: Path | None = None,
) -> int:
    from apps.shared.rekordbox_db import open_db

    written_rb = 0
    db = open_db(rb_db_path)
    try:
        # Rail 4: post-write verify is routed through the session's
        # verifier callback. Mapping per-track track_id -> expected
        # Rating so the callback can readback on demand.
        rb_expected: dict[str, int] = {
            str(cid): int(rating) for cid, rating in targets_rb
        }
        with LiveWriteSession(
            target="rekordbox",
            reason="SYNC-06 bulk ratings (RB side)",
            flag_ok=flag_ok,
            db_path=rb_db_path,
            verifier=_rb_rating_verifier(db, rb_expected),
        ) as sess:
            if preconditions:
                if djay_db_path is None:
                    raise SafetyAbort("rating freshness guard missing djay database path")
                _validate_preconditions(
                    preconditions,
                    rb_db_path=rb_db_path,
                    djay_db_path=djay_db_path,
                    rb_db=db,
                )
            # SYNC-12969: stage every row, then commit the batch ONCE. A
            # missing content row aborts before the commit so nothing lands.
            _stage_rb_rating_targets(db, targets_rb, execution)
            for content_id, rating in targets_rb:
                if _apply_one_rb_rating_target(sess, content_id, rating, execution):
                    written_rb += 1
                    if written_ids is not None:
                        written_ids.add(str(content_id))
    finally:
        with suppress(Exception):
            db.close()
    return written_rb


def _apply_one_djay_rating_target(
    sess: LiveWriteSession,
    uuid: str,
    rating: int,
    db_path: Path,
    execution: ExecutionMap | None,
    prior: int,
) -> bool:
    """Verify one committed djay target and retain the phase that failed."""
    phase = "verify"
    try:
        with sess.per_track(uuid) as writer:
            writer.write(rating)
            if not writer.verify_readback():
                _set_execution(execution, "djay", uuid, "failed", "verify_failed")
                return False
            phase = "reverse"
            writer.append_reverse(
                f"# revert djay rating for uuid={uuid} "
                f"({rating} -> {prior})\n"
                + _djay_reverse_command(db_path, uuid, prior)
            )
            writer.append_reverse_record(
                {
                    "target": "djay",
                    "field": "rating",
                    "track_id": uuid,
                    "prior": prior,
                    "new": int(rating),
                    "db_path": str(db_path),
                }
            )
    except SafetyAbort:
        _set_execution(execution, "djay", uuid, "failed", f"{phase}_failed")
        raise
    except _DJAY_OPERATION_ERRORS:
        _set_execution(execution, "djay", uuid, "failed", f"{phase}_failed")
        raise
    _set_execution(execution, "djay", uuid, "verified", "")
    return True


def _djay_expected_prior(
    target_id: str,
    *,
    preconditions: list[_RatingPrecondition] | None,
    rb_db_path: Path | None,
    djay_db_path: Path,
) -> int | None:
    target_preconditions = [p for p in (preconditions or []) if p.target == "djay" and p.djay_uuid == target_id]
    if not target_preconditions:
        return None
    if rb_db_path is None:
        raise SafetyAbort("rating freshness guard missing Rekordbox database path")
    _validate_preconditions(
        target_preconditions,
        rb_db_path=rb_db_path,
        djay_db_path=djay_db_path,
        scope="djay",
    )
    return target_preconditions[0].djay_rating


def _raise_djay_stage_failure(target_id: str, error: BaseException) -> None:
    raise SafetyAbort(f"djay rating batch staging failed for {target_id}: {error}") from error


def _raise_djay_missing_stage(target_id: str) -> None:
    raise SafetyAbort(
        f"djay mediaItemUserData row {target_id} could not be staged; "
        "batch aborted before commit."
    )


def _stage_one_djay_rating_target(
    con: sqlite3.Connection,
    target_id: str,
    rating: int,
    *,
    execution: ExecutionMap | None,
    preconditions: list[_RatingPrecondition] | None,
    rb_db_path: Path | None,
    djay_db_path: Path,
) -> int:
    try:
        expected_prior = _djay_expected_prior(target_id, preconditions=preconditions,
                                              rb_db_path=rb_db_path, djay_db_path=djay_db_path)
        prior = _stage_djay_rating(con, target_id, rating, expected_prior=expected_prior)
    except SafetyAbort:
        _set_execution(execution, "djay", target_id, "failed", "write_failed")
        raise
    except _DJAY_OPERATION_ERRORS as exc:
        _set_execution(execution, "djay", target_id, "failed", "write_failed")
        _raise_djay_stage_failure(target_id, exc)
    if prior is None:
        _set_execution(execution, "djay", target_id, "failed", "write_failed")
        _raise_djay_missing_stage(target_id)
    return prior


def _stage_djay_rating_targets(
    targets_djay: list[tuple[str, int]],
    *,
    djay_db_path: Path,
    execution: ExecutionMap | None,
    preconditions: list[_RatingPrecondition] | None,
    rb_db_path: Path | None,
) -> dict[str, int]:
    from apps.sync.djay_rating_batch import stage_djay_rating_targets

    def stage_target(con: sqlite3.Connection, target_id: str, rating: int) -> int:
        return _stage_one_djay_rating_target(
            con,
            target_id,
            rating,
            execution=execution,
            preconditions=preconditions,
            rb_db_path=rb_db_path,
            djay_db_path=djay_db_path,
        )

    def set_execution(vendor: str, target_id: str, status: str, reason: str) -> None:
        _set_execution(execution, vendor, target_id, status, reason)

    return stage_djay_rating_targets(
        targets_djay,
        db_path=djay_db_path,
        stage_target=stage_target,
        set_execution=set_execution,
    )


def _apply_djay_rating_targets(
    targets_djay: list[tuple[str, int]],
    *,
    djay_db_path: Path,
    flag_ok: bool,
    written_ids: set[str] | None = None,
    execution: ExecutionMap | None = None,
    preconditions: list[_RatingPrecondition] | None = None,
    rb_db_path: Path | None = None,
) -> int:
    written_djay = 0
    djay_expected: dict[str, int] = {
        str(uuid): int(rating) for uuid, rating in targets_djay
    }
    with LiveWriteSession(
        target="djay",
        reason="SYNC-06 bulk ratings (djay side)",
        flag_ok=flag_ok,
        db_path=djay_db_path,
        verifier=_djay_rating_verifier(djay_db_path, djay_expected),
    ) as sess:
        if preconditions:
            if rb_db_path is None:
                raise SafetyAbort("rating freshness guard missing Rekordbox database path")
            _validate_preconditions(
                preconditions,
                rb_db_path=rb_db_path,
                djay_db_path=djay_db_path,
                scope="djay",
            )
        for uuid, _rating in targets_djay:
            _set_execution(execution, "djay", uuid, "pending", "")
        priors = _stage_djay_rating_targets(
            targets_djay,
            djay_db_path=djay_db_path,
            execution=execution,
            preconditions=preconditions,
            rb_db_path=rb_db_path,
        )
        for uuid, rating in targets_djay:
            if _apply_one_djay_rating_target(
                sess,
                uuid,
                rating,
                djay_db_path,
                execution,
                prior=priors[str(uuid)],
            ):
                written_djay += 1
                if written_ids is not None:
                    written_ids.add(str(uuid))
    return written_djay


def live_run(
    rows: list[dict],
    *,
    rb_db_path: Path,
    djay_db_path: Path,
    only_tracks: set[str] | None = None,
    flag_ok: bool = False,
    prefer: str = "newest",
    provenance_out: Path | None = None,
) -> int:
    # Note: rb_db_path and djay_db_path are REQUIRED (no defaults). The
    # previous signature defaulted to the WORKING-copy paths, which meant a
    # caller that forgot to route --live through _live_rb_db_path /
    # _live_djay_db_path would silently operate on the working copy even
    # when the user asked for --live. That was issue #1 (Phase 2 [I1]).
    # Keeping these required turns the footgun into an immediate TypeError.
    # ``prefer`` settles planned ``conflict`` rows (rb / djay); ``newest``
    # leaves them unwritten because the diff CSV has no timestamps.
    written_rb_ids: set[str] = set()
    written_djay_ids: set[str] = set()
    state = _ApplyState(written_rb_ids, written_djay_ids, {})
    try:
        targets_rb, targets_djay = _plan_rating_targets(rows, only_tracks, prefer)
    except (ValueError, SafetyAbort) as exc:
        if provenance_out is not None:
            _write_provenance(
                provenance_out,
                rows,
                only_tracks,
                prefer=prefer,
                state=state,
                planning_error={
                    "type": type(exc).__name__,
                    "message": str(exc),
                },
            )
        raise
    execution = _pending_execution(targets_rb, targets_djay)
    state.execution = execution
    written_rb = 0
    written_djay = 0
    try:
        preconditions = _actionable_rating_preconditions(rows, only_tracks, prefer)
        from apps.sync.safety import assert_target_not_running

        if targets_rb:
            assert_target_not_running("rekordbox")
        if targets_djay:
            assert_target_not_running("djay")
        _validate_preconditions(
            preconditions,
            rb_db_path=rb_db_path,
            djay_db_path=djay_db_path,
        )
        if targets_rb:
            written_rb = _apply_rb_rating_targets(
                targets_rb,
                rb_db_path=rb_db_path,
                flag_ok=flag_ok,
                written_ids=written_rb_ids,
                execution=execution,
                preconditions=preconditions,
                djay_db_path=djay_db_path,
            )
        if targets_djay:
            written_djay = _apply_djay_rating_targets(
                targets_djay,
                djay_db_path=djay_db_path,
                flag_ok=flag_ok,
                written_ids=written_djay_ids,
                execution=execution,
                preconditions=preconditions,
                rb_db_path=rb_db_path,
            )
    except SafetyAbort as exc:
        _finalize_execution(execution, aborted=True)
        if provenance_out is not None:
            try:
                _write_provenance(
                    provenance_out,
                    rows,
                    only_tracks,
                    prefer=prefer,
                    state=state,
                    aborted=True,
                    abort_reason=str(exc),
                )
            except (OSError, TypeError, ValueError) as artifact_error:
                print(
                    f"[apply_ratings] failed to write abort provenance: {artifact_error}",
                    file=sys.stderr,
                )
        raise
    _finalize_execution(execution, aborted=False)
    if provenance_out is not None:
        _write_provenance(
            provenance_out,
            rows,
            only_tracks,
            prefer=prefer,
            state=state,
            aborted=False,
            abort_reason=None,
        )
    print(
        f"[apply_ratings] wrote rb={written_rb} djay={written_djay} "
        f"of {len(targets_rb) + len(targets_djay)} planned"
    )
    # SYNC-12971: a skipped or unverified planned write is a failure, so
    # shell automation cannot read partial application as success.
    if written_rb + written_djay < len(targets_rb) + len(targets_djay):
        print("[apply_ratings] some planned writes did not verify", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="apps.sync.apply_ratings")
    parser.add_argument(
        "--diff-csv",
        type=Path,
        default=paths.DATA_DIR / "sync" / "ratings-diff.csv",
    )
    parser.add_argument("--live", action="store_true")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--bulk", action="store_true")
    selection.add_argument("--tracks", type=str, default="")
    parser.add_argument(
        "--i-understand-the-risks",
        dest="i_understand_the_risks",
        action="store_true",
    )
    parser.add_argument(
        "--prefer",
        choices=["rb", "djay", "newest"],
        default="newest",
        help=(
            "Side that wins a planned ratings conflict. 'newest' leaves "
            "conflicts unwritten (the diff CSV has no timestamps)."
        ),
    )
    parser.add_argument(
        "--provenance-out",
        type=Path,
        default=paths.DATA_DIR / "sync" / "ratings-apply-result.json",
        help="Per-decision rating write provenance artifact (live runs).",
    )
    parser.add_argument(
        "--skip-cautious-check",
        action="store_true",
        help=(
            "P04-03: skip the dry-run->cautious->bulk sequencing check. "
            "Only use after documenting why the cautious stage was skipped."
        ),
    )
    raw_argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    if args.bulk and any(
        token == "--tracks" or token.startswith("--tracks=")
        for token in raw_argv
    ):
        parser.error("argument --tracks: not allowed with argument --bulk")

    try:
        require_diff_columns(args.diff_csv, RATINGS_DIFF_REQUIRED_COLUMNS)
    except DiffSchemaError as e:
        print(f"[apply_ratings] SafetyAbort: {e}", file=sys.stderr)
        return 3

    if args.live and not args.i_understand_the_risks:
        print(
            "ERROR: --live requires --i-understand-the-risks.",
            file=sys.stderr,
        )
        return 2

    rows = load_diff_rows(args.diff_csv)
    if not args.live:
        return dry_run(rows)

    only_tracks: set[str] | None = None
    if args.tracks:
        only_tracks = {t.strip() for t in args.tracks.split(",") if t.strip()}

    if not args.bulk and not only_tracks:
        print(
            "ERROR: live non-bulk apply requires a non-empty --tracks selection "
            "(or use --bulk after a cautious pass).",
            file=sys.stderr,
        )
        return 2

    # P04-03: enforce dry-run -> cautious -> bulk. Cautious runs are
    # identified by --tracks=... (a non-empty filter); bulk runs require a
    # prior cautious success stamp.
    from apps.sync.safety import (
        mark_cautious_success,
        require_cautious_before_bulk,
    )
    if args.bulk:
        try:
            require_cautious_before_bulk(
                "apply_ratings", override=args.skip_cautious_check
            )
        except SafetyAbort as e:
            print(f"[apply_ratings] SafetyAbort: {e}", file=sys.stderr)
            try:
                _write_bulk_abort_provenance(
                    args.provenance_out,
                    rows,
                    only_tracks,
                    prefer=args.prefer,
                    abort_reason=str(e),
                )
            except (OSError, TypeError, ValueError) as artifact_error:
                print(
                    f"[apply_ratings] failed to write abort provenance: {artifact_error}",
                    file=sys.stderr,
                )
            return 3

    try:
        rc = live_run(
            rows,
            only_tracks=only_tracks,
            flag_ok=args.i_understand_the_risks,
            prefer=args.prefer,
            provenance_out=args.provenance_out,
            rb_db_path=_live_rb_db_path(args.live),
            djay_db_path=_live_djay_db_path(args.live),
        )
    except SafetyAbort as e:
        print(f"[apply_ratings] SafetyAbort: {e}", file=sys.stderr)
        return 3

    if rc == 0 and only_tracks and not args.bulk:
        mark_cautious_success("apply_ratings")
    return rc


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = ["dry_run", "live_run", "main"]
