"""Direct-file library ingest and shared track-order target selection."""

from __future__ import annotations

import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from apps.dedup.http import open_hash_duplicate_recorder
from apps.shared import audio_playable, fs_residency
from apps.shared.paths import AUDIO_EXTENSIONS
from apps.shared.scan_mass_missing import MassMissingError
from apps.shared.state import db as state_db
from apps.shared.state.ingest import folder
from apps.shared.state.writer import StateWriter
from apps.shared.stem_outputs import is_stem_output
from apps.webui.server import ingest_enrichment
from apps.webui.server.dedup_review_ops import dedup_db_path

router = APIRouter(prefix="/ingest", tags=["ingest"])
MOUNT_UNDER_API_PREFIX = True


class IngestTrackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, description="Absolute audio path on the engine's filesystem")


class IngestTrackOut(BaseModel):
    stable_id: str
    file_path: str
    inserted: bool


def _validate_audio(path: Path) -> None:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise HTTPException(422, "path must name a regular audio file")
    if path.suffix.lower() not in AUDIO_EXTENSIONS:
        raise HTTPException(422, "unsupported audio extension")
    if fs_residency.is_dataless_stub(info):
        raise HTTPException(422, "download this cloud file locally before adding it")
    if is_stem_output(path):
        raise HTTPException(422, "stem outputs cannot be added as library tracks")
    audio_playable.probe_playable_audio(path)


@router.post("/track", response_model=IngestTrackOut)
def add_track(body: IngestTrackIn, request: Request) -> IngestTrackOut:
    """Add exactly one engine-local file, preserving library identity on repeat adds."""
    path = Path(body.path)
    if not path.is_absolute():
        raise HTTPException(422, "path must be absolute on the engine's filesystem")
    try:
        try:
            path = path.resolve(strict=True)
        except ValueError as exc:
            raise HTTPException(422, "invalid audio path") from exc
        _validate_audio(path)
        return _ingest_track(path, request)
    except FileNotFoundError as exc:
        raise HTTPException(404, "audio file not found; check its engine-local path") from exc
    except PermissionError as exc:
        raise HTTPException(403, "grant the engine read access to this file") from exc
    except (audio_playable.UnplayableAudioError, MassMissingError) as exc:
        raise HTTPException(422, str(exc)) from exc


@contextmanager
def _state_connection(request: Request) -> Iterator[sqlite3.Connection]:
    """Translate expected state-store availability failures, retaining internal errors."""
    try:
        try:
            configured = getattr(request.app.state, "state_db_path", None)
            if configured is None or not Path(configured).is_file():
                raise HTTPException(503, "state DB unavailable; initialize the library first")
            conn = state_db.open_rw(Path(configured))
        except (FileNotFoundError, PermissionError) as exc:
            raise HTTPException(503, "state DB unavailable; check library storage access") from exc
        try:
            yield conn
        finally:
            conn.close()
    except sqlite3.OperationalError as exc:
        # Extended codes (e.g. READONLY_DIRECTORY) share the low-byte primary code.
        code = getattr(exc, "sqlite_errorcode", 0) or 0
        if code & 0xFF in {
            sqlite3.SQLITE_CANTOPEN,
            sqlite3.SQLITE_IOERR,
            sqlite3.SQLITE_READONLY,
        }:
            raise HTTPException(503, "state DB unavailable; check library storage write access") from exc
        raise


def _ingest_track(path: Path, request: Request) -> IngestTrackOut:
    with _state_connection(request) as conn:
        with StateWriter(conn, actor="webui") as writer, writer.transaction():
            before_ids = {row[0] for row in conn.execute("SELECT stable_id FROM tracks")}
            report = folder.ingest_folder(
                writer,
                [path],
                dry_run=False,
                restore_removed=True,
                open_duplicate_recorder=lambda: open_hash_duplicate_recorder(dedup_db_path()),
            )
            if (
                report.files_rejected_unplayable
                or report.files_dataless
                or report.files_skipped_stem_output
                or report.unreadable_roots
                or report.tracks_skipped
            ):
                raise HTTPException(422, "selected file was refused; nothing was committed")
            row = conn.execute(
                "SELECT stable_id FROM tracks WHERE file_path = ? AND deleted_at IS NULL "
                "ORDER BY CASE stable_id_tier WHEN 'isrc' THEN 0 "
                "WHEN 'fingerprint' THEN 1 ELSE 2 END, stable_id LIMIT 1",
                (str(path),),
            ).fetchone()
            if row is None:
                raise HTTPException(422, "selected file produced no library track; nothing was committed")
            _validate_audio(path)  # Refuse disappearance/corruption even when a previous row exists.
            result = IngestTrackOut(
                stable_id=str(row[0]),
                file_path=str(path),
                inserted=row[0] not in before_ids,
            )
        ingest_enrichment.coordinator_for(request.app).register(
            f"direct-file-{uuid4().hex}",
            [result.stable_id],
            "direct-file",
            duplicates=report.content_duplicates,
        )
        return result


def select_track_target(stable_id: str, targets: list[tuple[str, str]]) -> tuple[str, str]:
    """Return exactly one on-disk target, or reject the invalid order."""
    selected = [(sid, path) for sid, path in targets if sid == stable_id]
    if len(selected) != 1:
        raise HTTPException(422, f"track {stable_id!r} is not an on-disk library track")
    return selected[0]
