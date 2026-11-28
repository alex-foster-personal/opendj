"""Rekordbox folders into a flat library (LIBORG-16489).

``GET  /api/v1/rekordbox/folders/plan``   read-only: the folder marks and moves still missing
``POST /api/v1/rekordbox/folders/apply``  write them, journaled on ``X-Undo-Session``

Reads a byte copy of rekordbox's master.db (never the live file in place) and
never writes to rekordbox. Agents drive the same routes with
``opendj api GET /api/v1/rekordbox/folders/plan``.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from apps.shared import platform_paths
from apps.shared.rekordbox_db import decrypt_to_plain
from apps.shared.events import publish
from apps.shared.state.ingest import rekordbox_folders as rbf

from .library_org import Reader, Session

router = APIRouter(prefix="/rekordbox/folders", tags=["library-organization"])
MOUNT_UNDER_API_PREFIX = True


class FolderMoveOut(BaseModel):
    playlist_id: str
    name: str
    changes: dict[str, str]


class FolderPlanOut(BaseModel):
    rekordbox_folders: int
    moves: list[FolderMoveOut]
    is_noop: bool


class FolderApplyOut(BaseModel):
    applied: list[str]
    skipped: list[dict[str, str]]


def _read_live_tree() -> list[rbf.RbTreeRow]:
    from pyrekordbox import Rekordbox6Database

    live = Path(platform_paths.REKORDBOX_LIVE_DB)
    if not live.exists():
        raise HTTPException(404, {"code": "rekordbox_not_found", "message": f"no rekordbox library at {live}"})
    with tempfile.TemporaryDirectory(prefix="rb-folders-") as tmp:
        copy = Path(tmp) / live.name
        for suffix in ("", "-wal", "-shm"):
            source = live.with_name(live.name + suffix)
            if source.exists():
                shutil.copy2(source, copy.with_name(copy.name + suffix))
        plain = decrypt_to_plain(copy, Path(tmp) / "master.plain.db")
        rb = Rekordbox6Database(path=str(plain), unlock=False)
        try:
            return rbf.read_rb_tree(rb)
        finally:
            rb.close()
            rb.engine.dispose()


def _plan(reader: Reader, tree: list[rbf.RbTreeRow]) -> FolderPlanOut:
    moves = rbf.plan_folder_moves(reader, tree)
    return FolderPlanOut(
        rekordbox_folders=sum(1 for r in tree if r.is_folder),
        moves=[FolderMoveOut(playlist_id=m.playlist_id, name=m.name, changes=m.changes) for m in moves],
        is_noop=not moves,
    )


@router.get("/plan", response_model=FolderPlanOut)
def get_folder_plan(reader: Reader) -> FolderPlanOut:
    return _plan(reader, _read_live_tree())


@router.post("/apply", response_model=FolderApplyOut)
def post_folder_apply(session: Session) -> FolderApplyOut:
    tree = _read_live_tree()
    moves = rbf.plan_folder_moves(session.writer.raw_conn, tree)
    report = rbf.apply_folder_moves(session.writer, session.undo_session, moves)
    if report.applied:
        publish("library.changed", {"kind": "playlists", "ids": []})
    return FolderApplyOut(applied=report.applied, skipped=report.skipped)
