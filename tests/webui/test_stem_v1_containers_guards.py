"""Truncation, alignment, and real-bundle guard tests for v1 stem containers (#11012)."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from apps.stems.artifacts import (
    StemArtifactError,
    _find_mp3_sync,
    _flac_block_size_from_header,
    _id3v2_skip_size,
    _validate_mp3_xing_tail,
    load_stem_bundle,
    read_mp3_metadata,
)

from tests.webui.stem_v1_containers_test_support import (
    _bundle_with_aligned_mp3_tolerance,
    _bundle_with_chained_mp3_tolerance,
    _bundle_with_codec,
    _copy_real_flac_bundle,
    _copy_real_mp3_bundle,
    _encode_joint_stereo_mp3,
    _find_flac_final_frame_header_end,
    _first_mp3_channel_mode,
    _require_ffmpeg,
    _require_real_flac_bundle,
    _require_real_mp3_bundle,
    _write_sine_wav,
    _zero_mp3_tail_in_place,
)


def test_flac_blocksize_code_table_matches_spec() -> None:
    """[if] a FLAC frame header's blocksize code is 8-15 [then] the decoded block
    size follows the spec's uniform 256 << (code - 8) table for every code in that
    range [⛔️ if codes 12-15 fall back to a truncated 256 << (code - 12) base,
    which silently halves-or-worse the block size for the common 4096-sample
    libFLAC default (code 12) and every code above it]."""
    expected = {8: 256, 9: 512, 10: 1024, 11: 2048, 12: 4096, 13: 8192, 14: 16384, 15: 32768}
    for code, want in expected.items():
        result = _flac_block_size_from_header(code, b"", 0, min_blocksize=0, max_blocksize=0)
        assert result is not None
        block_size, offset = result
        assert block_size == want
        assert offset == 0


def test_chained_mp3_alignment_tolerance_raises(tmp_path: Path) -> None:
    """[if] four MP3 parts step down within tol of the previous part only [then] the bundle is rejected."""
    _bundle_with_chained_mp3_tolerance(tmp_path, "track-chained-mp3")
    with pytest.raises(StemArtifactError, match="frame_count"):
        load_stem_bundle("track-chained-mp3", stems_dir=tmp_path)


def test_fixed_reference_mp3_alignment_loads_with_min_frames(tmp_path: Path) -> None:
    """[if] every MP3 part stays within tol of the reference part [then] alignment uses the minimum frame_count."""
    bundle = _bundle_with_aligned_mp3_tolerance(tmp_path, "track-aligned-mp3")
    loaded = load_stem_bundle("track-aligned-mp3", stems_dir=tmp_path)
    counts = [read_mp3_metadata(bundle / f"{part}.mp3").frame_count for part in ("vocals", "drums", "bass", "other")]
    assert loaded.alignment.frame_count == min(counts)


def test_flac_truncated_after_final_frame_header_raises(tmp_path: Path) -> None:
    """[if] a FLAC part ends right after its final frame header [then] the bundle is rejected."""
    source = _require_real_flac_bundle() / "vocals.flac"
    corrupted = tmp_path / "vocals-trunc.flac"
    shutil.copy2(source, corrupted)
    header_end = _find_flac_final_frame_header_end(corrupted)
    corrupted.write_bytes(corrupted.read_bytes()[:header_end])
    _copy_real_flac_bundle(
        tmp_path,
        "track-flac-header-only",
        corrupt_vocals=corrupted,
    )
    with pytest.raises(StemArtifactError, match="vocals.flac"):
        load_stem_bundle("track-flac-header-only", stems_dir=tmp_path)


def test_zero_padded_real_mp3_tail_raises(tmp_path: Path) -> None:
    """[if] a real Xing MP3 keeps its length but zeroes its tail audio [then] the bundle is rejected."""
    bundle = _copy_real_mp3_bundle(tmp_path, "track-zero-tail")
    _zero_mp3_tail_in_place(bundle / "other.mp3")
    with pytest.raises(StemArtifactError, match="other.mp3"):
        load_stem_bundle("track-zero-tail", stems_dir=tmp_path)


def test_real_mp3_bundle_still_loads_after_xing_tail_check(tmp_path: Path) -> None:
    """[if] an unmodified real MP3 v1 bundle is loaded [then] it still validates after the tail check."""
    _copy_real_mp3_bundle(tmp_path, "track-real-mp3")
    bundle = load_stem_bundle("track-real-mp3", stems_dir=tmp_path)
    assert bundle.media_type == "audio/mpeg"
    assert bundle.alignment.frame_count > 0


def test_mp3_xing_tail_check_is_constant_cost(tmp_path: Path) -> None:
    """[if] the Xing tail check runs on a real MP3 part [then] it completes in under 20ms."""
    source = _require_real_mp3_bundle() / "other.mp3"
    part = tmp_path / "other.mp3"
    shutil.copy2(source, part)
    data = part.read_bytes()
    sync = _find_mp3_sync(data, _id3v2_skip_size(data))
    header = data[sync : sync + 4]
    version_id = (header[1] >> 3) & 0x03
    started = time.perf_counter()
    _validate_mp3_xing_tail(data, file_name=part.name, version_id=version_id)
    elapsed_ms = (time.perf_counter() - started) * 1000
    print(f"mp3 xing tail check elapsed_ms={elapsed_ms:.3f}")
    assert elapsed_ms < 20.0


pytestmark = pytest.mark.rb_parity
