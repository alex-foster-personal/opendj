"""Byte-derived quality facts used by the shared publication boundary.

[if] quality is probed [then] frame facts and every ceiling axis are checked, [else stop].
"""

from __future__ import annotations

import struct
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from apps.stems.artifact_quality import quality_violations, read_audio_quality
from apps.stems.artifact_types import StemArtifactError
from tests.stems.stem_set_support import mp3_source

pytestmark = [pytest.mark.requirement("STEM-8231"), pytest.mark.requires_audio_stack]


def test_real_cbr_header_bitrate_needs_no_decoder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = mp3_source(tmp_path / "source.mp3", kbps=128)

    def refuse_subprocess(*args: object, **kwargs: object) -> None:
        raise AssertionError("header-only probe must not run a subprocess")

    monkeypatch.setattr(subprocess, "run", refuse_subprocess)
    quality = read_audio_quality(source)
    assert quality.bitrate_kbps == 128
    assert quality.bitrate_mode == "cbr"
    assert quality.bit_depth is None
    assert quality.effective_kbps == quality.size_bytes * 8 / quality.duration_seconds / 1000
    assert quality_violations(quality, quality) == ()
    assert quality.to_dict()["sample_rate_hz"] == 44100


def test_manifest_serializers_add_measured_aliases_without_dropping_facts(tmp_path: Path) -> None:
    """[if] quality is serialized for a manifest [then] byte aliases match the probe, [else stop]."""
    quality = read_audio_quality(mp3_source(tmp_path / "source.mp3", kbps=128))

    source = quality.to_source_manifest_dict()
    part = quality.to_stem_manifest_dict()

    assert source["duration_s"] == quality.duration_seconds
    assert source["bytes"] == quality.size_bytes
    assert part["part_bytes"] == quality.size_bytes
    for key, value in quality.to_dict().items():
        assert source[key] == value
        assert part[key] == value


def test_all_quality_axes_are_compared(tmp_path: Path) -> None:
    quality = read_audio_quality(mp3_source(tmp_path / "source.mp3", kbps=128))
    bad = replace(
        quality,
        container="flac",
        codec="flac",
        lossless=True,
        sample_rate_hz=48000,
        bit_depth=24,
        channels=3,
        size_bytes=quality.size_bytes + 1,
        bitrate_kbps=320,
        bitrate_mode="vbr",
    )
    violations = "; ".join(quality_violations(replace(quality, bit_depth=16), bad))
    for axis in ("codec", "lossless", "bitrate", "sample_rate", "bit_depth", "channels", "size_bytes"):
        assert axis in violations


def test_real_vbr_is_not_mistaken_for_cbr(tmp_path: Path) -> None:
    import numpy as np
    import soundfile as sf

    source = tmp_path / "vbr.mp3"
    samples = np.random.default_rng(43).normal(0, 0.05, (44100 * 3, 2)).astype("float32")
    samples[:44100] = 0
    sf.write(source, samples, 44100, format="MP3", bitrate_mode="VARIABLE", compression_level=0.4)
    quality = read_audio_quality(source)
    assert quality.bitrate_mode == "vbr"
    assert "bitrate_mode" in "; ".join(quality_violations(quality, quality))


@pytest.mark.parametrize("codec,depth", [("WAV", "PCM_24"), ("FLAC", "PCM_16")])
def test_lossless_bit_depth_is_taken_from_header(tmp_path: Path, codec: str, depth: str) -> None:
    import numpy as np
    import soundfile as sf

    source = tmp_path / "deliberately-misnamed.mp3"
    sf.write(source, np.zeros((44100, 2)), 44100, format=codec, subtype=depth)
    quality = read_audio_quality(source)
    assert quality.container == codec.lower()
    assert quality.lossless
    assert quality.bit_depth == int(depth[4:])


def test_changed_mp3_channels_are_refused(tmp_path: Path) -> None:
    from apps.stems.mp3_frame import _id3v2_skip_size, _mpeg_layer3_frame_size

    source = mp3_source(tmp_path / "source.mp3", kbps=128)
    data = bytearray(source.read_bytes())
    offset = _id3v2_skip_size(bytes(data))
    # LAME may write a differently-sized metadata frame first. Walk true headers.
    from apps.stems.mp3_frame import _mpeg_bitrate_kbps, _mpeg_sample_rate, _parse_mpeg_frame_header

    version, layer, bitrate, rate, padding, _ = _parse_mpeg_frame_header(bytes(data[offset : offset + 4]))
    offset += _mpeg_layer3_frame_size(
        version, _mpeg_bitrate_kbps(version, layer, bitrate), _mpeg_sample_rate(version, rate), padding
    )
    data[offset + 3] |= 0xC0
    source.write_bytes(data)
    with pytest.raises(StemArtifactError, match="channels"):
        read_audio_quality(source)


def test_ape_signature_cannot_hide_a_gap_and_unchecked_frames(tmp_path: Path) -> None:
    from apps.stems.mp3_frame import (
        _id3v2_skip_size,
        _mpeg_bitrate_kbps,
        _mpeg_layer3_frame_size,
        _mpeg_sample_rate,
        _parse_mpeg_frame_header,
    )

    part = mp3_source(tmp_path / "part.mp3", kbps=128)
    high = mp3_source(tmp_path / "high.mp3", kbps=320).read_bytes()
    offset = _id3v2_skip_size(high)
    last_frame = b""
    while offset + 4 <= len(high):
        version, layer, bitrate, rate, padding, _ = _parse_mpeg_frame_header(high[offset : offset + 4])
        size = _mpeg_layer3_frame_size(
            version,
            _mpeg_bitrate_kbps(version, layer, bitrate),
            _mpeg_sample_rate(version, rate),
            padding,
        )
        last_frame = high[offset : offset + size]
        offset += size
    # Deliberately malformed trailer around real encoder output. The old scan
    # accepted any gap as trailing data whenever this footer signature existed.
    footer = struct.pack("<8sIIII8s", b"APETAGEX", 2000, 32, 0, 0, bytes(8))
    part.write_bytes(part.read_bytes() + bytes(8) + last_frame + footer)
    with pytest.raises(StemArtifactError, match=r"APE|unchecked|frame sync"):
        read_audio_quality(part)


@pytest.mark.parametrize("id3v1", [False, True])
def test_valid_ape_trailer_keeps_all_audio_frames_checked(tmp_path: Path, id3v1: bool) -> None:
    part = mp3_source(tmp_path / "part.mp3", kbps=128)
    footer = struct.pack("<8sIIII8s", b"APETAGEX", 2000, 32, 0, 0, bytes(8))
    trailer = footer + (b"TAG" + bytes(125) if id3v1 else b"")
    part.write_bytes(part.read_bytes() + trailer)
    quality = read_audio_quality(part)
    assert quality.bitrate_kbps == 128
    assert quality.bitrate_mode == "cbr"
