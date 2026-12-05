"""A finished recording lands in state.db and a Recordings playlist (issue #15504).

[if] a recording is not one track in one Recordings playlist [then] it is lost from the library, [else stop].
"""

from __future__ import annotations

import sqlite3
import struct
import wave
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.sets.library_add import add_recording_to_library, recordings_playlist_id
from apps.sets.recording_track import RecordingTrack
from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter

pytestmark = pytest.mark.requirement("SET-17164")


@pytest.fixture
def writer(tmp_path: Path) -> Iterator[StateWriter]:
    conn = state_db.open_rw(tmp_path / "state.db")
    t0 = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
    counter = {"n": 0}

    def clock() -> datetime:
        counter["n"] += 1
        return t0.replace(microsecond=counter["n"])

    w = StateWriter(conn, bus=FakeEventBus(), clock=clock, actor="unit-test")
    try:
        yield w
    finally:
        w.close()
        conn.close()


def _wav(path: Path, seed: int) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(struct.pack("<4h", seed, -seed, seed, 0) + b"\x00\x00" * 3996)
    return path


def _fields(title: str) -> RecordingTrack:
    return RecordingTrack(title=title, artists=("Open DJ",), comment="", duration_ms=500)


def _live_members(conn: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            "SELECT stable_id FROM playlist_memberships WHERE playlist_id = ? AND deleted_at IS NULL ORDER BY position",
            (recordings_playlist_id(),),
        )
    ]


def _live_recordings_playlists(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return conn.execute(
        "SELECT playlist_id, vendor FROM playlists WHERE name = 'Recordings' AND deleted_at IS NULL"
    ).fetchall()


def test_one_recording_is_one_track_in_one_recordings_playlist(writer: StateWriter, tmp_path: Path) -> None:
    """[if] one recording is added to a fresh state.db [then] one track with the WAV path, title and duration sits in one Recordings playlist."""
    wav = _wav(tmp_path / "set-1.wav", 7)
    sid = add_recording_to_library(writer, wav, _fields("Set 2026-12-02 21:00"))
    conn = writer.raw_conn
    tracks = conn.execute(
        "SELECT stable_id, file_path, title, duration_ms, stable_id_tier FROM tracks WHERE deleted_at IS NULL"
    ).fetchall()
    assert tracks == [(sid, str(wav.resolve()), "Set 2026-12-02 21:00", 500, "inferred")]
    assert _live_recordings_playlists(conn) == [(recordings_playlist_id(), "opendj")]
    assert _live_members(conn) == [sid]


def test_second_recording_joins_the_same_playlist_in_add_order(writer: StateWriter, tmp_path: Path) -> None:
    """[if] a second recording is added [then] it joins the same Recordings playlist after the first."""
    first = add_recording_to_library(writer, _wav(tmp_path / "set-1.wav", 7), _fields("Set A"))
    second = add_recording_to_library(writer, _wav(tmp_path / "set-2.wav", 9), _fields("Set B"))
    assert first != second
    assert len(_live_recordings_playlists(writer.raw_conn)) == 1
    assert _live_members(writer.raw_conn) == [first, second]


def test_deleting_the_playlist_keeps_both_tracks(writer: StateWriter, tmp_path: Path) -> None:
    """[if] the Recordings playlist is deleted [then] both recording tracks are still live."""
    first = add_recording_to_library(writer, _wav(tmp_path / "set-1.wav", 7), _fields("Set A"))
    second = add_recording_to_library(writer, _wav(tmp_path / "set-2.wav", 9), _fields("Set B"))
    assert writer.delete_playlist(recordings_playlist_id())
    live = {row[0] for row in writer.raw_conn.execute("SELECT stable_id FROM tracks WHERE deleted_at IS NULL")}
    assert live == {first, second}


def test_same_recording_twice_is_one_member(writer: StateWriter, tmp_path: Path) -> None:
    """[if] the same WAV is added twice [then] the same id comes back and it is still one member."""
    wav = _wav(tmp_path / "set-1.wav", 7)
    first = add_recording_to_library(writer, wav, _fields("Set A"))
    again = add_recording_to_library(writer, wav, _fields("Set A"))
    assert again == first
    assert _live_members(writer.raw_conn) == [first]


def test_missing_wav_fails_fast(writer: StateWriter, tmp_path: Path) -> None:
    """[if] the WAV does not exist [then] FileNotFoundError, and nothing is written."""
    with pytest.raises(FileNotFoundError):
        add_recording_to_library(writer, tmp_path / "missing.wav", _fields("Set A"))
    assert _live_recordings_playlists(writer.raw_conn) == []
