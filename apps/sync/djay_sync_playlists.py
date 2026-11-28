"""Playlist planning, preview, and diff operations for Rekordbox <-> djay sync."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from apps.shared import paths
from apps.sync.djay_sync_common import MAX_OPS_BEFORE_ABORT, RbDjaySyncError
from apps.sync.playlist_apply import PlaylistApplyError, _load_plan


def run_playlist_plan(
    *,
    matches_path: Path | None = None,
    only_playlists: list[str] | None = None,
    max_ops: int = MAX_OPS_BEFORE_ABORT,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    from apps.sync.djay_sync_service import DEFAULT_MATCHES, SYNC_DIR
    from apps.sync.playlist_diff import (
        generate_plan,
        write_diff_md,
        write_patch_csv,
        write_plan_json,
    )

    resolved_matches = matches_path or DEFAULT_MATCHES
    if not resolved_matches.exists():
        raise RbDjaySyncError(
            f"matches.csv missing: {resolved_matches}",
            code="MATCHES_CSV_MISSING",
        )
    only_set = set(only_playlists) if only_playlists else None
    plan = generate_plan(
        rb_db_path=None,
        djay_db_path=None,
        matches_path=resolved_matches,
        only_playlists=only_set,
    )
    op_total = sum(len(op.adds) + len(op.removes) + (1 if op.op == "create" else 0) for op in plan.playlists)
    if op_total > max_ops:
        raise RbDjaySyncError(
            f"plan contains {op_total} ops (> max_ops={max_ops})",
            code="PLAN_TOO_LARGE",
        )
    resolved_out = out_dir or SYNC_DIR
    resolved_out.mkdir(parents=True, exist_ok=True)
    plan_json = resolved_out / "playlist-plan.json"
    patch_csv = resolved_out / "playlist-patch.csv"
    diff_md = resolved_out / "playlist-diff.md"
    write_plan_json(plan, plan_json)
    write_patch_csv(plan, patch_csv)
    write_diff_md(plan, diff_md)
    totals = Counter(op.op for op in plan.playlists)
    return {
        "plan_path": str(plan_json),
        "patch_csv": str(patch_csv),
        "diff_md": str(diff_md),
        "op_total": op_total,
        "summary": {
            "create": totals.get("create", 0),
            "update": totals.get("update", 0),
            "noop": totals.get("noop", 0),
            "djay_only_playlists": len(plan.djay_only),
            "membership_adds": sum(len(op.adds) for op in plan.playlists),
            "membership_removes": sum(len(op.removes) for op in plan.playlists),
        },
    }


def _playlist_apply_summary(plan: dict, playlist_filter: set[str] | None) -> dict[str, Any]:
    totals = Counter()
    per_playlist: list[dict[str, Any]] = []
    for op in plan.get("playlists", []):
        name = op.get("rb_name", "")
        if playlist_filter is not None and name not in playlist_filter:
            continue
        totals[op.get("op", "noop")] += 1
        per_playlist.append(
            {
                "rb_name": name,
                "op": op.get("op"),
                "adds": len(op.get("adds", [])),
                "removes": len(op.get("removes", [])),
                "reordered": bool(op.get("reordered")),
            }
        )
    return {
        "dry_run": True,
        "totals": dict(totals),
        "playlists": per_playlist,
    }


def run_playlist_apply(
    *,
    dry_run: bool = True,
    plan_path: Path | None = None,
    playlists: list[str] | None = None,
    bulk: bool = False,
    live: bool = False,
    i_understand_the_risks: bool = False,
    allow_broken: bool = False,
) -> dict[str, Any]:
    from apps.sync.djay_sync_service import DEFAULT_PLAN_PATH

    if live and not i_understand_the_risks:
        raise RbDjaySyncError(
            "live playlist apply requires i_understand_the_risks=true",
            code="LIVE_WRITE_REFUSED",
        )
    if playlists and bulk:
        raise RbDjaySyncError(
            "playlists and bulk are mutually exclusive",
            code="RB_DJAY_SYNC_ERROR",
        )
    resolved_plan = plan_path or DEFAULT_PLAN_PATH
    try:
        plan = _load_plan(resolved_plan)
    except PlaylistApplyError as exc:
        raise RbDjaySyncError(str(exc), code="RB_DJAY_SYNC_ERROR") from exc

    playlist_filter: set[str] | None = None
    if playlists:
        playlist_filter = {name.strip() for name in playlists if name.strip()}

    if dry_run or not live:
        return _playlist_apply_summary(plan, None if bulk else playlist_filter)

    from apps.sync import playlist_apply as pa

    try:
        pa._assert_djay_quit()
        pa._assert_rekordbox_quit()
    except PlaylistApplyError as exc:
        raise RbDjaySyncError(str(exc), code="RB_DJAY_SYNC_ERROR") from exc

    try:
        integrity_override = pa._integrity_gate(
            pa._live_integrity_report(),
            allow_broken=allow_broken,
            threshold=pa.DEFAULT_INTEGRITY_THRESHOLD,
        )
    except PlaylistApplyError as exc:
        raise RbDjaySyncError(str(exc), code="RB_DJAY_SYNC_ERROR") from exc

    db_path = pa._live_db_path(True)
    if not db_path.exists():
        raise RbDjaySyncError(
            f"live djay DB missing: {db_path}",
            code="RB_DJAY_DB_MISSING",
        )

    backup_path, ts = pa._backup_djay_db(db_path, pa.DEFAULT_BACKUP_DIR)
    rev = pa._write_reversal_script(backup_path, db_path, pa.DEFAULT_BACKUP_DIR, ts, integrity_override)
    effective_filter = None if bulk else playlist_filter
    result = pa.apply_plan(
        plan,
        db_path=db_path,
        playlist_filter=effective_filter,
        live=True,
    )
    result.backup_path = backup_path
    result.reversal_script = rev
    return {
        "dry_run": False,
        "backup_path": str(backup_path),
        "reversal_script": str(rev),
        "integrity_override": integrity_override,
        "per_playlist": [asdict(row) for row in result.per_playlist],
        "all_verified": result.all_verified,
    }


def _resolve_stable_id(state_conn: sqlite3.Connection, rb_content_id: str) -> str:
    row = state_conn.execute(
        "SELECT stable_id FROM track_vendor_ids WHERE vendor = 'rekordbox' AND vendor_id = ? LIMIT 1",
        (rb_content_id,),
    ).fetchone()
    return row[0] if row else rb_content_id


def playlist_rb_djay_diff(
    *,
    playlist_name: str,
    plan_path: Path | None = None,
    state_db_path: Path | None = None,
) -> dict[str, Any]:
    """Map a saved playlist plan op into PlaylistDiff-shaped buckets."""
    from apps.sync.djay_sync_service import DEFAULT_PLAN_PATH

    resolved_plan = plan_path or DEFAULT_PLAN_PATH
    if not resolved_plan.exists():
        return {
            "computed": False,
            "reason": "no playlist plan artefact",
            "diff": {"rb_only": [], "djay_only": [], "both": [], "conflicts": []},
        }
    plan = json.loads(resolved_plan.read_text(encoding="utf-8"))
    canonical = playlist_name.casefold().strip()
    op = next(
        (item for item in plan.get("playlists", []) if str(item.get("rb_name", "")).casefold().strip() == canonical),
        None,
    )
    if op is None:
        return {
            "computed": False,
            "reason": "playlist not present in saved plan",
            "diff": {"rb_only": [], "djay_only": [], "both": [], "conflicts": []},
        }

    state_path = state_db_path or paths.STATE_DB
    conn = sqlite3.connect(f"file:{state_path}?mode=ro", uri=True)
    try:
        rb_only = [_resolve_stable_id(conn, item.get("rb_id", "")) for item in op.get("unmatched_rb", [])]
        both = [_resolve_stable_id(conn, item.get("rb_id", "")) for item in op.get("target_members", [])]
        djay_only = list(op.get("removes", []))
        conflicts: list[dict[str, Any]] = []
        if op.get("reordered"):
            conflicts.append(
                {
                    "stable_id": op.get("rb_id", ""),
                    "kind": "reordered",
                    "rb_position": None,
                    "djay_position": None,
                }
            )
    finally:
        conn.close()

    return {
        "computed": True,
        "generated_at": plan.get("generated_at"),
        "diff": {
            "rb_only": rb_only,
            "djay_only": djay_only,
            "both": both,
            "conflicts": conflicts,
        },
        "summary": {
            "op": op.get("op"),
            "adds": len(op.get("adds", [])),
            "removes": len(op.get("removes", [])),
            "unmatched_rb": len(op.get("unmatched_rb", [])),
        },
    }
