"""Bundle load and HTTP stream tests for v1 stem containers (#11012)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from apps.stems.artifacts import (
    FRAME_MISMATCH_TOL_S,
    StemArtifactError,
    WavMetadata,
    load_stem_bundle,
    read_mp3_metadata,
)

from tests.webui.stem_v1_containers_test_support import (
    _bundle_with_codec,
    _bundle_with_silence_flac,
    _client,
    _encode_joint_stereo_mp3,
    _ffprobe_sample_count,
    _first_mp3_channel_mode,
    _manifest,
    _require_ffmpeg,
    _transcode_part,
    _transcode_vbr_mp3_no_xing,
    _truncate_flac_after_metadata,
    _wav_bundle,
    _write_sine_wav,
    _write_wav,
)


def test_mp3_v1_bundle_loads_with_audio_mpeg(tmp_path: Path) -> None:
    _bundle_with_codec(tmp_path, "track-mp3", "mp3")
    bundle = load_stem_bundle("track-mp3", stems_dir=tmp_path)
    assert bundle.media_type == "audio/mpeg"
    assert bundle.alignment.sample_rate > 0
    assert bundle.alignment.frame_count > 0
    assert bundle.alignment.channels == 2


def test_flac_v1_bundle_loads(tmp_path: Path) -> None:
    _bundle_with_codec(tmp_path, "track-flac", "flac")
    bundle = load_stem_bundle("track-flac", stems_dir=tmp_path)
    assert bundle.media_type == "audio/flac"
    assert bundle.alignment.sample_rate == 44_100
    assert bundle.alignment.frame_count > 0


@pytest.mark.requirement("QUALITY-12057")
def test_flac_part_metadata_via_artifacts_flac_seam(tmp_path: Path) -> None:
    """[if] a FLAC v1 bundle part exists [then] container metadata matches read_flac_metadata, [else stop]."""
    bundle = _bundle_with_codec(tmp_path, "track-flac-seam", "flac")
    from apps.stems.artifacts import read_flac_metadata, read_stem_container_metadata

    vocals = bundle / "vocals.flac"
    direct = read_flac_metadata(vocals)
    dispatched, suffix = read_stem_container_metadata(vocals)
    assert suffix == ".flac"
    assert dispatched == direct


def test_wav_v1_bundle_still_loads_exactly(tmp_path: Path) -> None:
    _wav_bundle(tmp_path)
    bundle = load_stem_bundle("track-wav", stems_dir=tmp_path)
    assert bundle.media_type == "audio/wav"
    assert bundle.alignment == WavMetadata(
        sample_rate=44_100,
        frame_count=12,
        channels=2,
    )


def test_mixed_containers_raise(tmp_path: Path) -> None:
    bundle = _bundle_with_codec(tmp_path, "track-mixed", "mp3")
    _write_wav(bundle / "other.wav")
    manifest = _manifest("track-mixed", ext="mp3")
    manifest["files"]["other"] = "other.wav"
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(StemArtifactError, match="mixes containers"):
        load_stem_bundle("track-mixed", stems_dir=tmp_path)


def test_mismatched_sample_rate_raises(tmp_path: Path) -> None:
    bundle = _bundle_with_codec(tmp_path, "track-rate", "mp3")
    bad = bundle / "other-bad.wav"
    _write_wav(bad, sample_rate=22_050)
    _transcode_part(bad, bundle / "other.mp3", "mp3")
    with pytest.raises(StemArtifactError, match="sample_rate"):
        load_stem_bundle("track-rate", stems_dir=tmp_path)


def test_mp3_suffix_with_wav_bytes_raises(tmp_path: Path) -> None:
    bundle = _bundle_with_codec(tmp_path, "track-garbage", "mp3")
    _write_wav(bundle / "vocals.mp3")
    with pytest.raises(StemArtifactError, match="not MPEG"):
        load_stem_bundle("track-garbage", stems_dir=tmp_path)


def test_truncated_mp3_raises(tmp_path: Path) -> None:
    """[if] an MP3 part is truncated to 32 bytes [then] the bundle is rejected."""
    bundle = _bundle_with_codec(tmp_path, "track-trunc", "mp3")
    vocals = bundle / "vocals.mp3"
    vocals.write_bytes(vocals.read_bytes()[:32])
    with pytest.raises(StemArtifactError):
        load_stem_bundle("track-trunc", stems_dir=tmp_path)


def test_truncated_mp3_at_1000_bytes_raises(tmp_path: Path) -> None:
    """[if] an MP3 part is truncated to 1000 bytes [then] the bundle is rejected."""
    bundle = _bundle_with_codec(tmp_path, "track-trunc-1k", "mp3")
    vocals = bundle / "vocals.mp3"
    vocals.write_bytes(vocals.read_bytes()[:1000])
    with pytest.raises(StemArtifactError):
        load_stem_bundle("track-trunc-1k", stems_dir=tmp_path)


def test_truncated_mp3_at_ninety_percent_raises(tmp_path: Path) -> None:
    """[if] an MP3 part is truncated to 90% of its size [then] the bundle is rejected."""
    bundle = _bundle_with_codec(tmp_path, "track-trunc-90", "mp3")
    vocals = bundle / "vocals.mp3"
    original = vocals.read_bytes()
    vocals.write_bytes(original[: int(len(original) * 0.9)])
    with pytest.raises(StemArtifactError):
        load_stem_bundle("track-trunc-90", stems_dir=tmp_path)


def test_mp3_with_trailing_id3v1_tag_loads(tmp_path: Path) -> None:
    """[if] an MP3 part grows by a trailing ID3v1 tag [then] the bundle still loads."""
    bundle = _bundle_with_codec(tmp_path, "track-id3v1", "mp3")
    vocals = bundle / "vocals.mp3"
    vocals.write_bytes(vocals.read_bytes() + (b"TAG" + b"\x00" * 125))
    bundle = load_stem_bundle("track-id3v1", stems_dir=tmp_path)
    assert bundle.media_type == "audio/mpeg"


def test_truncated_flac_one_third_raises(tmp_path: Path) -> None:
    """[if] a FLAC part is truncated to one third of its size [then] the bundle is rejected."""
    bundle = _bundle_with_codec(tmp_path, "track-flac-trunc", "flac")
    vocals = bundle / "vocals.flac"
    _truncate_flac_after_metadata(vocals, keep_fraction=1 / 3)
    with pytest.raises(StemArtifactError):
        load_stem_bundle("track-flac-trunc", stems_dir=tmp_path)


def test_silence_flac_bundle_loads(tmp_path: Path) -> None:
    """[if] a FLAC bundle is generated from silence [then] the tiny bundle still loads."""
    _bundle_with_silence_flac(tmp_path, "track-silence-flac")
    bundle = load_stem_bundle("track-silence-flac", stems_dir=tmp_path)
    assert bundle.media_type == "audio/flac"
    assert bundle.alignment.frame_count > 0


def test_intact_mp3_bundle_still_loads(tmp_path: Path) -> None:
    """[if] an untouched MP3 v1 bundle is loaded [then] geometry validates and loads."""
    _bundle_with_codec(tmp_path, "track-intact-mp3", "mp3")
    bundle = load_stem_bundle("track-intact-mp3", stems_dir=tmp_path)
    assert bundle.media_type == "audio/mpeg"
    assert bundle.alignment.frame_count > 0


def test_intact_flac_bundle_still_loads(tmp_path: Path) -> None:
    """[if] an untouched FLAC v1 bundle is loaded [then] geometry validates and loads."""
    _bundle_with_codec(tmp_path, "track-intact-flac", "flac")
    bundle = load_stem_bundle("track-intact-flac", stems_dir=tmp_path)
    assert bundle.media_type == "audio/flac"
    assert bundle.alignment.frame_count > 0


def test_vbr_mp3_without_xing_matches_ffprobe(tmp_path: Path) -> None:
    """[if] a VBR MP3 is encoded without a Xing tag [then] scanned frame_count matches ffprobe."""
    source = tmp_path / "source.wav"
    _write_sine_wav(source)
    mp3 = tmp_path / "vbr-no-xing.mp3"
    _transcode_vbr_mp3_no_xing(source, mp3)
    metadata = read_mp3_metadata(mp3)
    expected = _ffprobe_sample_count(mp3)
    tolerance = int(FRAME_MISMATCH_TOL_S * metadata.sample_rate)
    assert abs(metadata.frame_count - expected) <= tolerance


def test_joint_stereo_mp3_reports_two_channels(tmp_path: Path) -> None:
    """[if] an MP3 part is joint stereo [then] read_mp3_metadata reports 2 channels."""
    source = tmp_path / "source.wav"
    _write_sine_wav(source)
    mp3 = tmp_path / "joint-stereo.mp3"
    _encode_joint_stereo_mp3(source, mp3)
    assert _first_mp3_channel_mode(mp3) == 1
    metadata = read_mp3_metadata(mp3)
    assert metadata.channels == 2


def test_mono_mp3_reports_one_channel(tmp_path: Path) -> None:
    """[if] an MP3 part is mono [then] read_mp3_metadata reports 1 channel."""
    ffmpeg = _require_ffmpeg()
    source = tmp_path / "source.wav"
    _write_sine_wav(source, duration_s=0.1)
    mp3 = tmp_path / "mono.mp3"
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-ac",
            "1",
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(mp3),
        ],
        check=True,
    )
    assert _first_mp3_channel_mode(mp3) == 3
    metadata = read_mp3_metadata(mp3)
    assert metadata.channels == 1


def test_http_manifest_and_part_stream_for_mp3_bundle(tmp_path: Path) -> None:
    _bundle_with_codec(tmp_path, "track-http", "mp3")
    with _client(tmp_path) as client:
        manifest = client.get("/api/v1/tracks/track-http/stems")
        stem = client.get("/api/v1/tracks/track-http/stems/vocals")
    assert manifest.status_code == 200
    body = manifest.json()
    assert body["schema"] == 1
    assert body["parts"]["vocals"]["media_type"] == "audio/mpeg"
    assert stem.status_code == 200
    assert stem.headers["content-type"].startswith("audio/mpeg")
    assert stem.content[:3] != b"RIFF"


pytestmark = pytest.mark.rb_parity
