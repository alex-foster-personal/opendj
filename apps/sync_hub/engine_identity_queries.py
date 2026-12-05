"""SQLite compatibility queries for CloudSync track identity matching."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from apps.shared.state.ids import normalise_isrc
from apps.shared.text import as_text
from apps.sync_hub import protocol


@dataclass(frozen=True)
class StoredMatch:
    """Stored track identity signals used by the identity resolver."""

    pk: str
    content_hash: str | None
    audio_hash: str | None
    isrc: str | None
    updated_at: Any
    origin_device_id: Any

    @property
    def faults(self) -> tuple[protocol.StampFault, ...]:
        """Validate a selected candidate before attempting its LWW ordering."""
        return protocol.stored_stamp_faults("tracks", (protocol.UPDATED_AT,), (self.updated_at,))

    @property
    def sort_key(self) -> tuple[str, str]:
        """Parse only after the caller has explicitly ruled out stamp faults."""
        return protocol.lww_key(
            {protocol.UPDATED_AT: self.updated_at, protocol.ORIGIN_DEVICE_ID: self.origin_device_id}
        )


def _match_from_row(row: Sequence[Any]) -> StoredMatch:
    return StoredMatch(
        pk=str(row[0]),
        content_hash=as_text(row[1]),
        audio_hash=as_text(row[2]),
        isrc=as_text(row[3]),
        updated_at=row[4],
        origin_device_id=row[5],
    )


def matches_by_hash(
    conn: sqlite3.Connection,
    incoming_pk: str,
    content_hash: str | None,
    audio_hash: str | None,
) -> list[StoredMatch]:
    """Find rows sharing either supported content identity hash."""
    columns = protocol.table_columns(conn, "tracks")
    if "audio_hash" not in columns:
        rows = conn.execute(
            "SELECT stable_id, content_hash, isrc, updated_at, origin_device_id "
            "FROM tracks WHERE content_hash = ? AND stable_id != ? "
            "AND deleted_at IS NULL",
            (content_hash, incoming_pk),
        ).fetchall()
        return [
            _match_from_row((row[0], row[1], None, row[2], row[3], row[4]))
            for row in rows
        ]
    # Each OR arm is served by its own index (idx_tracks_content_hash,
    # idx_tracks_audio_hash), so this is a seek, not a scan (#4397). That
    # plan returns rows arm by arm; ORDER BY rowid keeps the order the old
    # table scan returned.
    rows = conn.execute(
        """
        SELECT stable_id, content_hash, audio_hash, isrc, updated_at, origin_device_id
        FROM tracks
        WHERE stable_id != ?
          AND deleted_at IS NULL
          AND ((content_hash = ? AND ? IS NOT NULL)
            OR (audio_hash = ? AND ? IS NOT NULL))
        ORDER BY rowid
        """,
        (incoming_pk, content_hash, content_hash, audio_hash, audio_hash),
    ).fetchall()
    return [_match_from_row(row) for row in rows]


def matches_by_isrc(
    conn: sqlite3.Connection, incoming_pk: str, isrc: str, raw_isrc: str | None
) -> list[StoredMatch]:
    """Find rows sharing a normalizable ISRC across schema versions.

    Each OR arm has its own index (idx_tracks_isrc, idx_tracks_isrc_upper), so
    the lookup is a seek, not a scan (#4397).
    """
    columns = protocol.table_columns(conn, "tracks")
    audio_column = "audio_hash" if "audio_hash" in columns else "NULL AS audio_hash"
    rows = conn.execute(
        f"""
        SELECT stable_id, content_hash, {audio_column}, isrc, updated_at, origin_device_id
        FROM tracks
        WHERE stable_id != ?
          AND deleted_at IS NULL
          AND isrc IS NOT NULL
          AND (isrc = ? OR upper(isrc) = ?)
        ORDER BY rowid
        """,
        (incoming_pk, raw_isrc or isrc, isrc),
    ).fetchall()
    return [
        match
        for match in (_match_from_row(row) for row in rows)
        if normalise_isrc(as_text(match.isrc)) == isrc
    ]
