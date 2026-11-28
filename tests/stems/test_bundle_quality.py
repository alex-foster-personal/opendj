"""Real publication admission evidence for issue #11441.

[if] staged bytes exceed source ceilings [then] no live rename occurs, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.stems.artifact_quality import read_audio_quality
from apps.stems.artifacts import load_stem_bundle
from apps.stems.bundle_lock import publish_bundle, replace_bundle_dir
from apps.stems.bundle_publish import PRESETS, publish_stems_local, stem_manifest
from apps.stems.stem_size_policy import StemQualityError
from tests.stems.stem_set_support import PARTS, lossless_parts, mp3_parts_at, mp3_source, publish_result

pytestmark = [pytest.mark.requirement("STEM-8231"), pytest.mark.requires_audio_stack]
SID = "c" * 40
PRESET = PRESETS["htdemucs-ov0.25"]


def _source(tmp_path: Path, rate: int = 133) -> Path:
    """Real 128 kbps MPEG audio plus a valid ID3 padding tag, never invented probe facts."""
    from apps.stems.artifacts import read_mp3_metadata

    path = mp3_source(tmp_path / "source.mp3", kbps=128)
    metadata = read_mp3_metadata(path)
    duration = metadata.frame_count / metadata.sample_rate
    padding = max(0, round(rate * 1000 * duration / 8) - path.stat().st_size - 10)
    size = bytes((padding >> 21 & 127, padding >> 14 & 127, padding >> 7 & 127, padding & 127))
    path.write_bytes(b"ID3\x04\x00\x00" + size + b"\x00" * padding + path.read_bytes())
    measured = path.stat().st_size * 8 / duration / 1000
    assert rate - 0.1 <= measured <= rate + 0.1
    return path


def _staged(tmp_path: Path, source: Path, codec: str) -> Path:
    staging = tmp_path / "stage"
    staging.mkdir()
    parts = (
        lossless_parts("flac", seed=1)
        if codec == "flac"
        else mp3_parts_at(dict.fromkeys(PARTS, 128), seed=1, tmp=tmp_path / "encoded")
    )
    for part, content in parts.items():
        (staging / f"{part}.{codec}").write_bytes(content)
    raw = stem_manifest(SID, str(source), publish_result(parts, codec), PRESET.stamp())
    raw["quality_policy"] = {"version": 1, "ceiling_kbps": 256, "verdict": "compliant"}
    raw["source"]["quality"] = {"lossless": True, "duration_s": 0.25, "bytes": 1}
    raw["stem_quality"] = {part: {"bitrate_kbps": 999, "part_bytes": 1} for part in PARTS}
    (staging / "manifest.json").write_text(json.dumps(raw), encoding="utf-8")
    return staging


@pytest.mark.parametrize("source_rate", [129, 133, 137])
@pytest.mark.parametrize("requested", ["by-source", "flac"])
def test_oversize_flac_from_measured_mp3_cannot_land(tmp_path: Path, source_rate: int, requested: str) -> None:
    source = _source(tmp_path, source_rate)
    parts = lossless_parts("flac", seed=2)
    assert all(len(content) > source.stat().st_size for content in parts.values())
    with pytest.raises(StemQualityError, match=r"lossless|codec"):
        publish_stems_local(
            SID, source, publish_result(parts, "flac"), PRESET, tmp_path / "data", requested_codec=requested
        )
    assert not (tmp_path / "data" / "state" / "stems" / SID).exists()


def test_compliant_mp3_evidence_is_regenerated_from_bytes(tmp_path: Path) -> None:
    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "mp3")
    before = {p.name: p.read_bytes() for p in stage.glob("*.mp3")}
    dest = tmp_path / "data" / "state" / "stems" / SID
    publish_bundle(dest, staged_dir=stage)
    raw = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    assert raw["schema_version"] == 3
    assert raw["quality_policy"] == {"version": 1, "ceiling_kbps": 256, "verdict": "compliant"}
    source_quality = raw["source"]["quality"]
    measured_source = read_audio_quality(source)
    assert {
        "container",
        "codec",
        "lossless",
        "bitrate_kbps",
        "sample_rate_hz",
        "channels",
        "duration_s",
        "bytes",
    } <= set(source_quality)
    assert source_quality["codec"] == "mp3"
    assert source_quality["bitrate_kbps"] == 128
    assert source_quality["container"] == "mp3"
    assert source_quality["sample_rate_hz"] == measured_source.sample_rate_hz
    assert source_quality["channels"] == measured_source.channels
    assert source_quality["duration_s"] == measured_source.duration_seconds
    assert source_quality["bytes"] == source.stat().st_size
    assert source_quality["lossless"] is False
    assert 132.9 <= raw["source"]["quality"]["effective_kbps"] <= 133.1
    assert set(raw["stem_quality"]) == set(PARTS)
    for part in PARTS:
        part_quality = raw["stem_quality"][part]
        assert {"codec", "bitrate_kbps", "bitrate_mode", "part_bytes"} <= set(part_quality)
        assert part_quality["codec"] == "mp3"
        assert part_quality["bitrate_kbps"] == 128
        assert part_quality["bitrate_mode"] == "cbr"
        assert part_quality["part_bytes"] == (dest / f"{part}.mp3").stat().st_size
        assert (dest / f"{part}.mp3").read_bytes() == before[f"{part}.mp3"]
    assert load_stem_bundle(SID, roots=[dest.parent]).media_type == "audio/mpeg"


@pytest.mark.parametrize("entrypoint", ["publish", "replace"])
def test_shared_entrypoint_ignores_forged_compliance(tmp_path: Path, entrypoint: str) -> None:
    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "flac")
    dest = tmp_path / "data" / "state" / "stems" / SID
    with pytest.raises(StemQualityError):
        if entrypoint == "publish":
            publish_bundle(dest, staged_dir=stage)
        else:
            replace_bundle_dir(stage, dest)
    assert not dest.exists()


def test_final_staged_bytes_are_checked_after_precommit(tmp_path: Path) -> None:
    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "mp3")
    bad = lossless_parts("flac", seed=3)["vocals"]
    dest = tmp_path / "data" / "state" / "stems" / SID

    def corrupt_staged_part() -> None:
        (stage / "vocals.mp3").write_bytes(bad)

    with pytest.raises(StemQualityError):
        publish_bundle(dest, staged_dir=stage, before_commit=corrupt_staged_part)
    assert not dest.exists()


@pytest.mark.parametrize("capability", ["ffmpeg", "mp3 encoder"])
def test_missing_capability_refuses_before_live_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capability: str
) -> None:
    from apps.stems import stem_encode

    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "mp3")
    if capability == "ffmpeg":
        monkeypatch.setenv("MDT_FFMPEG", str(tmp_path / "missing-ffmpeg"))
    else:
        real_preflight = stem_encode.require_mp3_encoder
        monkeypatch.setattr(stem_encode, "require_mp3_encoder", lambda: real_preflight("UNAVAILABLE"))
    dest = tmp_path / "data" / "state" / "stems" / SID
    with pytest.raises(StemQualityError):
        publish_bundle(dest, staged_dir=stage)
    assert not dest.exists()


def test_missing_source_refuses_even_with_compliance_claim(tmp_path: Path) -> None:
    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "mp3")
    source.unlink()
    dest = tmp_path / "data" / "state" / "stems" / SID
    with pytest.raises(StemQualityError, match="source"):
        publish_bundle(dest, staged_dir=stage)
    assert not dest.exists()


@pytest.mark.parametrize("axis", ["bitrate_kbps", "sample_rate_hz", "channels", "size_bytes", "bitrate_mode"])
def test_each_encoded_axis_is_enforced_at_the_real_boundary(tmp_path: Path, axis: str) -> None:
    import numpy as np
    import soundfile as sf

    from apps.stems.stem_encode import encode_mp3

    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "mp3")
    part_path = stage / "vocals.mp3"
    if axis == "size_bytes":
        padding = source.stat().st_size
        size = bytes((padding >> 21 & 127, padding >> 14 & 127, padding >> 7 & 127, padding & 127))
        part_path.write_bytes(b"ID3\x04\x00\x00" + size + b"\x00" * padding + part_path.read_bytes())
    elif axis == "channels":
        sf.write(source, np.zeros((44100 * 4, 1)), 44100, format="MP3", bitrate_mode="CONSTANT", compression_level=0.66)
    elif axis == "bitrate_mode":
        samples = np.random.default_rng(25).normal(0, 0.1, (44100 * 4, 2)).astype("float32")
        samples[:44100] = 0
        sf.write(part_path, samples, 44100, format="MP3", bitrate_mode="VARIABLE", compression_level=0.5)
    else:
        rate = 48000 if axis == "sample_rate_hz" else 44100
        bitrate = 192 if axis == "bitrate_kbps" else 128
        encode_mp3(np.zeros((rate * 4, 2)), rate, part_path, cbr_kbps=bitrate)
    dest = tmp_path / "data" / "state" / "stems" / SID
    with pytest.raises(StemQualityError, match=axis):
        publish_bundle(dest, staged_dir=stage)
    assert not dest.exists()


def test_symlinked_stem_directory_cannot_break_after_publication(tmp_path: Path) -> None:
    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "mp3")
    (stage / "real").mkdir()
    (stage / "vocals.mp3").rename(stage / "real" / "vocals.mp3")
    try:
        (stage / "linked").symlink_to(stage / "real", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"creating directory symlinks is unavailable on this filesystem: {exc}")
    manifest_path = stage / "manifest.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw["files"]["vocals"] = "linked/vocals.mp3"
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")
    dest = tmp_path / "data" / "state" / "stems" / SID
    with pytest.raises(StemQualityError, match="symlink"):
        publish_bundle(dest, staged_dir=stage)
    assert not dest.exists()


@pytest.mark.parametrize("field,value", [("layout", []), ("frame_count", float("inf"))])
def test_malformed_manifest_is_a_named_quality_refusal(tmp_path: Path, field: str, value: object) -> None:
    source = _source(tmp_path)
    stage = _staged(tmp_path, source, "mp3")
    manifest_path = stage / "manifest.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if field == "layout":
        raw[field] = value
    else:
        raw["audio"][field] = value
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")
    dest = tmp_path / "data" / "state" / "stems" / SID
    with pytest.raises(StemQualityError, match="manifest"):
        publish_bundle(dest, staged_dir=stage)
    assert not dest.exists()
