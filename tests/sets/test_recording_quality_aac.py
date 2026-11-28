"""AAC set recording qualities, AAC 192 the default (SETREC, setrec-aac-default).

Regression lines:
  - if an AAC choice's bytes per hour is not bitrate x 3600 / 8 then broken
  - if the default quality is not AAC 192 kbps then broken
  - if an audio_<iso>.aac segment is not a segment name then broken
  - if the bundled ffmpeg lacks the aac encoder or adts muxer and the test still passes then broken
    (the sampler shipped broken the same way: the installed app's ffmpeg lacked flac)
"""

from __future__ import annotations

import math
import os
import struct
import subprocess
import wave
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.sets import recording_quality as rq
from apps.sets.join_recording import ensure_joined_recording
from apps.sets.master_mix import MasterMixWriter
from apps.sets.paths import SEGMENT_MEDIA_TYPES, is_segment_name, segment_files
from scripts.build_ffmpeg_lgpl import TEST_FFMPEG_ENV

REQ = "SETREC-15801"
INSTALLED_FFMPEG = Path("/Applications/Open DJ.app/Contents/Resources/payload/bin/ffmpeg")
#: A fresh build from scripts/build_ffmpeg_lgpl.py (it prints this export), else the installed app's copy.
BUNDLED_FFMPEG = Path(os.environ.get(TEST_FFMPEG_ENV) or INSTALLED_FFMPEG)
RATE = 48_000
#: AAC frames are 1024 samples; the encoder adds priming and pads the last frame.
AAC_FRAME = 1024


def _tone_pcm(seconds: float) -> bytes:
    out = bytearray()
    for i in range(int(seconds * RATE)):
        v = int(12_000 * math.sin(2 * math.pi * 440 * i / RATE))
        out += struct.pack("<hh", v, v)
    return bytes(out)


def _fixed_clock() -> datetime:
    return datetime(2026, 11, 17, 0, 0, 0, tzinfo=UTC)


def _ffmpeg_lists(binary: Path, flag: str) -> set[str]:
    listing = subprocess.run([str(binary), "-hide_banner", flag], capture_output=True, text=True, check=True).stdout
    return {parts[1] for line in listing.splitlines() if len(parts := line.split()) > 1}


@pytest.mark.requirement(REQ)
def test_aac_bytes_per_hour_is_bitrate_times_an_hour() -> None:
    """[if] an AAC quality is described [then] its bytes per hour are kbps x 1000 x 3600 / 8 marked as an estimate, [else stop]."""
    assert rq.bytes_per_hour(rq.QUALITIES["aac192"]) == 86_400_000
    assert rq.bytes_per_hour(rq.QUALITIES["aac320"]) == 144_000_000
    by_id = {c["id"]: c for c in rq.describe_qualities()}
    assert list(by_id) == ["aac192", "aac320", "flac", "wav"]
    assert by_id["aac192"]["label"] == "Compressed (AAC 192 kbps)"
    assert by_id["aac320"]["label"] == "Compressed high (AAC 320 kbps)"
    assert by_id["aac192"]["size_is_estimate"] is True and "nominal" in str(by_id["aac192"]["size_basis"])
    assert by_id["aac192"]["lossless"] is False and by_id["aac192"]["bitrate_kbps"] == 192


@pytest.mark.requirement(REQ)
def test_default_is_aac_192_and_lossless_choices_stay(tmp_path: Path) -> None:
    """[if] no quality was stored [then] the next recording is AAC 192 kbps and FLAC and WAV can still be chosen, [else stop]."""
    assert rq.DEFAULT_QUALITY == "aac192"
    assert rq.read_quality(tmp_path).segment_format == "aac"
    for kept in ("flac", "wav"):
        assert rq.write_quality(tmp_path, kept).id == kept


@pytest.mark.requirement(REQ)
def test_aac_segment_name_is_in_the_grammar() -> None:
    """[if] the master mix writes audio_<iso>.aac [then] it is a segment name served as audio/aac, [else stop]."""
    assert is_segment_name("audio_2026-11-17T00-00-00.aac")
    assert SEGMENT_MEDIA_TYPES[".aac"] == "audio/aac"
    assert not is_segment_name("audio_2026-11-17T00-00-00.m4a")


@pytest.mark.requirement(REQ)
def test_aac_writer_refuses_a_missing_bitrate(tmp_path: Path) -> None:
    """[if] an AAC master mix is opened with no bitrate [then] it is refused at the start, [else stop]."""
    with pytest.raises(ValueError, match="bitrate_kbps"):
        MasterMixWriter(tmp_path, segment_format="aac")


@pytest.mark.requirement(REQ)
@pytest.mark.skipif(
    not BUNDLED_FFMPEG.is_file(),
    reason=f"no bundled ffmpeg at {BUNDLED_FFMPEG}; set {TEST_FFMPEG_ENV} to a fresh build",
)
def test_bundled_ffmpeg_records_and_joins_the_default_aac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the master mix records the default AAC with the bundled ffmpeg [then] the segment decodes and joins to the tone's length, [else stop]."""
    needed = {"aac encoder": ("aac", "-encoders"), "adts muxer": ("adts", "-muxers")}
    missing = [name for name, (item, flag) in needed.items() if item not in _ffmpeg_lists(BUNDLED_FFMPEG, flag)]
    assert not missing, (
        f"the bundled ffmpeg {BUNDLED_FFMPEG} lacks the {' and '.join(missing)}: the default recording quality "
        f"cannot be written; rebuild the app, or point {TEST_FFMPEG_ENV} at a fresh scripts/build_ffmpeg_lgpl.py build"
    )
    monkeypatch.delenv("MDT_FFMPEG", raising=False)
    monkeypatch.setenv("ODJ_FFMPEG_BIN", str(BUNDLED_FFMPEG))
    default = rq.QUALITIES[rq.DEFAULT_QUALITY]
    pcm = _tone_pcm(3.0)
    writer = MasterMixWriter(
        tmp_path, segment_format=default.segment_format, bitrate_kbps=default.bitrate_kbps, utc_now=_fixed_clock
    )
    chunk = RATE // 2 * 4
    for seq, start in enumerate(range(0, len(pcm), chunk)):
        writer.append(stream="s", seq=seq, sample_rate=RATE, pcm=pcm[start : start + chunk])
    writer.close()
    (segment,) = segment_files(tmp_path)
    assert segment.suffix == ".aac"
    assert 0 < writer.recorded_bytes() == segment.stat().st_size < len(pcm) // 4
    joined = ensure_joined_recording(tmp_path, "sess", _fixed_clock())
    with wave.open(str(joined), "rb") as wf:
        assert wf.getframerate() == RATE and wf.getnchannels() == 2
        assert len(pcm) // 4 <= wf.getnframes() <= len(pcm) // 4 + 3 * AAC_FRAME
