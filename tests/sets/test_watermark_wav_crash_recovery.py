"""Stamping a crashed recording's last WAV keeps the PCM past its stale sizes (issue #16747).

odj-audio's `SegmentWriter::push` (apps/audio-engine/src/record.rs) patches the RIFF and data
sizes once per second while its buffer can flush between patches, so a killed recording's last
segment can hold PCM past both declared sizes. Finalization stamps it with `stamp_wav`.

[if] a crashed segment holds PCM past its declared sizes [then] the stamp keeps every whole frame of it, [else stop].

- if the stamp drops PCM past the declared sizes then broken
- if a partial last sample frame is kept as data then broken
- if bytes past the declared extent after a non-data last chunk are rewritten then broken
"""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

from apps.sets.segment_watermark import stamp_session_segments
from apps.sets.watermark import PRIVACY_NOTE_DEFAULT
from apps.sets.watermark_wav import read_wav_comment, stamp_wav

pytestmark = pytest.mark.requirement("SET-17052")

_RATE = 8_000
_FRAME = struct.Struct("<hh")


def _pcm(start: int, frames: int) -> bytes:
    return b"".join(_FRAME.pack(i % 30_000, -(i % 30_000)) for i in range(start, start + frames))


def _crashed_wav(path: Path, declared: int, appended: int, extra: bytes = b"") -> bytes:
    """A WAV whose header covers `declared` frames, followed by `appended` more frames of PCM."""
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(_RATE)
        handle.writeframes(_pcm(0, declared))
    tail = _pcm(declared, appended) + extra
    with path.open("ab") as handle:
        handle.write(tail)
    return _pcm(0, declared + appended)


def _data(path: Path) -> bytes:
    blob = path.read_bytes()
    offset = 12
    while offset + 8 <= len(blob):
        chunk_id, size = struct.unpack_from("<4sI", blob, offset)
        if chunk_id == b"data":
            return blob[offset + 8 : offset + 8 + size]
        offset += 8 + size + (size & 1)
    raise AssertionError("no data chunk")


def test_stamp_keeps_half_a_second_appended_past_a_one_second_header(tmp_path: Path) -> None:
    path = tmp_path / "audio_0003.wav"
    pcm = _crashed_wav(path, declared=_RATE, appended=_RATE // 2)
    stamp_wav(path)
    assert read_wav_comment(path) == PRIVACY_NOTE_DEFAULT
    assert _data(path) == pcm
    with wave.open(str(path), "rb") as handle:
        assert handle.getnframes() == _RATE + _RATE // 2
    (riff_size,) = struct.unpack_from("<I", path.read_bytes(), 4)
    assert 8 + riff_size == path.stat().st_size, "the rewritten header covers the whole file"


def test_finalization_stamp_keeps_the_trailing_pcm(tmp_path: Path) -> None:
    pcm = _crashed_wav(tmp_path / "audio_0001.wav", declared=_RATE, appended=_RATE // 2)
    assert stamp_session_segments(tmp_path) == [tmp_path / "audio_0001.wav"]
    assert _data(tmp_path / "audio_0001.wav") == pcm
    assert stamp_session_segments(tmp_path) == [], "the second pass sees the mark and skips"


def test_a_partial_last_frame_is_not_kept_as_data(tmp_path: Path) -> None:
    path = tmp_path / "audio_0002.wav"
    pcm = _crashed_wav(path, declared=_RATE, appended=10, extra=b"\x01\x02\x03")
    stamp_wav(path)
    assert _data(path) == pcm


def test_bytes_past_a_non_data_last_chunk_are_refused_and_the_file_is_untouched(tmp_path: Path) -> None:
    path = tmp_path / "audio_0004.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(_RATE)
        handle.writeframes(_pcm(0, 100))
    stamp_wav(path)
    path.write_bytes(path.read_bytes() + _pcm(100, 50))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="past the declared RIFF size"):
        stamp_wav(path, privacy_note="another note")
    assert path.read_bytes() == before
