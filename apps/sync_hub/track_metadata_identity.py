"""Conservative hashless identity, with one lazy live-track scan per apply batch.

The cache belongs to a single transaction. Call ``refresh`` after each accepted
track write/remap; discard it when the transaction ends. Metadata never supplies
a hash and candidates need not have files mounted on the receiver.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from apps.sync_hub import protocol
from apps.sync_hub.engine_identity_queries import StoredMatch, _match_from_row

log = logging.getLogger(__name__)
DURATION_TOLERANCE_MS = 1_000
MetadataKey = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class TrackMetadataIdentity:
    """Complete normalized metadata, intentionally retaining version text."""

    key: MetadataKey
    duration_ms: int


def _normalized_text(value: object) -> str:
    return unicodedata.normalize("NFC", value).strip().casefold() if isinstance(value, str) else ""


def metadata_identity(values: Mapping[str, Any]) -> TrackMetadataIdentity | None:
    """Validate metadata without inventing an artist or rounding a duration."""
    title = _normalized_text(values.get("title"))
    raw_artists = values.get("artists_json")
    if not title or not isinstance(raw_artists, str):
        return None
    try:
        artists = json.loads(raw_artists)
    except (ValueError, TypeError):
        log.warning("track %s has malformed artists_json; metadata identity unavailable", values.get("stable_id"))
        return None
    if not isinstance(artists, list) or not artists or not all(_normalized_text(item) for item in artists):
        log.warning("track %s has invalid artists_json; metadata identity unavailable", values.get("stable_id"))
        return None
    duration = _positive_integral_duration(values.get("duration_ms"))
    if duration is None:
        log.warning("track %s lacks valid duration_ms; metadata identity unavailable", values.get("stable_id"))
        return None
    return TrackMetadataIdentity((title, tuple(sorted(_normalized_text(item) for item in artists))), duration)


def _positive_integral_duration(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value <= 0:
        return None
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        return None
    return int(value)


class MetadataCandidateIndex:
    """Lazy metadata buckets over live non-loser rows, updated by point reads."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._buckets: dict[tuple[MetadataKey, int], dict[str, StoredMatch]] | None = None
        self._entries: dict[str, tuple[tuple[MetadataKey, int], int]] = {}
        self._columns: tuple[str, ...] = ()
        self._remaps = False

    def matches(self, values: Mapping[str, Any], incoming_pk: str) -> list[StoredMatch]:
        identity = metadata_identity(values)
        if identity is None:
            return []
        if self._buckets is None:
            self._build()
        assert self._buckets is not None
        bucket = identity.duration_ms // DURATION_TOLERANCE_MS
        return [
            match
            for neighbor in (bucket - 1, bucket, bucket + 1)
            for pk, match in self._buckets.get((identity.key, neighbor), {}).items()
            if pk != incoming_pk and abs(self._entries[pk][1] - identity.duration_ms) <= DURATION_TOLERANCE_MS
        ]

    def refresh(self, stable_ids: Iterable[str]) -> None:
        """Reflect inserts, updates, deletions and newly persisted loser remaps."""
        if self._buckets is None:
            return
        self._remaps = self._has_remaps()
        for pk in set(stable_ids):
            old = self._entries.pop(pk, None)
            if old is not None:
                bucket = self._buckets[old[0]]
                bucket.pop(pk, None)
                if not bucket:
                    del self._buckets[old[0]]
            for row in self._read(" AND stable_id = ?", (pk,)):
                self._add(row)

    def _has_remaps(self) -> bool:
        return (
            self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sync_identity_remap'"
            ).fetchone()
            is not None
        )

    def _read(self, where: str = "", params: tuple[str, ...] = ()) -> sqlite3.Cursor:
        loser_filter = (
            " AND NOT EXISTS (SELECT 1 FROM sync_identity_remap r WHERE r.loser_pk = tracks.stable_id)"
            if self._remaps
            else ""
        )
        return self._conn.execute(
            f"SELECT {', '.join(self._columns)} FROM tracks WHERE deleted_at IS NULL{loser_filter}{where}", params
        )

    def _build(self) -> None:
        self._buckets = {}
        columns = protocol.table_columns(self._conn, "tracks")
        self._columns = (
            "stable_id",
            "content_hash",
            "audio_hash" if "audio_hash" in columns else "NULL AS audio_hash",
            "isrc",
            "updated_at",
            "origin_device_id",
            "title",
            "artists_json",
            "duration_ms",
        )
        self._remaps = self._has_remaps()
        for row in self._read():
            self._add(row)

    def _add(self, row: tuple[Any, ...]) -> None:
        identity = metadata_identity(
            dict(
                zip(
                    ("stable_id", "title", "artists_json", "duration_ms"), (row[0], row[6], row[7], row[8]), strict=True
                )
            )
        )
        if identity is None:
            return
        match = _match_from_row(row)
        key = (identity.key, identity.duration_ms // DURATION_TOLERANCE_MS)
        assert self._buckets is not None
        self._buckets.setdefault(key, {})[match.pk] = match
        self._entries[match.pk] = (key, identity.duration_ms)
