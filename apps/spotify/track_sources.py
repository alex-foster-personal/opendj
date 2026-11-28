"""Where a library track was sourced from (CAT-16794): the Source column's store.

One ``track_sources`` row says "this track is in that source playlist on that
service", with the playlist's name and URL as they were last seen. Rows are
provenance, not a mirror: a track removed from its Spotify playlist keeps the
row, because the question the column answers is "which playlist did I find
this in", and that does not change when the playlist is edited later.

Writers:

* the Spotify importer (:mod:`apps.spotify.state_writer`) records every track
  it puts on an imported playlist, matched or placeholder;
* the backfill (:mod:`apps.spotify.source_backfill`) matches the account's
  Spotify playlists against the library by ISRC, then artist + title +
  duration (the importer's own matcher), and records the matched tracks.

A track with no stored row falls back to a derived source at read time
(:func:`derived_source`): its rekordbox library when it has a rekordbox
mapping, else the folder its file sits in. Derived sources are never stored.

Prior art (mimicked, no calibration): rekordbox and Engine DJ mark a streaming
track with its service's logo in the track list, and Mixxx shows only the file
location. None of them names the playlist a track was found in; the logo-first
cell follows rekordbox, and the playlist name is the part they lack.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal, get_args

__all__ = [
    "TRACK_SOURCES_DDL",
    "TRACK_SOURCES_INDEX",
    "MatchedBy",
    "Service",
    "TrackSource",
    "derived_source",
    "matched_by_for_signals",
    "record_sources",
    "sources_for_tracks",
    "spotify_playlist_source",
    "wire_source",
]

Service = Literal["spotify", "soundcloud", "beatport", "bandcamp", "youtube", "itunes", "rekordbox", "local"]
#: How a stored row was decided (isrc, artist_title, placeholder) or, for a
#: derived source, where it came from (library, folder).
MatchedBy = Literal["isrc", "artist_title", "placeholder", "library", "folder"]
_STORED_MATCHED_BY: tuple[str, ...] = ("isrc", "artist_title", "placeholder")

TRACK_SOURCES_DDL = f"""
CREATE TABLE IF NOT EXISTS track_sources (
    stable_id    TEXT NOT NULL REFERENCES tracks(stable_id) ON DELETE CASCADE,
    service      TEXT NOT NULL CHECK (service IN ({", ".join(repr(s) for s in get_args(Service))})),
    source_id    TEXT NOT NULL,
    source_name  TEXT NOT NULL,
    source_url   TEXT,
    matched_by   TEXT NOT NULL CHECK (matched_by IN ({", ".join(repr(m) for m in _STORED_MATCHED_BY)})),
    added_at     TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (stable_id, service, source_id)
)
"""

TRACK_SOURCES_INDEX = "CREATE INDEX IF NOT EXISTS idx_track_sources_source ON track_sources(service, source_id)"

# ``spotify:track:...``, ``https://...``: two or more letters before the colon,
# so a Windows drive letter (``C:``) is still a path.
_URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")

# One IN (...) list per query stays well under SQLite's variable limit.
_READ_CHUNK = 500


@dataclass(frozen=True)
class TrackSource:
    """One source of a track: the service, the source playlist and its link."""

    service: Service
    source_id: str
    name: str
    url: str | None
    matched_by: MatchedBy
    #: When the track was added to the source playlist, if the service says;
    #: stored as the row's added_at (else the write time). Not on the wire.
    found_at: str | None = None


# ----- builders ----------------------------------------------------------------


def spotify_playlist_source(
    playlist_id: str, playlist_name: str, matched_by: MatchedBy, *, added_at: str | None = None
) -> TrackSource:
    """A Spotify playlist source; the URL is the playlist's open.spotify.com page.

    ``added_at`` is Spotify's own "added to this playlist" time; it is
    normalised to the canonical ``+00:00`` form so it orders against write
    times, and an unparseable value is dropped (the write time stands in).
    """
    return TrackSource(
        service="spotify",
        source_id=playlist_id,
        name=playlist_name,
        url=f"https://open.spotify.com/playlist/{playlist_id}",
        matched_by=matched_by,
        found_at=_canonical_utc(added_at),
    )


def _canonical_utc(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC).isoformat()


def wire_source(source: TrackSource) -> dict[str, str | None]:
    """The wire shape of a source (``TrackSourceOut``): no ``found_at``."""
    return {
        "service": source.service,
        "source_id": source.source_id,
        "name": source.name,
        "url": source.url,
        "matched_by": source.matched_by,
    }


def matched_by_for_signals(signals: Sequence[str]) -> MatchedBy:
    """``isrc`` when the matcher agreed on ISRC, else ``artist_title``."""
    return "isrc" if "isrc" in signals else "artist_title"


def derived_source(*, has_rb_mapping: bool, file_path: str | None) -> TrackSource | None:
    """The source a track with no stored row shows: rekordbox, else its folder.

    A streaming or placeholder path (``spotify:track:...``, any ``scheme://``)
    has no folder, so it derives nothing.
    """
    if has_rb_mapping:
        return TrackSource("rekordbox", "rekordbox", "rekordbox", None, "library")
    if not file_path or _URI_SCHEME.match(file_path):
        return None
    path_type = PureWindowsPath if "\\" in file_path else PurePosixPath
    folder = path_type(file_path).parent
    if folder.name == "":
        return None
    return TrackSource("local", str(folder), folder.name, None, "folder")


# ----- reads and writes -----------------------------------------------------------


def _table_exists(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'track_sources'").fetchone()
    return row is not None


def sources_for_tracks(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> dict[str, list[TrackSource]]:
    """Stored sources per track, oldest first (then by name): one read per 500 ids.

    A database the Spotify layer never opened has no ``track_sources`` table,
    which is the honest "no stored source" for every track.
    """
    if not stable_ids or not _table_exists(conn):
        return {}
    out: dict[str, list[TrackSource]] = {}
    unique_ids = list(dict.fromkeys(stable_ids))
    for start in range(0, len(unique_ids), _READ_CHUNK):
        chunk = unique_ids[start : start + _READ_CHUNK]
        placeholders = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT stable_id, service, source_id, source_name, source_url, matched_by "
            f"FROM track_sources WHERE stable_id IN ({placeholders}) "
            "ORDER BY added_at, source_name COLLATE NOCASE, source_id",
            chunk,
        ).fetchall()
        for stable_id, service, source_id, name, url, matched_by in rows:
            out.setdefault(stable_id, []).append(TrackSource(service, source_id, name, url, matched_by))
    return out


def _storable(matched_by: str) -> str:
    if matched_by not in _STORED_MATCHED_BY:
        raise ValueError(f"track_sources stores only {_STORED_MATCHED_BY}, got {matched_by!r}")
    return matched_by


def record_sources(conn: sqlite3.Connection, entries: Iterable[tuple[str, TrackSource]], *, now: str) -> int:
    """Upsert ``(stable_id, source)`` pairs; returns how many were written.

    ``added_at`` is when the track was added to the source playlist when the
    service says (``found_at``), else the write time; a row seen again keeps
    the EARLIER of the two, so the column's first source is the playlist the
    track went into first, and takes the playlist's current name and URL. An
    ISRC match is never downgraded to an artist + title match.
    """
    rows = [
        (stable_id, s.service, s.source_id, s.name, s.url, _storable(s.matched_by), s.found_at or now, now)
        for stable_id, s in entries
    ]
    conn.executemany(
        """
        INSERT INTO track_sources
          (stable_id, service, source_id, source_name, source_url, matched_by, added_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(stable_id, service, source_id) DO UPDATE SET
          source_name = excluded.source_name,
          source_url = excluded.source_url,
          matched_by = CASE WHEN track_sources.matched_by = 'isrc' THEN 'isrc'
                            ELSE excluded.matched_by END,
          added_at = MIN(track_sources.added_at, excluded.added_at),
          updated_at = excluded.updated_at
        """,
        rows,
    )
    return len(rows)
