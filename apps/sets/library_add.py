"""Add a finished set recording to the library (#15504, parent #10082).

rekordbox adds every recorded file to the Collection when recording stops; Open DJ
mimics that. The joined WAV is upserted into state.db as a track with the same
identity folder ingest gives a local file (inferred tier, reusing a live id that
already holds the path), then appended to an ``opendj`` ``Recordings`` playlist
created on first use. Analysis is left to the normal queue. The fields' comment
is not written: the writer has no track comment column.
"""

from __future__ import annotations

from pathlib import Path

from apps.shared.hashing import sha256_audio_payload
from apps.shared.state.ingest.path_identity import (
    live_inferred_by_path_key,
    resolve_inferred_stable_id,
)
from apps.shared.state.writer import StateWriter, compute_playlist_id

from .recording_track import RecordingTrack

RECORDINGS_PLAYLIST_NAME = "Recordings"
RECORDINGS_VENDOR = "opendj"
RECORDINGS_VENDOR_PL_ID = "recordings"


def recordings_playlist_id() -> str:
    """The deterministic id of the ``Recordings`` playlist."""
    return compute_playlist_id(RECORDINGS_VENDOR, RECORDINGS_VENDOR_PL_ID)


def _is_live_member(writer: StateWriter, playlist_id: str, stable_id: str) -> bool:
    row = writer.raw_conn.execute(
        "SELECT 1 FROM playlist_memberships WHERE playlist_id = ? AND stable_id = ? AND deleted_at IS NULL LIMIT 1",
        (playlist_id, stable_id),
    ).fetchone()
    return row is not None


def add_recording_to_library(writer: StateWriter, wav_path: Path, fields: RecordingTrack) -> str:
    """Upsert the recording as a track, add it to ``Recordings``, return its stable id."""
    path = wav_path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"recording not found: {path}")
    stable_id, tier = resolve_inferred_stable_id(
        str(path), path.stat().st_mtime, live_inferred_by_path_key(writer.raw_conn)
    )
    writer.upsert_track(
        stable_id=stable_id,
        stable_id_tier=tier,
        title=fields.title,
        artists=list(fields.artists),
        album=None,
        isrc=None,
        duration_ms=fields.duration_ms,
        file_path=str(path),
        audio_hash=sha256_audio_payload(path),
    )
    playlist_id = recordings_playlist_id()
    writer.insert_playlist(
        playlist_id=playlist_id,
        name=RECORDINGS_PLAYLIST_NAME,
        vendor=RECORDINGS_VENDOR,
        vendor_pl_id=RECORDINGS_VENDOR_PL_ID,
    )
    if not _is_live_member(writer, playlist_id, stable_id):
        writer.append_playlist_members(playlist_id, [stable_id])
    return stable_id
