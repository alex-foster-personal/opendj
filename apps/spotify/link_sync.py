"""Pull new Spotify tracks into the linked Open DJ playlist (SPOT-link sync).

A link (``spotify_playlist_links``) pairs an Open DJ playlist with a Spotify
playlist. Before this module the only way a link moved tracks was a full
re-import, which REPLACES the Open DJ playlist with the Spotify order and so
drops every track added or reordered on the Open DJ side; nothing ran it on
a schedule, so a linked playlist never saw what was added on Spotify.

This sync is additive. For each link it reads the Spotify playlist, takes
the tracks this link has not seen before (``spotify_link_sync_seen``), and
appends the ones the library owns (ISRC, else the same normalised title and
a shared artist, the Source backfill's rule) to the end of the Open DJ
playlist, in Spotify order, skipping any already there. The append goes
through the caller's playlist writer, so it is one undoable edit in the
playlist history. Unowned tracks are reported, not added. Every new Spotify
track is then marked seen, so a track removed on the Open DJ side is not
re-added on the next sync, and every matched track is recorded as sourced
from that playlist (the Source column).

The first sync of a link sees every track, so it fills the Open DJ playlist
with whatever it owns from the Spotify playlist and is missing.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from apps.shared.state import sync_stamp

from .client import SpotifyClient
from .matcher_adapter import load_local_tracks
from .source_backfill import LibraryIndex
from .state_aux import ensure_aux_tables
from .track_sources import TrackSource, record_sources, spotify_playlist_source

__all__ = ["LinkSyncPlan", "apply_link_sync", "links_for", "plan_link_sync", "sync_links"]

#: Appends ``stable_ids`` to the end of an Open DJ playlist as one edit.
AppendTracks = Callable[[str, list[str]], object]


@dataclass
class LinkSyncPlan:
    """What one link's sync found and will (or did) write."""

    vendor_pl_id: str
    spotify_name: str
    odj_playlist_id: str
    new_on_spotify: list[str] = field(default_factory=list)  # spotify URIs not seen before
    to_add: list[str] = field(default_factory=list)  # stable_ids, Spotify order
    already_in_playlist: int = 0
    not_owned: list[str] = field(default_factory=list)  # "Artist - Title"
    sources: list[tuple[str, TrackSource]] = field(default_factory=list)

    def to_json(self) -> dict[str, object]:
        return {
            "vendor_pl_id": self.vendor_pl_id,
            "spotify_name": self.spotify_name,
            "odj_playlist_id": self.odj_playlist_id,
            "new_on_spotify": len(self.new_on_spotify),
            "added": self.to_add,
            "already_in_playlist": self.already_in_playlist,
            "not_owned": self.not_owned,
        }


def links_for(conn: sqlite3.Connection, odj_playlist_id: str | None) -> list[tuple[str, str]]:
    """``(vendor_pl_id, odj_playlist_id)`` for every live link, or one Open DJ playlist's."""
    sql = (
        "SELECT l.vendor_pl_id, l.odj_playlist_id FROM spotify_playlist_links l "
        "JOIN playlists p ON p.playlist_id = l.odj_playlist_id AND p.deleted_at IS NULL"
    )
    if odj_playlist_id is None:
        return [tuple(r) for r in conn.execute(sql + " ORDER BY l.vendor_pl_id")]
    return [tuple(r) for r in conn.execute(sql + " WHERE l.odj_playlist_id = ?", (odj_playlist_id,))]


def _seen_uris(conn: sqlite3.Connection, vendor_pl_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT spotify_uri FROM spotify_link_sync_seen WHERE vendor_pl_id = ?", (vendor_pl_id,)
    ).fetchall()
    return {r[0] for r in rows}


def _live_members(conn: sqlite3.Connection, playlist_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT stable_id FROM playlist_memberships WHERE playlist_id = ? AND deleted_at IS NULL", (playlist_id,)
    ).fetchall()
    return {r[0] for r in rows}


def plan_link_sync(
    conn: sqlite3.Connection,
    *,
    client: SpotifyClient,
    vendor_pl_id: str,
    odj_playlist_id: str,
    library: LibraryIndex | None = None,
) -> LinkSyncPlan:
    """Read the Spotify playlist and decide the append; writes no rows (only the aux DDL)."""
    ensure_aux_tables(conn)
    playlist = client.fetch_playlist(vendor_pl_id, use_cache=False)
    index = library if library is not None else LibraryIndex.build(load_local_tracks(conn))
    seen = _seen_uris(conn, vendor_pl_id)
    members = _live_members(conn, odj_playlist_id)
    plan = LinkSyncPlan(vendor_pl_id, playlist.name, odj_playlist_id)
    for track in playlist.tracks:
        if track.spotify_uri in seen or track.spotify_uri in plan.new_on_spotify:
            continue
        plan.new_on_spotify.append(track.spotify_uri)
        hit = index.match(track)
        if hit is None:
            plan.not_owned.append(f"{track.artists_joined} - {track.title}")
            continue
        stable_id, matched_by = hit
        plan.sources.append(
            (stable_id, spotify_playlist_source(vendor_pl_id, playlist.name, matched_by, added_at=track.added_at))
        )
        if stable_id in members or stable_id in plan.to_add:
            plan.already_in_playlist += 1
        else:
            plan.to_add.append(stable_id)
    return plan


def apply_link_sync(conn: sqlite3.Connection, plan: LinkSyncPlan, *, append_tracks: AppendTracks) -> None:
    """Append, then mark the new Spotify tracks seen and record their sources.

    The append runs first: if it raises, nothing is marked seen, so the next
    sync tries the same tracks again.
    """
    if plan.to_add:
        append_tracks(plan.odj_playlist_id, plan.to_add)
    now = sync_stamp.canonical_now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT OR IGNORE INTO spotify_link_sync_seen (vendor_pl_id, spotify_uri, first_seen_at) VALUES (?, ?, ?)",
            [(plan.vendor_pl_id, uri, now) for uri in plan.new_on_spotify],
        )
        record_sources(conn, plan.sources, now=now)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def sync_links(
    conn: sqlite3.Connection,
    *,
    client: SpotifyClient,
    links: Sequence[tuple[str, str]],
    append_tracks: AppendTracks,
    dry_run: bool = False,
) -> list[LinkSyncPlan]:
    """Plan and (unless ``dry_run``) apply every link; one library read for all."""
    library = LibraryIndex.build(load_local_tracks(conn))
    plans: list[LinkSyncPlan] = []
    for vendor_pl_id, odj_playlist_id in links:
        plan = plan_link_sync(
            conn, client=client, vendor_pl_id=vendor_pl_id, odj_playlist_id=odj_playlist_id, library=library
        )
        if not dry_run:
            apply_link_sync(conn, plan, append_tracks=append_tracks)
        plans.append(plan)
    return plans
