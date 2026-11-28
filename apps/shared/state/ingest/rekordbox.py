"""Rekordbox -> state.db ingest adapter (D5 / Phase 5 Plan 03).

Reads a Rekordbox 6/7 master.db via pyrekordbox and writes tracks,
provenance-wrapped analysed fields (``bpm``, ``key``, ``rating``),
hot cues, memory cues and loops (``cue_points``, CUES-01), vendor id links,
and playlists to the state layer. Cues are copied only while the track's cue
set still belongs to rekordbox; once edited in Open DJ it is never overwritten
(:func:`apps.shared.state.cue_store.import_vendor_cues`).

Safety:

* Always opens the RB DB read-only -- no writes possible.
* Dry-run by default (the outer write unit is discarded, not kept).
* Default source is ``paths.REKORDBOX_PLAIN_DB``, the decrypted working
  copy. ``paths.REKORDBOX_WORKING_DB`` is a byte-for-byte snapshot of the
  live master.db and is therefore still SQLCipher-encrypted, so the CLI
  decrypts it into the plain copy first when that copy is missing. The
  live DB itself is never opened.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime as _dt
import logging
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from apps.shared import hashing, rekordbox_db
from apps.shared import paths as shared_paths
from apps.shared.numeric_coerce import coerce_optional
from apps.shared.rekordbox_cue_kind import is_mapped_kind, kind_to_slot
from apps.shared.state import cue_store, deleted_tracks
from apps.shared.state import db as state_db
from apps.shared.state import library_org
from apps.shared.state import ids as state_ids
from apps.shared.state import paths as state_paths
from apps.shared.state.ingest.path_collisions import (
    PathCollisionError,
    assert_no_path_collisions,
    path_collision_key,
)
from apps.shared.state.ingest.path_identity import (
    live_inferred_by_path_key,
    live_rekordbox_stable_ids_by_vendor,
    resolve_rb_existing_stable_id,
)
from apps.shared.state.writer import StateWriter, compute_playlist_id

_log = logging.getLogger(__name__)

_ClockFn = Callable[[], _dt.datetime]


@dataclasses.dataclass
class IngestReport:
    """Counters emitted by :func:`ingest_rb` for CLI + tests."""

    tracks_inserted: int = 0
    tracks_updated: int = 0
    tracks_unchanged: int = 0
    tracks_skipped: int = 0
    #: Rows rekordbox still lists that the user removed from this library
    #: (LIBM-140). Left removed, never written, kept out of every playlist.
    tracks_skipped_deleted: int = 0
    tier_counts: dict[str, int] = dataclasses.field(
        default_factory=lambda: {"isrc": 0, "fingerprint": 0, "inferred": 0}
    )
    playlists_inserted: int = 0
    playlists_updated: int = 0
    fields_written: int = 0
    cue_sets_written: int = 0
    content_hash_missing: int = 0
    duration_s: float = 0.0
    rb_path: str = ""
    dry_run: bool = True

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _rb_rows(rb_db: Any) -> Iterator[dict[str, Any]]:
    """Yield normalised DjmdContent dicts for state ingest.

    Reads raw ``get_content()`` rows and coerces optional integer fields
    (BPM, Length, Rating, FileSize) through :func:`coerce_optional`.
    """
    for row in rb_db.get_content():
        folder_path = row.FolderPath or ""
        streaming = folder_path.startswith(("spotify:", "tidal:", "http://", "https://"))
        bpm_raw = coerce_optional(row.BPM, int)
        # Rekordbox stores BPM as an int*100 (e.g. 12800 = 128.0 BPM). A raw
        # value of 0 is ambiguous (unanalysed tracks and genuine 0.0 share
        # the encoding) but we preserve it as 0.0 rather than dropping to
        # None so downstream reporting can distinguish "known zero" from
        # "missing". Only a None row value (column absent / non-numeric)
        # maps back to None. See private-path-redacted.
        bpm_value = bpm_raw / 100.0 if bpm_raw is not None else None
        length_s = coerce_optional(getattr(row, "Length", None), int)
        duration_ms = length_s * 1000 if length_s else None

        artist_name = getattr(row.Artist, "Name", "") if row.Artist else ""
        album_name = getattr(row.Album, "Name", "") if row.Album else ""
        key_obj = getattr(row, "Key", None)
        key_name = None
        if key_obj is not None:
            key_name = getattr(key_obj, "ScaleName", None) or getattr(key_obj, "Name", None)

        yield {
            "id": str(row.ID),
            "title": row.Title or "",
            "artist": artist_name or "",
            "album": album_name or "",
            "folder_path": folder_path,
            "is_streaming": streaming,
            "isrc": ((row.ISRC or "").strip() or None),
            "bpm": bpm_value,
            "rating": coerce_optional(getattr(row, "Rating", None), int),
            "duration_ms": duration_ms,
            "file_size": coerce_optional(getattr(row, "FileSize", None), int),
            "key_name": key_name,
            "updated_at": getattr(row, "updated_at", None),
        }


#: djmdPlaylist.Attribute of a folder row (issue #15621).
_RB_FOLDER_ATTRIBUTE = 1
#: Undo stack the ingest's folder placements are journaled on.
_RB_ORG_UNDO_SESSION = "rekordbox-ingest"


def _rb_playlists(rb_db: Any) -> Iterator[tuple[str, str, list[str], str | None, bool]]:
    """Yield ``(id, name, track ids, parent id or None at the root, is a folder)``."""
    for p in rb_db.get_playlist():
        songs = list(getattr(p, "Songs", []) or [])
        songs.sort(key=lambda s: getattr(s, "TrackNo", 0) or 0)
        tids = [str(s.ContentID) for s in songs if getattr(s, "ContentID", None) is not None]
        parent = getattr(p, "ParentID", None)
        parent_id = None if parent in (None, "", "root") else str(parent)
        is_folder = getattr(p, "Attribute", None) == _RB_FOLDER_ATTRIBUTE
        yield (str(p.ID), p.Name or "", tids, parent_id, is_folder)


def _rb_cues_by_content(rb_db: Any) -> dict[str, list[dict[str, Any]]]:
    """Live djmdCue rows per ContentID, in the shape ``fetch_cues`` serves.

    Kind 0 is a memory cue (a loop when it has an out point). Kind 1-8 map to
    hot-cue slots A-H via ``cue_kind.KIND_BY_SLOT``; D-H integers are unproven
    (issue #4069). Kind 9-11 is skipped: its slot mapping is unverified
    (PARITY-TODO "Hot-cue SAVE"), the same rule the read path applies.
    """
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rb_db.get_cue():
        if coerce_optional(getattr(row, "rb_local_deleted", 0), int):
            continue
        kind = coerce_optional(getattr(row, "Kind", None), int)
        in_ms = coerce_optional(getattr(row, "InMsec", None), int)
        if kind is None or not is_mapped_kind(kind) or in_ms is None or in_ms < 0:
            continue
        out_ms = coerce_optional(getattr(row, "OutMsec", None), int)
        is_loop = out_ms is not None and out_ms > 0
        if kind == 0:
            cue_kind, slot = ("loop" if is_loop else "memory"), None
        else:
            mapped_slot = kind_to_slot(kind)
            if mapped_slot is None:
                continue
            cue_kind = "hot_cue"
            slot = mapped_slot
        out.setdefault(str(row.ContentID), []).append(
            {
                "kind": cue_kind,
                "slot": slot,
                "in_ms": in_ms,
                "out_ms": out_ms if is_loop else None,
                "active_loop": bool(coerce_optional(getattr(row, "ActiveLoop", 0), int)),
                "beat_loop_size": coerce_optional(getattr(row, "BeatLoopSize", None), int),
                "color_table_index": coerce_optional(getattr(row, "ColorTableIndex", None), int),
                "comment": getattr(row, "Comment", None) or None,
            }
        )
    return out


def _content_hash_for(path_str: str, is_streaming: bool) -> str | None:
    """Sha256 the audio file at ``path_str``, or None when there is none to hash.

    Streaming rows (no local file by definition) and rows with no
    ``FolderPath`` at all return None silently -- there was never audio to
    hash. A populated local path that fails to open (unplugged volume,
    permissions, deleted file) also returns None, but the caller counts it
    as a warning: this is a metadata-only machine for that track, and
    ingest must survive that without crashing.
    """
    if not path_str or is_streaming:
        return None
    try:
        return hashing.sha256_file(path_str)
    except OSError:
        return None


def _audio_hash_for(path_str: str, is_streaming: bool) -> str | None:
    """Hash audio payload bytes while ignoring tags rewritten by DJ tools."""
    if not path_str or is_streaming:
        return None
    try:
        return hashing.sha256_audio_payload(path_str)
    except OSError:
        return None


_UNKNOWN_MODIFIED_AT = "1970-01-01T00:00:00+00:00"


def _rb_modified_at(raw: Any) -> str:
    """Normalise ``DjmdContent.updated_at`` to an RFC 3339 UTC string.

    Deterministic fallback for missing values: we return the epoch so that
    ingesting the same RB snapshot twice is a true no-op (no history churn).
    """
    if raw is None:
        return _UNKNOWN_MODIFIED_AT
    if isinstance(raw, _dt.datetime):
        dt = raw if raw.tzinfo is not None else raw.replace(tzinfo=_dt.UTC)
        return dt.astimezone(_dt.UTC).isoformat()
    try:
        parsed = _dt.datetime.fromisoformat(str(raw))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_dt.UTC)
        return parsed.astimezone(_dt.UTC).isoformat()
    except ValueError:
        return _UNKNOWN_MODIFIED_AT


@dataclasses.dataclass
class _RbIngestRun:
    writer: StateWriter
    conn: Any
    report: IngestReport
    cues_by_content: dict[str, list[dict[str, Any]]]
    rb_to_stable: dict[str, str] = dataclasses.field(default_factory=dict)
    seen_sids: set[str] = dataclasses.field(default_factory=set)
    deleted_sids: set[str] = dataclasses.field(default_factory=set)
    existing_inferred: dict[str, str] = dataclasses.field(default_factory=dict)
    existing_rb_vendors: dict[str, tuple[str, str]] = dataclasses.field(default_factory=dict)
    present_rb_vendor_ids: set[str] = dataclasses.field(default_factory=set)


def _open_rb_db(rb_db_path: Path) -> Any:
    from pyrekordbox import Rekordbox6Database

    return Rekordbox6Database(path=str(rb_db_path), unlock=False)


def _collect_rb_ingest_inputs(
    rb_db: Any,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    all_rows = list(_rb_rows(rb_db))
    local_paths = [track["folder_path"] for track in all_rows if track["folder_path"] and not track["is_streaming"]]
    assert_no_path_collisions(local_paths)
    cues_by_content = _rb_cues_by_content(rb_db)
    return all_rows, cues_by_content


def _rb_track_mtime(path_str: str, is_streaming: bool) -> float:
    # Only hit the filesystem for real local paths; skip streaming URIs so
    # we do not spuriously call os.path.exists / os.path.getmtime on
    # schemes that will never resolve on disk.
    if path_str and not is_streaming and os.path.exists(path_str):
        try:
            return os.path.getmtime(path_str)
        except OSError:
            return 0.0
    return 0.0


def _resolve_rb_track_identity(run: _RbIngestRun, track: dict[str, Any]) -> tuple[str, str, str] | None:
    # Always feed the raw folder_path into the tier-3 hash so streaming
    # rows (spotify:/tidal:/http[s]:) collide only when their URIs are
    # identical. The previous behaviour (empty path for streaming) meant
    # every ISRC-less streaming track hashed to sha1("|0.0"), so the
    # seen_sids guard below silently dropped all but the first.
    # See private-path-redacted (2/3).
    path_str = track["folder_path"]
    mtime = _rb_track_mtime(path_str, track["is_streaming"])
    content_hash = _content_hash_for(path_str, track["is_streaming"])
    audio_hash = _audio_hash_for(path_str, track["is_streaming"])
    reused = resolve_rb_existing_stable_id(
        run.conn,
        track["id"],
        content_hash,
        audio_hash,
        rb_vendor_index=run.existing_rb_vendors,
        present_rb_vendor_ids=run.present_rb_vendor_ids,
    )
    if reused is not None:
        sid, tier = reused
    else:
        try:
            sid, tier = state_ids.stable_id(
                isrc=track["isrc"],
                fingerprint=None,
                duration_ms=track["duration_ms"],
                size_bytes=track["file_size"],
                abs_path=path_str,
                mtime=mtime,
            )
        except ValueError:
            run.report.tracks_skipped += 1
            return None
    if tier == "inferred" and path_str:
        path_reused = run.existing_inferred.get(path_collision_key(path_str))
        if path_reused is not None:
            sid = path_reused
        else:
            run.existing_inferred[path_collision_key(path_str)] = sid

    run.rb_to_stable[track["id"]] = sid
    # Intra-run dedupe: tier-3 collisions (empty path + mtime=0) mean
    # multiple RB rows share a stable_id. Honour the first and skip
    # subsequent collisions so reruns are truly idempotent.
    if sid in run.seen_sids:
        run.report.tracks_skipped += 1
        return None
    run.seen_sids.add(sid)
    return sid, tier, path_str


def _write_rb_analysed_fields(
    run: _RbIngestRun,
    sid: str,
    track: dict[str, Any],
    modified_at: str,
) -> None:
    if track["bpm"] is not None and run.writer.set_field(
        sid,
        "bpm",
        track["bpm"],
        source="rekordbox",
        modified_at=modified_at,
    ):
        run.report.fields_written += 1
    if track["key_name"] and run.writer.set_field(
        sid,
        "key",
        track["key_name"],
        source="rekordbox",
        modified_at=modified_at,
    ):
        run.report.fields_written += 1
    if track["rating"] is not None and run.writer.set_field(
        sid,
        "rating",
        track["rating"],
        source="rekordbox",
        modified_at=modified_at,
    ):
        run.report.fields_written += 1
    run.report.cue_sets_written += int(
        cue_store.import_vendor_cues(
            run.writer.set_field,
            run.conn,
            sid,
            run.cues_by_content.get(track["id"], []),
            source="rekordbox",
            modified_at=modified_at,
        )
    )


def _write_rb_track(
    run: _RbIngestRun,
    track: dict[str, Any],
    sid: str,
    tier: str,
    path_str: str,
) -> None:
    content_hash = _content_hash_for(path_str, track["is_streaming"])
    audio_hash = _audio_hash_for(path_str, track["is_streaming"])
    if content_hash is None and path_str and not track["is_streaming"]:
        run.report.content_hash_missing += 1

    if (
        deleted_tracks.find_deleted_match(
            run.conn,
            stable_id=sid,
            content_hash=content_hash,
            audio_hash=audio_hash,
        )
        is not None
    ):
        # Deletes stay deleted: rekordbox listing the file is not a restore.
        # Recorded so the playlist pass below cannot put it back in a
        # playlist either.
        run.deleted_sids.add(sid)
        run.report.tracks_skipped_deleted += 1
        return

    changed = run.writer.upsert_track(
        stable_id=sid,
        stable_id_tier=tier,
        title=track["title"] or None,
        artists=[track["artist"]] if track["artist"] else [],
        album=track["album"] or None,
        isrc=track["isrc"],
        duration_ms=track["duration_ms"],
        file_path=path_str or None,
        content_hash=content_hash,
        audio_hash=audio_hash,
    )
    if changed:
        existing_vendor = run.conn.execute(
            "SELECT 1 FROM track_vendor_ids WHERE stable_id = ? AND vendor = 'rekordbox'",
            (sid,),
        ).fetchone()
        if existing_vendor is None:
            run.report.tracks_inserted += 1
        else:
            run.report.tracks_updated += 1
    else:
        run.report.tracks_unchanged += 1
    run.report.tier_counts[tier] = run.report.tier_counts.get(tier, 0) + 1

    run.writer.set_vendor_id(sid, "rekordbox", track["id"])
    modified_at = _rb_modified_at(track["updated_at"])
    _write_rb_analysed_fields(run, sid, track, modified_at)


def _ingest_rb_track(run: _RbIngestRun, track: dict[str, Any]) -> None:
    resolved = _resolve_rb_track_identity(run, track)
    if resolved is None:
        return
    sid, tier, path_str = resolved
    _write_rb_track(run, track, sid, tier, path_str)


def _organize_if_changed(run: _RbIngestRun, playlist_id: str, changes: dict[str, str]) -> None:
    """Write a folder placement only when it differs, so a re-run journals nothing new."""
    row = run.writer.raw_conn.execute(
        "SELECT parent_id, kind FROM playlists WHERE playlist_id = ? AND deleted_at IS NULL", (playlist_id,)
    ).fetchone()
    if row is None or all({"parent_id": row[0], "kind": row[1]}[k] == v for k, v in changes.items()):
        return
    try:
        library_org.organize_playlist(run.writer, _RB_ORG_UNDO_SESSION, playlist_id, changes)
    except library_org.OrgError as exc:
        _log.warning("rekordbox ingest: left %s where it was: %s", playlist_id, exc)


def _rb_target_depth(pl_id: str, target_parent: dict[str, str | None]) -> int | None:
    """Hops from ``pl_id`` up the rekordbox tree to the root; ``None`` on a cycle."""
    depth, seen, cursor = 0, {pl_id}, target_parent.get(pl_id)
    while cursor is not None:
        if cursor in seen:
            return None
        seen.add(cursor)
        depth += 1
        cursor = target_parent.get(cursor)
    return depth


def _place_rb_folders(run: _RbIngestRun, placements: list[tuple[str, str | None, bool]]) -> None:
    """Issue #15621: mark rekordbox folders ``kind = 'folder'``, then put each
    row under its rekordbox folder. Runs on every ingest, so a library ingested
    flat before is backfilled. A ParentID that names no folder in this db
    leaves the row where it is (the root, for a new one).

    Issue #16008: a row rekordbox moved to the root is lifted out of its old
    rekordbox folder first (a parent the user chose among their own lists is
    kept), then the rest attach top-down in the rekordbox tree, so a reversed
    nesting never asks a folder to go inside its own child."""
    folders = {pl_id for pl_id, _parent, is_folder in placements if is_folder}
    for pl_id in sorted(folders):
        _organize_if_changed(run, pl_id, {"kind": "folder"})
    target_parent: dict[str, str | None] = {}
    for pl_id, rb_parent, _is_folder in placements:
        parent_id = None if rb_parent is None else compute_playlist_id("rekordbox", rb_parent)
        target_parent[pl_id] = parent_id if parent_id in folders else None
        if rb_parent is None:
            current = run.writer.raw_conn.execute(
                "SELECT parent_id FROM playlists WHERE playlist_id = ? AND deleted_at IS NULL", (pl_id,)
            ).fetchone()
            if current is not None and current[0] in folders:
                _organize_if_changed(run, pl_id, {"parent_id": None})
    attach = []
    for pl_id, parent_id in target_parent.items():
        depth = _rb_target_depth(pl_id, target_parent)
        if parent_id is None:
            continue
        if depth is None:
            _log.warning("rekordbox ingest: left %s where it was: its rekordbox folders form a loop", pl_id)
            continue
        attach.append((depth, pl_id, parent_id))
    for _depth, pl_id, parent_id in sorted(attach):
        _organize_if_changed(run, pl_id, {"parent_id": parent_id})


def _ingest_rb_playlists(run: _RbIngestRun, rb_db: Any) -> None:
    placements: list[tuple[str, str | None, bool]] = []
    for rb_pl_id, pl_name, rb_tids, *tree in _rb_playlists(rb_db):
        pl_id = compute_playlist_id("rekordbox", rb_pl_id)
        if tree:
            placements.append((pl_id, tree[0], bool(tree[1])))
        inserted = run.writer.insert_playlist(
            playlist_id=pl_id,
            name=pl_name,
            vendor="rekordbox",
            vendor_pl_id=rb_pl_id,
        )
        if inserted:
            run.report.playlists_inserted += 1
        rb_member_ids: list[str] = []
        member_sids: list[str] = []
        for tid in rb_tids:
            if tid not in run.rb_to_stable:
                continue
            sid = run.rb_to_stable[tid]
            if sid in run.deleted_sids:
                continue
            rb_member_ids.append(tid)
            member_sids.append(sid)
        run.writer.sync_rekordbox_ingest_playlist_memberships(pl_id, rb_member_ids, member_sids)
    _place_rb_folders(run, placements)


def _register_rb_adapter(run: _RbIngestRun, now_fn: _ClockFn) -> None:
    tracks_seen = run.report.tracks_inserted + run.report.tracks_updated + run.report.tracks_unchanged
    run.writer.register_adapter(
        "rekordbox",
        last_run_at=now_fn().isoformat(),
        last_ok=True,
        notes=f"tracks={tracks_seen} dry_run={run.report.dry_run}",
    )


def _close_rb_db(rb_db: Any) -> None:
    try:
        rb_db.close()
    except sqlite3.Error as exc:
        _log.warning("Failed to close Rekordbox DB", exc_info=exc)
    except Exception as exc:  # pragma: no cover - defensive cleanup path
        # Do not re-raise: a cleanup failure in the finally block must not
        # mask a successful ingest or shadow an in-flight exception from
        # the try body. Log loudly with a traceback so the failure is
        # visible to operators without breaking otherwise-successful runs.
        _log.error("Unexpected error closing Rekordbox DB", exc_info=exc)


def ingest_rb(
    writer: StateWriter,
    rb_db_path: Path,
    *,
    dry_run: bool = True,
    limit: int | None = None,
    clock: _ClockFn | None = None,
) -> IngestReport:
    """Ingest the Rekordbox DB at ``rb_db_path`` into the state DB.

    Everything runs in one :meth:`StateWriter.transaction`, which holds the
    writer lock from its first read (STATE-15). ``dry_run=True`` discards
    the unit at the end; ``dry_run=False`` keeps it. Queued bus events
    flush only after COMMIT.
    """
    start = time.perf_counter()
    report = IngestReport(rb_path=str(rb_db_path), dry_run=dry_run)
    now_fn = clock or (lambda: _dt.datetime.now(_dt.UTC))
    rb_db = _open_rb_db(rb_db_path)
    try:
        all_rows, cues_by_content = _collect_rb_ingest_inputs(rb_db)
        with writer._join_or_begin(commit=not dry_run):
            run = _RbIngestRun(
                writer=writer,
                conn=writer.raw_conn,
                report=report,
                cues_by_content=cues_by_content,
                existing_inferred=live_inferred_by_path_key(writer.raw_conn),
                existing_rb_vendors=live_rekordbox_stable_ids_by_vendor(writer.raw_conn),
                present_rb_vendor_ids={str(track["id"]) for track in all_rows},
            )
            for i, track in enumerate(all_rows):
                if limit is not None and i >= limit:
                    break
                _ingest_rb_track(run, track)
            _ingest_rb_playlists(run, rb_db)
            _register_rb_adapter(run, now_fn)
    finally:
        _close_rb_db(rb_db)
        report.duration_s = round(time.perf_counter() - start, 3)
    return report


def _write_csv_artefact(conn: sqlite3.Connection, out_dir: Path, _report: IngestReport) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now(_dt.UTC).strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"ingest-rekordbox-{stamp}.csv"
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "stable_id",
                "stable_id_tier",
                "vendor_id",
                "title",
                "artists_json",
                "isrc",
                "duration_ms",
                "file_path",
            ]
        )
        for row in conn.execute(
            "SELECT t.stable_id, t.stable_id_tier, v.vendor_id, t.title, "
            "t.artists_json, t.isrc, t.duration_ms, t.file_path "
            "FROM tracks t "
            "LEFT JOIN track_vendor_ids v "
            "ON v.stable_id = t.stable_id AND v.vendor = 'rekordbox' "
            "WHERE t.deleted_at IS NULL"
        ):
            w.writerow(row)
    return out_path


def _print_summary(report: IngestReport) -> None:
    print(f"Rekordbox ingest ({'dry-run' if report.dry_run else 'write'})")
    print(f"  source:           {report.rb_path}")
    print(f"  duration:         {report.duration_s:.3f}s")
    print(f"  tracks inserted:  {report.tracks_inserted}")
    print(f"  tracks updated:   {report.tracks_updated}")
    print(f"  tracks unchanged: {report.tracks_unchanged}")
    print(f"  tracks skipped:   {report.tracks_skipped}")
    print(f"  skipped: deleted by user: {report.tracks_skipped_deleted}")
    for tier, n in report.tier_counts.items():
        print(f"  tier {tier:<12} {n}")
    print(f"  playlists new:    {report.playlists_inserted}")
    print(f"  fields written:   {report.fields_written}")
    if report.content_hash_missing:
        print(
            f"  warning: content hash missing for {report.content_hash_missing} "
            "track(s) with a local FolderPath (audio unreadable on this "
            "machine); run apps.shared.state.backfill_content_hash later",
            file=sys.stderr,
        )


def _warn_if_stale(rb_path: Path) -> None:
    live = shared_paths.REKORDBOX_LIVE_DB
    derived = (shared_paths.REKORDBOX_WORKING_DB, shared_paths.REKORDBOX_PLAIN_DB)
    if rb_path not in derived or not live.exists():
        return
    try:
        live_mtime = live.stat().st_mtime
        copy_mtime = rb_path.stat().st_mtime
    except OSError:
        return
    if live_mtime - copy_mtime > 60:
        print(
            f"warning: {rb_path} is older than {live}; "
            "rerun apps.audit.rekordbox_vs_music or pass --stale-ok to suppress",
            file=sys.stderr,
        )


def _resolve_rb_path(args: argparse.Namespace) -> Path:
    """Resolve the plain-SQLite source to ingest, decrypting if needed.

    ``--rb-db`` is taken literally (it must already be plain SQLite -- this
    is the path every test and fixture uses). Otherwise we ingest the
    decrypted working copy ``paths.REKORDBOX_PLAIN_DB``, decrypting the
    encrypted ``paths.REKORDBOX_WORKING_DB`` snapshot into it when it is
    absent or ``--refresh-decrypt`` was passed.
    """
    if args.rb_db:
        return Path(args.rb_db)

    plain, decrypted = rekordbox_db.ensure_plain_db(refresh=args.refresh_decrypt)
    if decrypted:
        print(f"  decrypted {shared_paths.REKORDBOX_WORKING_DB} -> {plain}")
    else:
        print(f"  reusing decrypted copy at {plain}")
    return plain


def run_cli(args: argparse.Namespace) -> int:
    """Entry point called from ``apps.shared.state.cli ingest-rb``."""
    state_path = Path(args.db) if args.db else state_paths.STATE_DB
    try:
        rb_path = _resolve_rb_path(args)
    except (FileNotFoundError, rekordbox_db.RekordboxDecryptError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not rb_path.exists():
        print(f"error: Rekordbox DB not found at {rb_path}", file=sys.stderr)
        return 1
    if not args.stale_ok:
        _warn_if_stale(rb_path)

    try:
        conn = state_db.open_rw(state_path)
    except sqlite3.Error as exc:
        print(f"error opening state DB: {exc}", file=sys.stderr)
        return 1
    writer = StateWriter(conn, actor="ingest-rb")
    try:
        report = ingest_rb(
            writer,
            rb_path,
            dry_run=not args.write,
            limit=args.limit,
        )
        _print_summary(report)
        if args.write:
            csv_path = _write_csv_artefact(conn, shared_paths.STATE_DIR, report)
            print(f"  csv:              {csv_path}")
    except PathCollisionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - full-traceback path
        import traceback

        traceback.print_exc()
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        writer.close()
        conn.close()
    return 0


__all__ = ["IngestReport", "ingest_rb", "run_cli"]
