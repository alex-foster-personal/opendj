"""Shared service layer for Rekordbox <-> djay Pro sync (SYNC-01..06).

HTTP routes under ``/api/v1/rb-djay-sync`` and ``python -m apps.sync`` call
these functions directly. Nothing here shells out to a CLI.

Writeback classification for plan/diff ``open_db()`` paths lives in
``tests/test_rekordbox_writeback_surfaces.py`` (``READ_ONLY_DB_HANDLES`` and
``IMPORT_DIRECTION_ONLY``); live apply surfaces guard here via
``rekordbox_writeback.WRITE_SURFACES``.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Literal

from apps.shared import paths
from apps.shared.rekordbox_writeback import (
    RekordboxWritebackDisabled,
    require_writeback_enabled,
    writeback_enabled,
)
from apps.sync.diff_csv import load_diff_rows
from apps.sync.djay_sync_common import MAX_OPS_BEFORE_ABORT, RbDjaySyncError  # noqa: F401
from apps.sync.djay_sync_playlists import (  # noqa: F401
    _playlist_apply_summary,
    _resolve_stable_id,
    playlist_rb_djay_diff,
    run_playlist_apply,
    run_playlist_plan,
)
from apps.sync.playlist_apply import PlaylistApplyError, _load_plan  # noqa: F401

SYNC_DIR = paths.DATA_DIR / "sync"
DEFAULT_MATCHES = SYNC_DIR / "matches.csv"
DEFAULT_PLAN_PATH = SYNC_DIR / "playlist-plan.json"
HTTP_PLAYLIST_APPLY_SURFACE = "http.rb_djay_sync.playlists.apply"
HTTP_ANALYSIS_APPLY_SURFACE = "http.rb_djay_sync.analysis.apply"
HTTP_RATINGS_APPLY_SURFACE = "http.rb_djay_sync.ratings.apply"
HTTP_CUES_APPLY_SURFACE = "http.rb_djay_sync.cues.apply"


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def fingerprint_capability() -> dict[str, Any]:
    """Probe chromaprint without importing apps.sync.fingerprint at module level."""
    try:
        import acoustid  # noqa: PLC0415
    except Exception:
        return {
            "fingerprint_available": False,
            "reason": "pyacoustid/acoustid is not installed in this runtime",
        }
    if not hasattr(acoustid, "fingerprint_file"):
        return {
            "fingerprint_available": False,
            "reason": "acoustid import succeeded but fingerprint backend is unavailable",
        }
    return {"fingerprint_available": True, "reason": None}


def get_status() -> dict[str, Any]:
    """Return DB paths, artefact freshness, fingerprint capability, writeback gate."""
    artefacts = {
        name: {"path": str(path), "mtime": _mtime(path)}
        for name, path in {
            "matches.csv": SYNC_DIR / "matches.csv",
            "playlist-plan.json": SYNC_DIR / "playlist-plan.json",
            "analysis-diff.csv": SYNC_DIR / "analysis-diff.csv",
            "ratings-diff.csv": SYNC_DIR / "ratings-diff.csv",
            "ratings-apply-result.json": SYNC_DIR / "ratings-apply-result.json",
            "cue-diff.csv": SYNC_DIR / "cue-diff.csv",
        }.items()
    }
    fp = fingerprint_capability()
    return {
        "rekordbox_live_db": str(paths.REKORDBOX_LIVE_DB),
        "rekordbox_working_db": str(paths.REKORDBOX_WORKING_DB),
        "djay_live_db": str(paths.DJAY_LIVE_DB),
        "djay_working_db": str(paths.DJAY_WORKING_DB),
        "sync_dir": str(SYNC_DIR),
        "artefacts": artefacts,
        "fingerprint_available": fp["fingerprint_available"],
        "fingerprint_reason": fp.get("reason"),
        "writeback_enabled": writeback_enabled(),
        "ratings_diff": ratings_diff_summary(SYNC_DIR / "ratings-diff.csv"),
    }


def ratings_diff_summary(csv_path: Path) -> dict[str, Any]:
    """Count pending ratings-diff rows by resolution, read-only, naming a malformed CSV."""
    summary: dict[str, Any] = {
        "present": csv_path.exists(),
        "row_count": 0,
        "by_resolution": {},
        "error": None,
    }
    if not summary["present"]:
        return summary
    counts: Counter[str] = Counter()
    try:
        with csv_path.open("r", newline="", encoding="utf-8") as fp:
            reader = csv.DictReader(fp)
            if "resolution" not in (reader.fieldnames or []):
                summary["error"] = "ratings-diff.csv has no resolution column"
                return summary
            for line_no, row in enumerate(reader, start=2):
                if None in row:
                    summary["error"] = f"ratings-diff.csv line {line_no} has extra fields"
                    return summary
                counts[row.get("resolution") or ""] += 1
    except (csv.Error, UnicodeDecodeError, OSError) as exc:
        summary["error"] = f"ratings-diff.csv unreadable: {exc}"
        return summary
    summary["row_count"] = sum(counts.values())
    summary["by_resolution"] = dict(counts)
    return summary


def ensure_djay_working_copy() -> Path:
    target = paths.DJAY_WORKING_DB
    if target.exists():
        return target
    copied = paths.copy_live_dbs()
    resolved = copied.get("djay")
    if resolved is None or not Path(resolved).exists():
        raise RbDjaySyncError(
            f"djay working DB missing at {target} and live DB "
            f"{paths.DJAY_LIVE_DB} is absent",
            code="RB_DJAY_DB_MISSING",
        )
    return Path(resolved)


def list_djay_playlists() -> list[dict[str, Any]]:
    from apps.shared.djay_db import iter_playlists  # noqa: PLC0415

    db_path = ensure_djay_working_copy()
    return [
        {
            "uuid": pl.uuid,
            "name": pl.name,
            "track_count": len(pl.track_uuids),
            "track_uuids": list(pl.track_uuids),
        }
        for pl in iter_playlists(db_path)
    ]


def run_match(
    *,
    out_dir: Path | None = None,
    use_fingerprint: bool = False,
) -> dict[str, Any]:
    from apps.audit import match_rb_djay  # noqa: PLC0415

    if use_fingerprint:
        fp = fingerprint_capability()
        if not fp["fingerprint_available"]:
            raise RbDjaySyncError(
                fp.get("reason") or "fingerprint backend unavailable",
                code="FINGERPRINT_UNAVAILABLE",
            )
    resolved_out = out_dir or SYNC_DIR
    resolved_out.mkdir(parents=True, exist_ok=True)
    result = match_rb_djay.run(out_dir=resolved_out, use_fingerprint=use_fingerprint)
    matches_csv = resolved_out / "matches.csv"
    return {
        "matches_csv": str(matches_csv),
        "stats": dict(result.stats),
        "matched": len(result.matched),
        "review": len(result.review),
        "rb_only": len(result.rb_only),
        "djay_only": len(result.djay_only),
    }


def unmatched_rating_rows(
    rb_ratings: dict[str, int],
    djay_ratings: dict[str, int],
    pairs: list[tuple[str, str]],
) -> list[Any]:
    """Return no-write ratings-diff rows for rated tracks with no matched pair (SYNC-12985)."""
    from apps.audit.sync_diff import DiffRow
    from apps.sync.ratings import unmatched_rating_diffs

    return [
        DiffRow(
            rb_content_id=d.rb_id,
            djay_uuid=d.djay_uuid,
            field="rating",
            rb_value=str(d.rb_rating) if d.rb_id else "",
            djay_value=str(d.djay_rating) if d.djay_uuid else "",
            resolution="unmatched",
            action_hint="skip (no match)",
        )
        for d in unmatched_rating_diffs(rb_ratings, djay_ratings, pairs)
    ]


def run_metadata_plan(
    *,
    matches_path: Path | None = None,
    min_confidence: float = 0.70,
    prefer: Literal["rekordbox", "djay", "newest", "rb"] = "newest",
    include_cues: bool = False,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    from apps.audit import sync_diff  # noqa: PLC0415
    from apps.shared.djay_db import iter_analysis as djay_iter_analysis  # noqa: PLC0415
    from apps.shared.djay_db import iter_tracks as djay_iter_tracks  # noqa: PLC0415
    from apps.shared.rekordbox_db import iter_analysis as rb_iter_analysis  # noqa: PLC0415
    from apps.shared.rekordbox_db import iter_tracks as rb_iter_tracks  # noqa: PLC0415
    from apps.shared.rekordbox_db import open_db  # noqa: PLC0415

    resolved_matches = matches_path or DEFAULT_MATCHES
    if not resolved_matches.exists():
        raise RbDjaySyncError(
            f"matches.csv missing: {resolved_matches}",
            code="MATCHES_CSV_MISSING",
        )
    resolved_out = out_dir or SYNC_DIR
    resolved_out.mkdir(parents=True, exist_ok=True)

    djay_path = ensure_djay_working_copy()
    rb_db = open_db()
    try:
        rb_analysis = {a.uuid_or_id: a for a in rb_iter_analysis(rb_db)}
        rb_tracks = list(rb_iter_tracks(rb_db))
        rb_ratings = {str(t.id): (t.rating or 0) for t in rb_tracks}
        rb_rating_mtimes = {str(t.id): getattr(t, "updated_at", None) for t in rb_tracks}
    finally:
        try:
            rb_db.close()
        except Exception:
            pass

    djay_analysis = {a.uuid_or_id: a for a in djay_iter_analysis(djay_path)}
    djay_tracks = list(djay_iter_tracks(djay_path))
    djay_ratings = {t.uuid: (t.rating or 0) for t in djay_tracks}
    djay_rating_mtimes = {t.uuid: getattr(t, "modified_at", None) for t in djay_tracks}
    pairs = list(
        sync_diff.iter_match_pairs(resolved_matches, min_confidence=min_confidence)
    )
    resolved_prefer = "rb" if prefer == "rekordbox" else prefer
    analysis_rows, rating_rows = sync_diff.build_analysis_diff(
        rb_analysis,
        djay_analysis,
        rb_ratings,
        djay_ratings,
        pairs,
        prefer=resolved_prefer,
        rb_rating_modified_by_id=rb_rating_mtimes,
        djay_rating_modified_by_uuid=djay_rating_mtimes,
    )
    rating_rows.extend(unmatched_rating_rows(rb_ratings, djay_ratings, pairs))
    analysis_csv = resolved_out / "analysis-diff.csv"
    ratings_csv = resolved_out / "ratings-diff.csv"
    sync_diff.write_diff_csv(analysis_rows, analysis_csv)
    sync_diff.write_diff_csv(rating_rows, ratings_csv)

    cue_csv: str | None = None
    cue_row_count = 0
    if include_cues:
        cue_result = run_cues_plan(
            matches_path=resolved_matches,
            min_confidence=min_confidence,
            out_dir=resolved_out,
        )
        cue_csv = cue_result["cue_diff_csv"]
        cue_row_count = cue_result["row_count"]

    return {
        "analysis_diff_csv": str(analysis_csv),
        "ratings_diff_csv": str(ratings_csv),
        "analysis_row_count": len(analysis_rows),
        "ratings_row_count": len(rating_rows),
        "analysis_summary": sync_diff.summarise(analysis_rows),
        "ratings_summary": sync_diff.summarise(rating_rows),
        "cue_diff_csv": cue_csv,
        "cue_row_count": cue_row_count,
    }


def run_cues_plan(
    *,
    matches_path: Path | None = None,
    min_confidence: float = 0.70,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    from apps.audit import cue_comparison  # noqa: PLC0415
    from apps.shared.rekordbox_db import open_db  # noqa: PLC0415

    resolved_matches = matches_path or DEFAULT_MATCHES
    if not resolved_matches.exists():
        raise RbDjaySyncError(
            f"matches.csv missing: {resolved_matches}",
            code="MATCHES_CSV_MISSING",
        )
    resolved_out = out_dir or SYNC_DIR
    resolved_out.mkdir(parents=True, exist_ok=True)
    djay_path = ensure_djay_working_copy()
    rb_db = open_db()
    try:
        rows = cue_comparison.build_diff_rows(
            resolved_matches,
            rb_db,
            djay_path,
            min_confidence=min_confidence,
        )
    finally:
        try:
            rb_db.close()
        except Exception:
            pass
    cue_csv = resolved_out / "cue-diff.csv"
    cue_comparison.write_diff_csv(rows, cue_csv)
    return {
        "cue_diff_csv": str(cue_csv),
        "row_count": len(rows),
    }


def _summarise_csv_rows(rows: list[dict]) -> dict[str, dict[str, int]]:
    per_field: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        per_field[row.get("field", "rating")][row.get("resolution", "")] += 1
    return {field: dict(counts) for field, counts in per_field.items()}


def run_cues_apply(
    *,
    dry_run: bool = True,
    diff_csv: Path | None = None,
    live: bool = False,
    cautious: bool = False,
    bulk: bool = False,
    tracks: list[str] | None = None,
    i_understand_the_risks: bool = False,
) -> dict[str, Any]:
    from apps.sync import apply_cues  # noqa: PLC0415

    resolved_csv = diff_csv or (SYNC_DIR / "cue-diff.csv")
    rows = load_diff_rows(resolved_csv)
    if live and not i_understand_the_risks:
        raise RbDjaySyncError(
            "live cue apply requires i_understand_the_risks=true",
            code="LIVE_WRITE_REFUSED",
        )
    if dry_run or not live:
        return {
            "dry_run": True,
            "row_count": len(rows),
            "summary": {
                "djay_only_cues_add_to_rb": sum(
                    1 for r in rows if r.get("djay_only_positions")
                ),
                "rb_only_cues_add_to_djay": sum(
                    1 for r in rows if r.get("rb_only_positions")
                ),
                "conflicts": sum(1 for r in rows if r.get("conflicting_positions")),
            },
            "live_write_note": (
                "apply_cues live path is a safety scaffold only; cue bytes are not written (known issue D3)"
            ),
        }
    try:
        require_writeback_enabled("http.rb_djay_sync.cues.apply")
    except RekordboxWritebackDisabled as exc:
        raise RbDjaySyncError(exc.message, code="WRITEBACK_DISABLED") from exc
    only_tracks = set(tracks) if tracks else None
    apply_cues.live_run(
        rows,
        only_tracks=only_tracks,
        flag_ok=i_understand_the_risks,
        cautious=cautious,
        bulk=bulk,
    )
    return {
        "dry_run": False,
        "row_count": len(rows),
        "live_write_note": (
            "apply_cues live path exercised safety harness only; cue bytes were not written (known issue D3)"
        ),
    }


def run_analysis_apply(
    *,
    dry_run: bool = True,
    diff_csv: Path | None = None,
    live: bool = False,
    fields: list[str] | None = None,
    i_understand_the_risks: bool = False,
) -> dict[str, Any]:
    from apps.sync import apply_analysis  # noqa: PLC0415

    resolved_csv = diff_csv or (SYNC_DIR / "analysis-diff.csv")
    rows = load_diff_rows(resolved_csv)
    if live and not i_understand_the_risks:
        raise RbDjaySyncError(
            "live analysis apply requires i_understand_the_risks=true",
            code="LIVE_WRITE_REFUSED",
        )
    if dry_run or not live:
        return {
            "dry_run": True,
            "row_count": len(rows),
            "summary": _summarise_csv_rows(rows),
        }
    try:
        require_writeback_enabled("http.rb_djay_sync.analysis.apply")
    except RekordboxWritebackDisabled as exc:
        raise RbDjaySyncError(exc.message, code="WRITEBACK_DISABLED") from exc
    field_set = set(fields) if fields else None
    from apps.shared.rekordbox_db import open_db  # noqa: PLC0415
    from apps.sync.analysis_csv_live import live_run  # noqa: PLC0415

    try:
        rc = live_run(
            rows,
            fields=field_set,
            flag_ok=i_understand_the_risks,
            rb_db_path=paths.REKORDBOX_LIVE_DB,
            djay_db_path=paths.DJAY_LIVE_DB,
            open_rb_db=open_db,
        )
    except (
        apply_analysis.UnsupportedRbFieldError,
        apply_analysis.UnsupportedDjayFieldError,
    ) as exc:
        raise RbDjaySyncError(str(exc), code="UNSUPPORTED_FIELD") from exc
    return {"dry_run": False, "exit_code": rc, "row_count": len(rows)}


def run_ratings_apply(
    *,
    dry_run: bool = True,
    diff_csv: Path | None = None,
    live: bool = False,
    cautious: bool = False,
    bulk: bool = False,
    tracks: list[str] | None = None,
    i_understand_the_risks: bool = False,
    prefer: str = "newest",
) -> dict[str, Any]:
    """Dry-run or live ratings apply through the CLI's dry-run, cautious, bulk sequence.

    ``prefer`` is the CLI's ``--prefer``: ``rb`` or ``djay`` settles planned
    ``conflict`` rows from that side; ``newest`` leaves them unwritten.

    Safety refusals raise typed ``RbDjaySyncError`` codes: ``LIVE_WRITE_REFUSED``
    (no acknowledgement), ``WRITEBACK_DISABLED``, ``SAFETY_ABORT`` (a live-write
    rail refused, e.g. Rekordbox is running, or the cautious-then-bulk staging
    was not followed), ``LIVE_APPLY_INCOMPLETE`` (SYNC-12971: ``live_run`` exited
    nonzero because a planned write was skipped or failed readback).
    """
    from apps.sync import apply_ratings  # noqa: PLC0415
    from apps.sync.safety import (
        SafetyAbort,
        mark_cautious_success,
        require_cautious_before_bulk,
    )

    resolved_csv = diff_csv or (SYNC_DIR / "ratings-diff.csv")
    rows = load_diff_rows(resolved_csv)
    if live and not i_understand_the_risks:
        raise RbDjaySyncError(
            "live ratings apply requires i_understand_the_risks=true",
            code="LIVE_WRITE_REFUSED",
        )
    if dry_run or not live:
        return {
            "dry_run": True,
            "row_count": len(rows),
            "summary": dict(Counter(r.get("resolution", "") for r in rows)),
        }
    try:
        require_writeback_enabled("http.rb_djay_sync.ratings.apply")
    except RekordboxWritebackDisabled as exc:
        raise RbDjaySyncError(exc.message, code="WRITEBACK_DISABLED") from exc
    only_tracks = set(tracks) if tracks else None
    if cautious == bulk:
        raise RbDjaySyncError(
            "live ratings apply needs exactly one of cautious or bulk",
            code="SAFETY_ABORT",
        )
    if cautious and not only_tracks:
        raise RbDjaySyncError(
            "cautious ratings apply requires selected tracks",
            code="SAFETY_ABORT",
        )
    try:
        if bulk:
            require_cautious_before_bulk("apply_ratings")
        rc = apply_ratings.live_run(
            rows,
            rb_db_path=paths.REKORDBOX_LIVE_DB,
            djay_db_path=paths.DJAY_LIVE_DB,
            only_tracks=only_tracks,
            flag_ok=i_understand_the_risks,
            prefer=prefer,
        )
    except SafetyAbort as exc:
        raise RbDjaySyncError(str(exc), code="SAFETY_ABORT") from exc
    if rc != 0:
        raise RbDjaySyncError(
            "one or more planned rating writes did not verify",
            code="LIVE_APPLY_INCOMPLETE",
        )
    if cautious:
        mark_cautious_success("apply_ratings")
    return {
        "dry_run": False,
        "row_count": len(rows),
        "stage": "cautious" if cautious else "bulk",
        "exit_code": 0,
    }


__all__ = [
    "HTTP_ANALYSIS_APPLY_SURFACE",
    "HTTP_CUES_APPLY_SURFACE",
    "HTTP_PLAYLIST_APPLY_SURFACE",
    "HTTP_RATINGS_APPLY_SURFACE",
    "RbDjaySyncError",
    "fingerprint_capability",
    "get_status",
    "list_djay_playlists",
    "playlist_rb_djay_diff",
    "ratings_diff_summary",
    "run_analysis_apply",
    "run_cues_apply",
    "run_cues_plan",
    "run_match",
    "run_metadata_plan",
    "run_playlist_apply",
    "run_playlist_plan",
    "run_ratings_apply",
    "unmatched_rating_rows",
]
