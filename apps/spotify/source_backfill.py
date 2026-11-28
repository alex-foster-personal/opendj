"""Backfill the Source column from the account's Spotify playlists (CAT-16794).

the maintainer builds playlists on Spotify before he buys the tracks, so a track he
already owns usually sits in one of his Spotify playlists. This walks the
account's playlists, matches each one's tracks against the library (ISRC
first, then the same normalised title and a shared artist, using the
importer's normalisers; see :meth:`LibraryIndex.match`), and records every
match in ``track_sources``. It writes nothing else: no playlist, membership,
placeholder or vendor id, so running it twice only refreshes names.

By default only playlists the account OWNS are read: those are the ones he
built. ``include_followed`` adds the ones he follows.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from apps.shared.state import sync_stamp

from .account import AccountPlaylist, list_account_playlists
from .client import SpotifyClient, SpotifyTrack
from .matcher_adapter import LocalTrack, load_local_tracks, normalise_artist, normalise_title
from .state_aux import ensure_aux_tables
from .track_sources import MatchedBy, TrackSource, record_sources, spotify_playlist_source

__all__ = ["BackfillSummary", "LibraryIndex", "backfill_spotify_sources"]


@dataclass
class BackfillSummary:
    """What one backfill run read and wrote."""

    playlists_read: int = 0
    playlists_skipped_followed: int = 0
    playlists_failed: list[str] = field(default_factory=list)
    rows_written: int = 0
    tracks_sourced: set[str] = field(default_factory=set)
    by_matched_by: Counter[str] = field(default_factory=Counter)
    dry_run: bool = False

    def to_json(self) -> dict[str, object]:
        return {
            "playlists_read": self.playlists_read,
            "playlists_skipped_followed": self.playlists_skipped_followed,
            "playlists_failed": self.playlists_failed,
            "rows_written": self.rows_written,
            "tracks_sourced": len(self.tracks_sourced),
            "by_matched_by": dict(self.by_matched_by),
            "dry_run": self.dry_run,
        }


@dataclass(frozen=True)
class LibraryIndex:
    """The library keyed two ways: ISRC, and (normalised title, normalised artist)."""

    by_isrc: dict[str, str]
    by_title_artist: dict[tuple[str, str], list[LocalTrack]]

    @classmethod
    def build(cls, targets: list[LocalTrack]) -> LibraryIndex:
        by_isrc: dict[str, str] = {}
        by_title_artist: dict[tuple[str, str], list[LocalTrack]] = {}
        for track in sorted(targets, key=lambda t: t.stable_id):
            if track.isrc:
                by_isrc.setdefault(track.isrc.upper(), track.stable_id)
            title = normalise_title(track.title)
            for artist in {normalise_artist(a) for a in track.artists} - {""}:
                if title:
                    by_title_artist.setdefault((title, artist), []).append(track)
        return cls(by_isrc, by_title_artist)

    def match(self, src: SpotifyTrack) -> tuple[str, MatchedBy] | None:
        """ISRC first; else the same title and any shared artist, nearest duration winning.

        Duration is a tie-break, not a gate: the radio edit in a Spotify
        playlist and the extended mix bought later came from that playlist.
        """
        if src.isrc and src.isrc.upper() in self.by_isrc:
            return self.by_isrc[src.isrc.upper()], "isrc"
        title = normalise_title(src.title)
        candidates = [
            track
            for artist in {normalise_artist(a) for a in src.artists} - {""}
            for track in self.by_title_artist.get((title, artist), [])
        ]
        if not title or not candidates:
            return None
        nearest = min(candidates, key=lambda t: (abs((t.duration_ms or 0) - src.duration_ms), t.stable_id))
        return nearest.stable_id, "artist_title"


def _playlist_matches(
    client: SpotifyClient, playlist: AccountPlaylist, library: LibraryIndex
) -> list[tuple[str, TrackSource]]:
    """The (stable_id, source) pairs one playlist's library tracks give, ISRC preferred."""
    fetched = client.fetch_playlist(playlist.spotify_id)
    best: dict[str, tuple[MatchedBy, str | None]] = {}
    for src in fetched.tracks:
        hit = library.match(src)
        if hit is None:
            continue
        stable_id, matched_by = hit
        prior = best.get(stable_id)
        if prior is None:
            best[stable_id] = (matched_by, src.added_at)
        elif prior[0] != "isrc":
            best[stable_id] = (matched_by, prior[1] or src.added_at)
    return [
        (stable_id, spotify_playlist_source(playlist.spotify_id, playlist.name, matched_by, added_at=added_at))
        for stable_id, (matched_by, added_at) in best.items()
    ]


def backfill_spotify_sources(
    conn: sqlite3.Connection,
    *,
    client: SpotifyClient,
    include_followed: bool = False,
    dry_run: bool = False,
    progress: Callable[[str], None] | None = None,
) -> BackfillSummary:
    """Record a Spotify source for every library track found in the account's playlists.

    ``conn`` is a read-write state connection (read-only is enough for a dry
    run, which writes nothing, not even the table). Each playlist commits on its
    own, so an interrupted run keeps what it finished. A playlist Spotify
    refuses (deleted, private to someone else) is named in
    ``playlists_failed`` and the walk continues.
    """
    say = progress or (lambda _msg: None)
    summary = BackfillSummary(dry_run=dry_run)
    if not dry_run:
        ensure_aux_tables(conn)
    targets = load_local_tracks(conn)
    library = LibraryIndex.build(targets)
    account = list_account_playlists(client)
    say(f"{len(account.playlists)} playlists on the account, {len(targets)} library tracks")
    for playlist in account.playlists:
        if not playlist.owned and not include_followed:
            summary.playlists_skipped_followed += 1
            continue
        try:
            entries = _playlist_matches(client, playlist, library)
        except Exception as exc:  # noqa: BLE001 -- one bad playlist must not end the walk; it is reported
            summary.playlists_failed.append(f"{playlist.spotify_id} {playlist.name}: {exc}")
            say(f"FAILED {playlist.name}: {exc}")
            continue
        summary.playlists_read += 1
        for stable_id, source in entries:
            summary.tracks_sourced.add(stable_id)
            summary.by_matched_by[source.matched_by] += 1
        say(f"{playlist.name}: {len(entries)} library tracks")
        if dry_run or not entries:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            summary.rows_written += record_sources(conn, entries, now=sync_stamp.canonical_now())
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    return summary
