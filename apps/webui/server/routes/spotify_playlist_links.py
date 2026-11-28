"""Link an ODJ (webui) playlist to an imported Spotify playlist (issue #15214).

``POST /spotify/playlist-links`` writes the playlist pair through
:func:`apps.spotify.state_aux.link_odj_playlist` and returns which tracks of
the two playlists overlap. ``GET /spotify/playlist-links/{odj_playlist_id}``
returns every stored link for that ODJ playlist with the same overlap.

Two decisions close the spec gaps named on the issue:

* Track links are a derived view, not a store. The overlap is recomputed on
  every call with :func:`apps.spotify.matcher_adapter.match_spotify_tracks`
  over the current state of both playlists. A Spotify track is linked exactly
  when the matcher classifies it ``matched`` (ISRC, or confidence >= 0.70 with
  >= 3 signals); ``review`` and ``unmatched`` tracks are returned as not
  linked. No table is added and ``track_vendor_ids`` / ``pending_tracks`` are
  never written, so the view cannot go stale.
* ``spotify_playlist_links`` is keyed by ``vendor_pl_id`` and
  ``odj_playlist_id`` is not unique there, so GET does one indexed lookup of
  the vendor ids for the ODJ playlist, then reads each with
  :func:`apps.spotify.state_aux.fetch_playlist_link`, and returns a list.
* Tombstoned playlists behave as missing and tombstoned memberships are
  excluded from the derived overlap, so deleted library state cannot be
  linked or returned as live data.

Known risk, left for part 2: on the next import of a linked Spotify playlist
the importer's ``_mirror_membership_to_odj`` replaces every membership of the
linked ODJ playlist with the Spotify order, so linking a hand-built ODJ
playlist here makes that re-import overwrite it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from apps.shared.events import publish
from apps.shared.state import db as state_db
from apps.spotify.client import SpotifyTrack
from apps.spotify.link_sync import links_for, sync_links
from apps.spotify.matcher_adapter import LocalTrack, load_local_tracks, match_spotify_tracks
from apps.spotify.state_aux import (
    ODJ_VENDOR,
    VENDOR,
    PlaylistLink,
    ensure_aux_tables,
    fetch_playlist_link,
    link_odj_playlist,
)
from apps.spotify.url_parse import parse_playlist_identifier

from ..playlist_store import PlaylistStore
from .playlist_write import get_playlist_store
from .spotify import _spotify_import_client

router = APIRouter(prefix="/spotify", tags=["spotify"])
MOUNT_UNDER_API_PREFIX = True


class PlaylistLinkIn(BaseModel):
    """An ODJ playlist id and the Spotify playlist (bare id, URI or URL) to link."""

    model_config = ConfigDict(extra="forbid")

    odj_playlist_id: str = Field(min_length=1)
    spotify_playlist: str = Field(min_length=1)


class OverlapTrackOut(BaseModel):
    """The matcher's decision for one Spotify-side track of a link."""

    spotify_position: int
    title: str
    artists: list[str]
    odj_stable_id: str | None
    confidence: float
    signals: list[str]
    status: Literal["matched", "review", "unmatched"]


class PlaylistLinkOut(BaseModel):
    """A stored playlist link plus its recomputed track overlap."""

    vendor_pl_id: str
    spotify_playlist_id: str
    odj_playlist_id: str
    created_at: str
    updated_at: str
    linked_tracks: list[OverlapTrackOut]
    unlinked_tracks: list[OverlapTrackOut]


class PlaylistLinksOut(BaseModel):
    """Every stored link for one ODJ playlist."""

    odj_playlist_id: str
    links: list[PlaylistLinkOut]


# ----- errors and connections ---------------------------------------------


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _state_db_path(request: Request) -> Path:
    configured_path = getattr(request.app.state, "state_db_path", None)
    if configured_path is None:
        raise _error(500, "STATE_DB_UNAVAILABLE", "state database path is not configured")
    return Path(configured_path)


def _spotify_state_playlist_id(vendor_pl_id: str) -> str:
    """Same rule as ``apps.spotify.state_writer._state_playlist_id``."""
    return f"spotify:{vendor_pl_id}"


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return row is not None


def _require_playlist(
    conn: sqlite3.Connection,
    playlist_id: str,
    *,
    vendor: str,
    missing_code: str,
    wrong_vendor_code: str,
) -> None:
    row = conn.execute(
        "SELECT vendor FROM playlists WHERE playlist_id = ? AND deleted_at IS NULL", (playlist_id,)
    ).fetchone()
    if row is None:
        raise _error(404, missing_code, f"playlist not found: {playlist_id}")
    if row[0] != vendor:
        raise _error(422, wrong_vendor_code, f"playlist {playlist_id} has vendor {row[0]!r}, expected {vendor!r}")


# ----- overlap --------------------------------------------------------------


def _member_ids(conn: sqlite3.Connection, playlist_id: str) -> dict[str, int]:
    rows = conn.execute(
        "SELECT stable_id, position FROM playlist_memberships WHERE playlist_id = ? AND deleted_at IS NULL",
        (playlist_id,),
    ).fetchall()
    return {stable_id: position for stable_id, position in rows}


def _spotify_side_tracks(
    conn: sqlite3.Connection,
    spotify_playlist_id: str,
    library: list[LocalTrack],
) -> list[tuple[int, SpotifyTrack]]:
    """Matched members (library tracks) plus ``pending`` rows, by position.

    Members come from :func:`load_local_tracks`, which already drops the
    ``spotify-pending:*`` placeholders; their Spotify data lives in the
    ``pending_tracks`` row instead. Only rows with ``status = 'pending'``
    are read: purchased, resolved and abandoned rows are not live tracks.
    """
    members = _member_ids(conn, spotify_playlist_id)
    side = [
        (
            members[track.stable_id],
            SpotifyTrack(
                spotify_id=None,
                spotify_uri=f"state:{track.stable_id}",
                isrc=track.isrc,
                title=track.title,
                artists=track.artists,
                album="",
                duration_ms=track.duration_ms or 0,
                is_local=False,
            ),
        )
        for track in library
        if track.stable_id in members
    ]
    pending_rows = conn.execute(
        "SELECT position, spotify_uri, isrc, title, artist, album, duration_ms FROM pending_tracks "
        "WHERE playlist_id = ? AND status = 'pending'",
        (spotify_playlist_id,),
    ).fetchall()
    side.extend(
        (
            position,
            SpotifyTrack(
                spotify_id=None,
                spotify_uri=spotify_uri,
                isrc=isrc,
                title=title,
                artists=tuple(a for a in artist.split(", ") if a),
                album=album or "",
                duration_ms=duration_ms or 0,
                is_local=False,
            ),
        )
        for position, spotify_uri, isrc, title, artist, album, duration_ms in pending_rows
    )
    return sorted(side, key=lambda item: item[0])


def _overlap(conn: sqlite3.Connection, link: PlaylistLink) -> tuple[list[OverlapTrackOut], list[OverlapTrackOut]]:
    library = load_local_tracks(conn)
    sources = _spotify_side_tracks(conn, link.spotify_playlist_id, library)
    odj_members = _member_ids(conn, link.odj_playlist_id)
    targets = [track for track in library if track.stable_id in odj_members]
    result = match_spotify_tracks([track for _, track in sources], targets)
    linked: list[OverlapTrackOut] = []
    unlinked: list[OverlapTrackOut] = []
    for (position, _), pair in zip(sources, result.pairs, strict=True):
        out = OverlapTrackOut(
            spotify_position=position,
            title=pair.source.title,
            artists=list(pair.source.artists),
            odj_stable_id=pair.target.stable_id if pair.target is not None else None,
            confidence=pair.confidence,
            signals=list(pair.signals),
            status=pair.status,
        )
        if pair.status == "matched":
            linked.append(out)
        elif pair.status in ("review", "unmatched"):
            unlinked.append(out)
    return linked, unlinked


def _link_out(conn: sqlite3.Connection, link: PlaylistLink) -> PlaylistLinkOut:
    linked, unlinked = _overlap(conn, link)
    return PlaylistLinkOut(
        vendor_pl_id=link.vendor_pl_id,
        spotify_playlist_id=link.spotify_playlist_id,
        odj_playlist_id=link.odj_playlist_id,
        created_at=link.created_at,
        updated_at=link.updated_at,
        linked_tracks=linked,
        unlinked_tracks=unlinked,
    )


# ----- routes ---------------------------------------------------------------


@router.post("/playlist-links", response_model=PlaylistLinkOut)
def post_playlist_link(body: PlaylistLinkIn, request: Request) -> PlaylistLinkOut:
    """Link an ODJ playlist to an imported Spotify playlist; return the overlap."""
    try:
        vendor_pl_id = parse_playlist_identifier(body.spotify_playlist)
    except ValueError as exc:
        raise _error(422, "SPOTIFY_PLAYLIST_ID_INVALID", str(exc)) from exc
    spotify_playlist_id = _spotify_state_playlist_id(vendor_pl_id)

    conn = state_db.open_rw(_state_db_path(request), apply_schema=False)
    try:
        _require_playlist(
            conn,
            body.odj_playlist_id,
            vendor=ODJ_VENDOR,
            missing_code="ODJ_PLAYLIST_NOT_FOUND",
            wrong_vendor_code="ODJ_PLAYLIST_NOT_WEBUI",
        )
        _require_playlist(
            conn,
            spotify_playlist_id,
            vendor=VENDOR,
            missing_code="SPOTIFY_PLAYLIST_NOT_IMPORTED",
            wrong_vendor_code="SPOTIFY_PLAYLIST_NOT_SPOTIFY",
        )
        conn.execute("BEGIN IMMEDIATE")
        try:
            link = link_odj_playlist(
                conn,
                vendor_pl_id=vendor_pl_id,
                spotify_playlist_id=spotify_playlist_id,
                odj_playlist_id=body.odj_playlist_id,
            )
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        return _link_out(conn, link)
    finally:
        conn.close()


@router.get("/playlist-links/{odj_playlist_id}", response_model=PlaylistLinksOut)
def get_playlist_links(odj_playlist_id: str, request: Request) -> PlaylistLinksOut:
    """Return every stored Spotify link for an ODJ playlist, with its overlap."""
    try:
        conn = state_db.open_ro(_state_db_path(request))
    except FileNotFoundError as exc:
        raise _error(500, "STATE_DB_UNAVAILABLE", str(exc)) from exc
    try:
        _require_playlist(
            conn,
            odj_playlist_id,
            vendor=ODJ_VENDOR,
            missing_code="ODJ_PLAYLIST_NOT_FOUND",
            wrong_vendor_code="ODJ_PLAYLIST_NOT_WEBUI",
        )
        # fetch_playlist_link runs ensure_aux_tables; its CREATE ... IF NOT
        # EXISTS is a no-op SQLite allows on this read-only handle only once
        # the tables exist, so a DB that never stored a link returns early.
        if not _table_exists(conn, "spotify_playlist_links"):
            return PlaylistLinksOut(odj_playlist_id=odj_playlist_id, links=[])
        vendor_ids = [
            row[0]
            for row in conn.execute(
                "SELECT vendor_pl_id FROM spotify_playlist_links WHERE odj_playlist_id = ? ORDER BY vendor_pl_id",
                (odj_playlist_id,),
            ).fetchall()
        ]
        links: list[PlaylistLinkOut] = []
        for vendor_pl_id in vendor_ids:
            link = fetch_playlist_link(conn, vendor_pl_id)
            if link is None:
                raise _error(500, "PLAYLIST_LINK_VANISHED", f"link {vendor_pl_id} vanished mid-read")
            links.append(_link_out(conn, link))
        return PlaylistLinksOut(odj_playlist_id=odj_playlist_id, links=links)
    finally:
        conn.close()


# ----- additive sync (SPOT-16794) --------------------------------------------


class LinkSyncOut(BaseModel):
    """One link's sync: what was new on Spotify, what was appended, what is not owned."""

    vendor_pl_id: str
    spotify_name: str
    odj_playlist_id: str
    new_on_spotify: int
    added: list[str]
    already_in_playlist: int
    not_owned: list[str]


class LinksSyncOut(BaseModel):
    odj_playlist_id: str | None
    dry_run: bool
    links: list[LinkSyncOut]


def _run_link_sync(
    request: Request, store: PlaylistStore, odj_playlist_id: str | None, *, dry_run: bool
) -> LinksSyncOut:
    conn = state_db.open_rw(_state_db_path(request), apply_schema=False)
    try:
        ensure_aux_tables(conn)
        links = links_for(conn, odj_playlist_id)
        if odj_playlist_id is not None and not links:
            raise _error(404, "PLAYLIST_LINK_NOT_FOUND", f"no live Spotify link for playlist {odj_playlist_id}")
        client = _spotify_import_client(interactive=False)
        plans = sync_links(
            conn,
            client=client,
            links=links,
            append_tracks=store.add_memberships,
            dry_run=dry_run,
        )
    finally:
        conn.close()
    changed = [plan.odj_playlist_id for plan in plans if plan.to_add and not dry_run]
    if changed:
        publish("library.changed", {"kind": "playlists", "ids": changed})
    return LinksSyncOut(
        odj_playlist_id=odj_playlist_id,
        dry_run=dry_run,
        links=[LinkSyncOut(**plan.to_json()) for plan in plans],
    )


@router.post("/playlist-links:sync", response_model=LinksSyncOut, operation_id="sync_all_spotify_playlist_links")
def sync_all_playlist_links(
    request: Request,
    dry_run: bool = False,
    store: PlaylistStore = Depends(get_playlist_store),  # noqa: B008
) -> LinksSyncOut:
    """Append what is new on every linked Spotify playlist to its Open DJ playlist (additive, undoable)."""
    return _run_link_sync(request, store, None, dry_run=dry_run)


@router.post(
    "/playlist-links/{odj_playlist_id}:sync", response_model=LinksSyncOut, operation_id="sync_spotify_playlist_link"
)
def sync_playlist_link(
    odj_playlist_id: str,
    request: Request,
    dry_run: bool = False,
    store: PlaylistStore = Depends(get_playlist_store),  # noqa: B008
) -> LinksSyncOut:
    """Append what is new on this playlist's linked Spotify playlist(s); 404 when it has no live link."""
    return _run_link_sync(request, store, odj_playlist_id, dry_run=dry_run)
