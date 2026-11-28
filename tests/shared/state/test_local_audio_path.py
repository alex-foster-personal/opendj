"""Regression tests for ``apps.shared.state.locations.local_audio_path``.

[if] a track has a per-machine local audio path [then] local_audio_path resolves it for playback, [else stop].
[if] local_audio_path ignores foreign-machine rows [then] only this machine's paths resolve, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.shared.state import locations
from apps.shared.state.writer import StateWriter

pytestmark = pytest.mark.requirement("STATE-12")

SID = "e" * 40
FOREIGN_MACHINE = "f" * 32


def _init_track(conn, file_path: str | None = None) -> StateWriter:
    writer = StateWriter(conn, actor="unit-test")
    writer.upsert_track(
        stable_id=SID,
        stable_id_tier="inferred",
        title="Demo",
        artists=["X"],
        album=None,
        isrc=None,
        duration_ms=180_000,
        file_path=file_path,
    )
    return writer


def _mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3" + b"x" * 4096)
    return path


def test_prefers_materialised_location_over_foreign_track_path(
    state_conn,
    tmp_path: Path,
) -> None:
    local = _mp3(tmp_path / "local.mp3")
    writer = _init_track(state_conn, file_path=str(local))
    try:
        state_conn.execute(
            "UPDATE tracks SET file_path = ? WHERE stable_id = ?",
            ("/Users/dev/Music/ghost.mp3", SID),
        )
        state_conn.commit()
        resolved = locations.local_audio_path(state_conn, SID)
    finally:
        writer.close()
    assert resolved == local


def test_falls_back_to_materialised_track_path(state_conn, tmp_path: Path) -> None:
    track_path = _mp3(tmp_path / "track.mp3")
    writer = _init_track(state_conn, file_path=str(track_path))
    try:
        conn = state_conn
        conn.execute("DELETE FROM track_locations WHERE stable_id = ?", (SID,))
        conn.commit()
        resolved = locations.local_audio_path(state_conn, SID)
    finally:
        writer.close()
    assert resolved == track_path


def test_returns_none_when_neither_materialises(state_conn, tmp_path: Path) -> None:
    writer = _init_track(state_conn, file_path=str(tmp_path / "gone.mp3"))
    try:
        conn = state_conn
        conn.execute("DELETE FROM track_locations WHERE stable_id = ?", (SID,))
        conn.commit()
        assert locations.local_audio_path(state_conn, SID) is None
    finally:
        writer.close()


def test_ignores_another_machines_location_row(state_conn, tmp_path: Path) -> None:
    foreign = _mp3(tmp_path / "foreign.mp3")
    writer = _init_track(state_conn, file_path=str(tmp_path / "gone.mp3"))
    try:
        state_conn.execute(
            "INSERT INTO machines(machine_id, name, platform, is_hub, "
            "first_seen, last_seen) VALUES (?, 'remote', 'linux', 0, ?, ?)",
            (FOREIGN_MACHINE, "2026-09-15T00:00:00+00:00", "2026-09-15T00:00:00+00:00"),
        )
        state_conn.execute(
            "UPDATE track_locations SET machine_id = ? WHERE stable_id = ?",
            (FOREIGN_MACHINE, SID),
        )
        state_conn.execute(
            "UPDATE track_locations SET file_path = ? WHERE stable_id = ?",
            (str(foreign), SID),
        )
        state_conn.commit()
        assert locations.local_audio_path(state_conn, SID) is None
    finally:
        writer.close()


def test_skips_streaming_track_path(state_conn) -> None:
    writer = _init_track(state_conn, file_path="tidal:abc123")
    try:
        assert locations.local_audio_path(state_conn, SID) is None
    finally:
        writer.close()


def _add_alternate(conn, file_path: str, *, available: int) -> None:
    """Copy this machine's primary row as an alternate pointing at ``file_path``."""
    conn.execute(
        "INSERT INTO track_locations(stable_id, machine_id, kind, role, file_path, "
        "available, created_at, updated_at) SELECT stable_id, machine_id, kind, "
        "'alternate', ?, ?, created_at, updated_at FROM track_locations "
        "WHERE stable_id = ? AND role = 'primary'",
        (file_path, available, SID),
    )
    conn.commit()


def test_dead_primary_falls_through_to_materialised_alternate(
    state_conn,
    tmp_path: Path,
) -> None:
    """[if] the primary location is another Mac's path and a relinked alternate is on disk [then] playback resolves the alternate, [else stop]."""
    dead = "/Users/dev/Music/Recovered/17 Church Of Nonsense.mp3"
    alternate = _mp3(tmp_path / "air-library" / "17 Church Of Nonsense.mp3")
    writer = _init_track(state_conn, file_path=dead)
    try:
        _add_alternate(state_conn, str(alternate), available=1)
        assert locations.local_audio_path(state_conn, SID) == alternate
        assert locations.bulk_local_audio_paths(state_conn, [SID]) == {SID: alternate}
    finally:
        writer.close()


def test_materialised_primary_still_wins_over_alternate(
    state_conn,
    tmp_path: Path,
) -> None:
    """[if] both the primary and an alternate are on disk and equally available [then] the primary plays, [else stop]."""
    primary = _mp3(tmp_path / "primary.mp3")
    alternate = _mp3(tmp_path / "alternate.mp3")
    writer = _init_track(state_conn, file_path=str(primary))
    try:
        state_conn.execute("UPDATE track_locations SET available = 1 WHERE stable_id = ?", (SID,))
        _add_alternate(state_conn, str(alternate), available=1)
        assert locations.local_audio_path(state_conn, SID) == primary
        assert locations.bulk_local_audio_paths(state_conn, [SID]) == {SID: primary}
    finally:
        writer.close()
