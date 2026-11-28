"""LIBM-128: continuous re-scan reconciliation over real files and a real DB.

Contract: ``apps/shared/state/ingest/folder_rescan.py``. No mocks: every test
writes real audio bytes to a real ``tmp_path`` folder and reconciles against
a real migrated ``state.db`` connection.

  - [if] a new file appears under a configured root [then] it is a live
    track after one reconcile, [else stop].
  - [if] a file disappears from a configured root [then] its track is
    tombstoned after one reconcile, [else stop].
  - [if] nothing on disk changed since the last cycle [then] the cycle
    writes to no table, [else stop].
  - [if] a root becomes fully denied [then] every cycle warns and none
    silently tombstones it, [else stop].
  - [if] two path spellings of one unchanged file normalize to the same
    key [then] neither is flagged added or removed, [else stop].
"""
from __future__ import annotations

import struct
import wave
from pathlib import Path
from unittest import mock

import pytest

from apps.shared.state.events import FakeEventBus
from apps.shared.state.ingest import folder, folder_rescan
from apps.shared.state.writer import StateWriter


def _write_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(struct.pack("<h", 0))

def _live_tracks(state_conn) -> list[tuple[str, str]]:
    rows = state_conn.execute(
        "SELECT stable_id, file_path FROM tracks WHERE deleted_at IS NULL ORDER BY file_path"
    ).fetchall()
    return [(row[0], row[1]) for row in rows]


def _writer(state_conn) -> StateWriter:
    return StateWriter(state_conn, bus=FakeEventBus(), actor="folder-rescan-test")


def _write_wav_sample(path: Path, sample: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(struct.pack("<h", sample))


# ----- additions and cheap-skip -------------------------------------------

def test_new_file_becomes_a_live_track_after_one_cycle(state_conn, tmp_path: Path) -> None:
    root = tmp_path / "music"
    _write_wav(root / "a.wav")
    writer = _writer(state_conn)

    report = folder_rescan.reconcile_folders(writer, [root], previous_signature="")

    assert report.skipped_no_changes is False
    assert report.tracks_added == 1
    assert report.warning is None
    assert len(_live_tracks(state_conn)) == 1

def test_second_cycle_with_no_disk_change_writes_nothing(state_conn, tmp_path: Path) -> None:
    """[if] a scan cycle finds zero changes [then] it touches no table."""
    root = tmp_path / "music"
    _write_wav(root / "a.wav")
    writer = _writer(state_conn)
    first = folder_rescan.reconcile_folders(writer, [root], previous_signature="")

    with (
        mock.patch.object(StateWriter, "upsert_track", side_effect=AssertionError("wrote")),
        mock.patch.object(
            StateWriter, "remove_from_library", side_effect=AssertionError("tombstoned")
        ),
    ):
        second = folder_rescan.reconcile_folders(
            writer, [root], previous_signature=first.signature
        )

    assert second.skipped_no_changes is True
    assert second.signature == first.signature

def test_cheap_skip_survives_a_genuinely_empty_folder() -> None:
    """An empty-but-valid baseline must compare equal by value, never by truthiness."""
    empty_signature = folder_rescan.compute_signature([], [])
    assert empty_signature != ""
    assert bool(empty_signature) is True  # a falsy empty-signature bug would break this

# ----- path removal, guards, normalization, LIBM-140 -----------------------
#
# Moved to test_folder_rescan_paths.py (issue #13131 library-hygiene split).
# It imports _write_wav, _write_wav_sample, _live_tracks, and _writer from
# this module.

# ----- overlap with another source (FWATCH-02) ----------------------------
#
# Moved to test_folder_rescan_other_source.py (issue #2540 quality-gate
# file_size ratchet: this file crossed 1500 lines). It imports
# _write_wav, _live_tracks, _write_wav_sample, and _writer back from this module.


def _write_decodable_wav(path: Path) -> None:
    """~0.5 s non-silent tone so the playable probe accepts the file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = 22_050
    tone = [int(10_000 * ((i % 100) / 50.0 - 1.0)) for i in range(frames)]
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(struct.pack(f"<{frames}h", *tone))


def _path_to_stable_id(state_conn, walk_paths: list[str]) -> list[str]:
    rows = {
        row[1]: row[0]
        for row in state_conn.execute(
            "SELECT stable_id, file_path FROM tracks WHERE deleted_at IS NULL"
        )
    }
    return [rows[path] for path in walk_paths if path in rows]


@pytest.mark.requirement("LIBM-9689")
def test_ingest_hands_new_tracks_to_the_strip_queue_in_walk_order(
    state_conn, tmp_path: Path
) -> None:
    """[if] five new wavs ingest [then] on_new_tracks gets them in walk order, [else stop]."""
    crate = tmp_path / "crate"
    for name in ("01.wav", "02.wav", "03.wav", "04.wav", "05.wav"):
        _write_decodable_wav(crate / name)
    seen: list[list[str]] = []
    writer = _writer(state_conn)
    report = folder.ingest_folder(
        writer, [crate], dry_run=False, on_new_tracks=seen.append
    )
    assert report.files_rejected_unplayable == 0
    assert len(seen) == 1
    assert len(seen[0]) == 5
    walk_paths = [str(entry.path) for entry in folder.collect_audio([crate])[0]]
    expected = _path_to_stable_id(state_conn, walk_paths)
    assert seen[0] == expected


@pytest.mark.requirement("LIBM-9689")
def test_reingesting_the_same_folder_hands_over_nothing(state_conn, tmp_path: Path) -> None:
    """[if] the same folder ingests again [then] on_new_tracks is not called, [else stop]."""
    crate = tmp_path / "crate"
    _write_decodable_wav(crate / "01.wav")
    writer = _writer(state_conn)
    folder.ingest_folder(writer, [crate], dry_run=False, on_new_tracks=lambda _: None)
    calls: list[list[str]] = []
    folder.ingest_folder(writer, [crate], dry_run=False, on_new_tracks=calls.append)
    assert calls == []


@pytest.mark.requirement("LIBM-9689")
def test_a_dry_run_hands_over_nothing(state_conn, tmp_path: Path) -> None:
    """[if] ingest is dry_run [then] on_new_tracks is not called, [else stop]."""
    crate = tmp_path / "crate"
    _write_decodable_wav(crate / "01.wav")
    calls: list[list[str]] = []
    folder.ingest_folder(_writer(state_conn), [crate], dry_run=True, on_new_tracks=calls.append)
    assert calls == []
