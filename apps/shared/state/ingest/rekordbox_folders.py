"""Bring rekordbox's playlist folders into a library that was ingested flat (LIBORG-16489).

A library ingested before the folder-aware ingest (#16006) holds every
rekordbox folder as an empty flat playlist, and every list that lived in a
folder at the root. Nothing in the app re-runs the ingest, so the folders never
show. This module reads only rekordbox's playlist tree, plans the placements the
ingest would make (folder rows become ``kind = 'folder'``, each list moves under
its folder), and applies them through ``library_org.organize_playlist`` so every
move is journaled on an undo stack.

Pure planning over a read connection; the caller owns opening rekordbox and the
state writer.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from apps.shared.state import library_org
from apps.shared.state.writer import StateWriter, compute_playlist_id

#: djmdPlaylist.Attribute of a folder row (same rule as the ingest, issue #15621).
RB_FOLDER_ATTRIBUTE = 1


@dataclass(frozen=True)
class RbTreeRow:
    """One djmdPlaylist row, tree fields only."""

    rb_id: str
    name: str
    rb_parent_id: str | None
    is_folder: bool


@dataclass(frozen=True)
class FolderMove:
    """One organization write: make ``playlist_id`` a folder, or put it under one."""

    playlist_id: str
    name: str
    changes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class FolderApplyReport:
    applied: list[str]
    skipped: list[dict[str, str]]


def read_rb_tree(rb_db: Any) -> list[RbTreeRow]:
    """The playlist tree of an open ``Rekordbox6Database`` (no track lists read)."""
    rows: list[RbTreeRow] = []
    for p in rb_db.get_playlist():
        parent = getattr(p, "ParentID", None)
        rows.append(
            RbTreeRow(
                rb_id=str(p.ID),
                name=p.Name or "",
                rb_parent_id=None if parent in (None, "", "root") else str(parent),
                is_folder=getattr(p, "Attribute", None) == RB_FOLDER_ATTRIBUTE,
            )
        )
    return rows


def _live_rows(conn: sqlite3.Connection) -> dict[str, tuple[str | None, str]]:
    rows = conn.execute("SELECT playlist_id, parent_id, kind FROM playlists WHERE deleted_at IS NULL").fetchall()
    return {str(r[0]): (r[1], str(r[2])) for r in rows}


def plan_folder_moves(conn: sqlite3.Connection, tree: Iterable[RbTreeRow]) -> list[FolderMove]:
    """Folder marks first, then parent moves, each only where the library differs.

    A rekordbox row with no Open DJ playlist is skipped (never created here), a
    parent that is not a rekordbox folder leaves the list where it is, and a list
    already filed under a parent in Open DJ stays there (the owner's own filing wins).
    """
    live = _live_rows(conn)
    rows = list(tree)
    folder_ids = {compute_playlist_id("rekordbox", r.rb_id) for r in rows if r.is_folder}
    moves: list[FolderMove] = []
    for r in sorted((r for r in rows if r.is_folder), key=lambda r: r.rb_id):
        pl_id = compute_playlist_id("rekordbox", r.rb_id)
        if pl_id in live and live[pl_id][1] != "folder":
            moves.append(FolderMove(pl_id, r.name, {"kind": "folder"}))
    for r in rows:
        if r.rb_parent_id is None:
            continue
        pl_id = compute_playlist_id("rekordbox", r.rb_id)
        parent_id = compute_playlist_id("rekordbox", r.rb_parent_id)
        if pl_id not in live or parent_id not in folder_ids or parent_id not in live:
            continue
        if live[pl_id][0] is None:
            moves.append(FolderMove(pl_id, r.name, {"parent_id": parent_id}))
    return moves


def apply_folder_moves(writer: StateWriter, undo_session: str, moves: Iterable[FolderMove]) -> FolderApplyReport:
    """Write each move on ``undo_session``; a refused move is reported, never fatal."""
    applied: list[str] = []
    skipped: list[dict[str, str]] = []
    for move in moves:
        try:
            library_org.organize_playlist(writer, undo_session, move.playlist_id, dict(move.changes))
        except library_org.OrgError as exc:
            skipped.append({"playlist_id": move.playlist_id, "name": move.name, "reason": exc.message})
            continue
        applied.append(move.playlist_id)
    return FolderApplyReport(applied=applied, skipped=skipped)
