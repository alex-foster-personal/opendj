"""[if] an import succeeds [then] tracks and ordered playlists persist, [else stop]."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

from apps.shared.state.ids import stable_id
from apps.shared.state.ingest.path_collisions import path_collision_key
from apps.shared.state.writer import StateWriter
from apps.shared.state.writer_common import compute_playlist_id
from apps.sync.usb.stick_import_copy import CopyReport
from apps.sync.usb.stick_import_plan import StickImportPlan
from apps.sync.usb.stick_model import StickLibrary, StickTrack


@dataclass(frozen=True, slots=True)
class StickImportCounts:
    """Rows changed by one completed stick import."""

    tracks_added: int
    tracks_updated: int
    playlists: int


@dataclass(frozen=True, slots=True)
class _ExistingTrack:
    stable_id: str
    stable_id_tier: str
    isrc: str | None
    content_hash: str | None
    audio_hash: str | None


_TIER_RANK = {"isrc": 0, "fingerprint": 1, "inferred": 2}


def write_stick_import(
    writer: StateWriter,
    plan: StickImportPlan,
    report: CopyReport,
    library: StickLibrary,
) -> StickImportCounts:
    """Persist successful items from a completed plan and replace its playlists.

    ``report`` must belong to ``plan`` and ``writer`` must have an idle
    connection. Failed copy pairs are omitted. All persisted file paths come
    from item destinations; reference-mode destinations are therefore the
    stick paths selected by the planner. A missing destination or an
    unexpected database error propagates and rolls back the whole import.
    """
    library_tracks = {track.id: track for track in library.tracks}
    _validate_planned_tracks(plan, library_tracks)
    failed_pairs = {(failure.source, failure.destination) for failure in report.failed}
    eligible_items = tuple(item for item in plan.items if (item.source, item.destination) not in failed_pairs)

    with writer.transaction():
        destination_index = _live_destination_index(writer.raw_conn)
        written_ids: dict[str, str] = {}
        added_ids: set[str] = set()
        updated_ids: set[str] = set()

        for item in eligible_items:
            track = library_tracks[item.track.id]
            existing = destination_index.get(path_collision_key(str(item.destination)))
            if existing is None:
                metadata = item.destination.stat()
                written_id, written_tier = stable_id(
                    isrc=None,
                    abs_path=str(item.destination),
                    mtime=metadata.st_mtime,
                )
                isrc = content_hash = audio_hash = None
                is_new = True
            else:
                written_id = existing.stable_id
                written_tier = existing.stable_id_tier
                isrc = existing.isrc
                content_hash = existing.content_hash
                audio_hash = existing.audio_hash
                is_new = False

            changed = writer.upsert_track(
                stable_id=written_id,
                stable_id_tier=written_tier,
                title=track.title,
                artists=[track.artist] if track.artist else [],
                album=track.album,
                isrc=isrc,
                duration_ms=int(track.duration_s * 1000) if track.duration_s is not None else None,
                file_path=str(item.destination),
                content_hash=content_hash,
                audio_hash=audio_hash,
            )
            written_ids[item.track.id] = written_id
            if is_new:
                added_ids.add(written_id)
            elif changed:
                updated_ids.add(written_id)
            destination_index[path_collision_key(str(item.destination))] = _ExistingTrack(
                stable_id=written_id,
                stable_id_tier=written_tier,
                isrc=isrc,
                content_hash=content_hash,
                audio_hash=audio_hash,
            )

        for playlist in plan.playlists:
            playlist_id = compute_playlist_id("usb-import", playlist.id)
            writer.insert_playlist(
                playlist_id=playlist_id,
                name=playlist.name,
                vendor="usb-import",
                vendor_pl_id=playlist.id,
            )
            writer.set_playlist_memberships(
                playlist_id,
                [written_ids[track_id] for track_id in playlist.track_ids if track_id in written_ids],
            )

    return StickImportCounts(
        tracks_added=len(added_ids),
        tracks_updated=len(updated_ids - added_ids),
        playlists=len(plan.playlists),
    )


def _validate_planned_tracks(
    plan: StickImportPlan,
    library_tracks: Mapping[str, StickTrack],
) -> None:
    for item in plan.items:
        if item.track.id not in library_tracks:
            raise ValueError(f"planned track is absent from library: {item.track.id!r}")
    for playlist in plan.playlists:
        for track_id in playlist.track_ids:
            if track_id not in library_tracks:
                raise ValueError(f"planned playlist track is absent from library: {track_id!r}")


def _live_destination_index(conn: sqlite3.Connection) -> dict[str, _ExistingTrack]:
    """Choose the strongest live identity for each canonical destination path."""
    index: dict[str, _ExistingTrack] = {}
    for row in conn.execute(
        "SELECT stable_id, stable_id_tier, isrc, content_hash, audio_hash, file_path "
        "FROM tracks WHERE deleted_at IS NULL AND file_path IS NOT NULL"
    ):
        candidate = _ExistingTrack(
            stable_id=str(row[0]),
            stable_id_tier=str(row[1]),
            isrc=row[2],
            content_hash=row[3],
            audio_hash=row[4],
        )
        key = path_collision_key(str(row[5]))
        current = index.get(key)
        if current is None or _track_identity_sort_key(candidate) < _track_identity_sort_key(current):
            index[key] = candidate
    return index


def _track_identity_sort_key(track: _ExistingTrack) -> tuple[int, str]:
    return (_TIER_RANK.get(track.stable_id_tier, len(_TIER_RANK)), track.stable_id)


__all__ = ["StickImportCounts", "write_stick_import"]
