"""RIFF INFO watermark on WAV set segments (SET-01 personal-review-only mark).

[if] a stamp changes the PCM bytes, grows on a second run, or rewrites a non-WAV [then] recorded sets lose the mark or the audio, [else stop].
"""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

from apps.sets.watermark import PRIVACY_NOTE_DEFAULT
from apps.sets.watermark_wav import read_wav_comment, stamp_wav

pytestmark = pytest.mark.requirement("SET-15896")


def _stereo_wav(path: Path, frames: int = 441) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(44_100)
        handle.writeframes(b"".join(struct.pack("<hh", i, -i) for i in range(frames)))
    return path


def _data_chunk(path: Path) -> bytes:
    blob = path.read_bytes()
    offset = 12
    while offset < len(blob):
        chunk_id, size = struct.unpack_from("<4sI", blob, offset)
        if chunk_id == b"data":
            return blob[offset : offset + 8 + size]
        offset += 8 + size + (size & 1)
    raise AssertionError("no data chunk")


def test_a_stamped_wav_carries_the_note_and_keeps_its_pcm(tmp_path: Path) -> None:
    """[if] stamp_wav runs on a 16-bit stereo WAV [then] the note reads back, wave opens it and the data chunk is byte-identical, [else stop]."""
    path = _stereo_wav(tmp_path / "segment.wav")
    before = _data_chunk(path)
    assert read_wav_comment(path) is None
    assert stamp_wav(path) == path
    assert read_wav_comment(path) == PRIVACY_NOTE_DEFAULT
    assert _data_chunk(path) == before
    with wave.open(str(path), "rb") as handle:
        assert (handle.getnchannels(), handle.getsampwidth(), handle.getnframes()) == (2, 2, 441)
    blob = path.read_bytes()
    assert struct.unpack_from("<I", blob, 4)[0] == len(blob) - 8


def test_stamping_twice_is_idempotent_with_one_icmt(tmp_path: Path) -> None:
    """[if] stamp_wav runs twice on one file [then] the size after the second equals the first and exactly one ICMT exists, [else stop]."""
    path = _stereo_wav(tmp_path / "segment.wav")
    stamp_wav(path)
    first = path.read_bytes()
    stamp_wav(path)
    assert path.read_bytes() == first
    assert first.count(b"ICMT") == 1


@pytest.mark.parametrize(
    "blob",
    [b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x64" + b"\x00" * 64, b"RIFF\x24\x00\x00\x00WAV"],
    ids=["mp3", "truncated-riff-header"],
)
def test_a_non_wav_is_refused_and_left_unchanged(tmp_path: Path, blob: bytes) -> None:
    """[if] stamp_wav gets an MP3 or a truncated RIFF header [then] it raises ValueError and the file is unchanged, [else stop]."""
    path = tmp_path / "not-a-segment.bin"
    path.write_bytes(blob)
    with pytest.raises(ValueError):
        stamp_wav(path)
    assert path.read_bytes() == blob
    assert sorted(p.name for p in tmp_path.iterdir()) == ["not-a-segment.bin"]
