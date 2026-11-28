"""Real filesystem and finalization coverage for session segment watermarks.

[if] sessions finalize repeatedly [then] eligible segments carry one mark, [else stop].
"""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

from apps.sets import record, watermark
from apps.sets.manifest import read_manifest
from apps.sets.segment_watermark import stamp_session_segments
from apps.sets.state import SetsState
from apps.sets.watermark_wav import read_wav_comment

pytestmark = pytest.mark.requirement("SET-01")

_SESSION_ID = "2026-11-21T21-00-00"
_STARTED_AT = "2026-11-21T21:00:00+00:00"


def _open_session(sets_root: Path, sets_state: SetsState) -> Path:
    sets_state.open_session(_SESSION_ID, capture_device="test-capture", started_at=_STARTED_AT)
    session_dir = sets_root / _SESSION_ID
    session_dir.mkdir()
    return session_dir


def _write_wav(path: Path) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(44_100)
        handle.writeframes(b"".join(struct.pack("<hh", i, -i) for i in range(441)))
    return path


def _data_chunk(path: Path) -> bytes:
    blob = path.read_bytes()
    offset = 12
    while offset < len(blob):
        chunk_id, size = struct.unpack_from("<4sI", blob, offset)
        if chunk_id == b"data":
            return blob[offset : offset + 8 + size]
        offset += 8 + size + (size & 1)
    raise AssertionError("WAV has no data chunk")


def _write_mp3(path: Path, frames: bytes = b"") -> bytes:
    # Synthesized metadata fixture, not playback or decoder evidence.
    payload = b"\xff\xfb\x90\x64" + b"\x00" * 200
    path.write_bytes((watermark.build_id3v24_tag(frames) if frames else b"") + payload)
    return payload


def test_finalize_stamps_two_wavs_before_manifest_sizes(sets_root: Path, sets_state: SetsState) -> None:
    session_dir = _open_session(sets_root, sets_state)
    paths = [_write_wav(session_dir / f"audio_{i:03}.wav") for i in range(2)]
    before = {path: _data_chunk(path) for path in paths}

    manifest = record.finalize(_SESSION_ID, sets_root=sets_root, state=sets_state)

    assert len(manifest.mp3_segments) == 2
    assert read_manifest(session_dir) == manifest
    for path in paths:
        assert read_wav_comment(path) == watermark.PRIVACY_NOTE_DEFAULT
        assert _data_chunk(path) == before[path]
    assert {seg.name: seg.size_bytes for seg in manifest.mp3_segments} == {
        path.name: path.stat().st_size for path in paths
    }


def test_finalize_twice_keeps_one_mp3_note_and_one_end_event(sets_root: Path, sets_state: SetsState) -> None:
    session_dir = _open_session(sets_root, sets_state)
    path = session_dir / "audio_000.mp3"
    unrelated_frame = watermark.build_comm_frame("existing comment", description="review")
    payload = _write_mp3(path, unrelated_frame)

    first_manifest = record.finalize(_SESSION_ID, sets_root=sets_root, state=sets_state)
    first_bytes = path.read_bytes()
    second_manifest = record.finalize(_SESSION_ID, sets_root=sets_root, state=sets_state)

    comments = watermark.read_comm_frames(path)
    assert [text for _, _, text in comments].count(watermark.PRIVACY_NOTE_DEFAULT) == 1
    assert ("eng", "review", "existing comment") in comments
    assert path.read_bytes() == first_bytes
    assert first_bytes.endswith(payload)
    assert first_manifest.event_count == second_manifest.event_count == 1
    assert read_manifest(session_dir) == second_manifest
    assert second_manifest.mp3_segments[0].size_bytes == len(first_bytes)


def test_finalize_empty_session_writes_manifest(sets_root: Path, sets_state: SetsState) -> None:
    session_dir = _open_session(sets_root, sets_state)

    manifest = record.finalize(_SESSION_ID, sets_root=sets_root, state=sets_state)

    assert manifest.mp3_segments == []
    assert read_manifest(session_dir) == manifest
    assert stamp_session_segments(session_dir) == []


def test_coordinator_returns_only_new_marks_in_filename_order(tmp_path: Path) -> None:
    wav = _write_wav(tmp_path / "audio_002.wav")
    mp3 = tmp_path / "audio_001.mp3"
    _write_mp3(mp3)
    marked = tmp_path / "audio_000.mp3"
    _write_mp3(
        marked,
        watermark.build_comm_frame(description="other", language="fra"),
    )
    marked_before = marked.read_bytes()

    assert stamp_session_segments(tmp_path) == [mp3, wav]
    first_bytes = {path: path.read_bytes() for path in (marked, mp3, wav)}
    assert stamp_session_segments(tmp_path) == []
    assert {path: path.read_bytes() for path in first_bytes} == first_bytes
    assert marked.read_bytes() == marked_before
    assert read_wav_comment(wav) == watermark.PRIVACY_NOTE_DEFAULT


def test_coordinator_ignores_other_names_formats_and_directories(tmp_path: Path) -> None:
    ignored = [tmp_path / name for name in ("audio_000.aac", "audio_000.flac", "other.mp3")]
    ignored.append(_write_wav(tmp_path / "other.wav"))
    nested = tmp_path / "nested"
    nested.mkdir()
    ignored.append(_write_wav(nested / "audio_000.wav"))
    (tmp_path / "audio_dir.wav").mkdir()
    (tmp_path / "audio_dir.mp3").mkdir()
    for path in ignored[:3]:
        path.write_bytes(b"untouched")
    before = {path: path.read_bytes() for path in ignored}

    assert stamp_session_segments(tmp_path) == []
    assert {path: path.read_bytes() for path in ignored} == before


def test_invalid_wav_fails_without_manifest_and_retry_finishes_remaining_segments(
    sets_root: Path, sets_state: SetsState
) -> None:
    session_dir = _open_session(sets_root, sets_state)
    mp3 = session_dir / "audio_000.mp3"
    _write_mp3(mp3)
    wav = session_dir / "audio_001.wav"
    wav.write_bytes(b"invalid WAV")

    with pytest.raises(ValueError, match="not a RIFF WAVE file"):
        record.finalize(_SESSION_ID, sets_root=sets_root, state=sets_state)

    assert not (session_dir / "manifest.json").exists()
    assert wav.read_bytes() == b"invalid WAV"
    stamped_mp3 = mp3.read_bytes()
    _write_wav(wav)
    manifest = record.finalize(_SESSION_ID, sets_root=sets_root, state=sets_state)
    assert read_wav_comment(wav) == watermark.PRIVACY_NOTE_DEFAULT
    assert mp3.read_bytes() == stamped_mp3
    assert read_manifest(session_dir) == manifest
    assert manifest.event_count == 1
