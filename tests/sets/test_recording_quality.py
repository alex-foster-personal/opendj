"""Set recording quality and running size (SETREC, setrec-quality-and-size).

Regression lines:
  - if bytes_per_hour is not worked out from the format then broken
  - if the default quality is not compressed then broken
  - if the bundled ffmpeg cannot write a decodable FLAC master-mix segment then broken
  - if a stored quality change rewrites an existing WAV recording then broken
"""

from __future__ import annotations

import hashlib
import math
import struct
import subprocess
import wave
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.sets import recording_quality as rq
from apps.sets.join_recording import ensure_joined_recording
from apps.sets.master_mix import MasterMixWriter
from apps.sets.paths import segment_files

REQ = "SETREC-15801b"
BUNDLED_FFMPEG = Path("/Applications/Open DJ.app/Contents/Resources/payload/bin/ffmpeg")
RATE = 48_000


def _tone_pcm(seconds: float, rate: int = RATE) -> bytes:
    frames = int(seconds * rate)
    out = bytearray()
    for i in range(frames):
        v = int(12_000 * math.sin(2 * math.pi * 440 * i / rate))
        out += struct.pack("<hh", v, v)
    return bytes(out)


def _fixed_clock() -> datetime:
    return datetime(2026, 11, 16, 23, 0, 0, tzinfo=UTC)


@pytest.mark.requirement(REQ)
def test_bytes_per_hour_is_worked_out_from_the_format() -> None:
    """[if] a quality is described [then] its bytes per hour come from rate x channels x depth x 3600, [else stop]."""
    pcm = 48_000 * 2 * 2 * 3600
    assert rq.pcm_bytes_per_hour() == pcm
    assert rq.bytes_per_hour(rq.QUALITIES["wav"]) == pcm
    assert rq.bytes_per_hour(rq.QUALITIES["flac"]) == round(pcm * rq.FLAC_TYPICAL_RATIO)
    by_id = {c["id"]: c for c in rq.describe_qualities()}
    assert by_id["flac"]["size_is_estimate"] is True and by_id["wav"]["size_is_estimate"] is False
    assert "estimate" in str(by_id["flac"]["size_basis"])


@pytest.mark.requirement(REQ)
def test_default_is_compressed_and_choice_round_trips(tmp_path: Path) -> None:
    """[if] no quality was stored [then] a compressed default is used, a stored choice reads back and an unknown one is refused, [else stop]."""
    assert rq.read_quality(tmp_path).id == rq.DEFAULT_QUALITY
    assert rq.QUALITIES[rq.DEFAULT_QUALITY].compressed
    rq.write_quality(tmp_path, "wav")
    assert rq.read_quality(tmp_path).id == "wav"
    with pytest.raises(rq.RecordingQualityInvalid):
        rq.write_quality(tmp_path, "mp3")
    assert rq.read_quality(tmp_path).id == "wav"


@pytest.mark.requirement(REQ)
@pytest.mark.skipif(
    not BUNDLED_FFMPEG.is_file(), reason=f"the installed app's bundled ffmpeg is absent: {BUNDLED_FFMPEG}"
)
def test_bundled_ffmpeg_writes_decodable_flac_segment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the master mix records FLAC with the bundled ffmpeg [then] the FLAC decodes to every frame, [else stop]."""
    monkeypatch.delenv("MDT_FFMPEG", raising=False)
    monkeypatch.setenv("ODJ_FFMPEG_BIN", str(BUNDLED_FFMPEG))
    pcm = _tone_pcm(3.0)
    writer = MasterMixWriter(tmp_path, segment_format="flac", utc_now=_fixed_clock)
    chunk = RATE // 2 * 4
    for seq, start in enumerate(range(0, len(pcm), chunk)):
        writer.append(stream="s", seq=seq, sample_rate=RATE, pcm=pcm[start : start + chunk])
    writer.close()
    (segment,) = segment_files(tmp_path)
    assert segment.suffix == ".flac"
    assert 0 < writer.recorded_bytes() == segment.stat().st_size < len(pcm)
    decoded = subprocess.run(
        [str(BUNDLED_FFMPEG), "-hide_banner", "-loglevel", "error", "-i", str(segment), "-f", "s16le", "-"],
        capture_output=True,
        check=True,
    )
    assert decoded.stdout == pcm
    joined = ensure_joined_recording(tmp_path, "sess", _fixed_clock())
    with wave.open(str(joined), "rb") as wf:
        assert wf.getnframes() == len(pcm) // 4


@pytest.mark.requirement(REQ)
def test_existing_wav_recording_is_read_and_left_untouched(tmp_path: Path) -> None:
    """[if] a WAV recording exists and the quality changes to FLAC [then] it is still listed, joined and byte-identical, [else stop]."""
    session = tmp_path / "2026-11-16T22-40-09"
    session.mkdir()
    old = session / "audio_2026-11-16T22-40-09.wav"
    with wave.open(str(old), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(_tone_pcm(0.5))
    before = hashlib.sha256(old.read_bytes()).hexdigest()
    rq.write_quality(tmp_path, "flac")
    assert segment_files(session) == [old]
    joined = ensure_joined_recording(session, "2026-11-16T22-40-09", datetime(2026, 11, 16, 22, 40, 9, tzinfo=UTC))
    with wave.open(str(joined), "rb") as wf:
        assert wf.getnframes() == RATE // 2
    assert hashlib.sha256(old.read_bytes()).hexdigest() == before
