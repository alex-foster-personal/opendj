"""Admission of a new canonical generation, from staged bytes immediately before swap.

[if] any part violates a source ceiling [then] refuse before live mutation, [else stop].
[if] the staged generation passes [then] stamp additive v3 quality evidence, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

from apps.shared.ffmpeg import FfmpegUnavailable, resolve_ffmpeg
from apps.stems import stem_encode
from apps.stems.artifact_quality import AudioQuality, quality_violations, read_audio_quality
from apps.stems.artifact_types import StemArtifactError
from apps.stems.artifacts_bundle import (
    _load_v3_bundle,
    _require_regular_file,
    read_manifest_raw,
    read_stem_container_metadata,
)
from apps.stems.artifacts_models import FRAME_MISMATCH_TOL_S
from apps.stems.stem_size_policy import STEM_OUTPUT_CEILING_KBPS, StemQualityError, StemSizeError


def _require_capabilities() -> None:
    """No lossless substitution is permitted when encoding capabilities are missing."""
    try:
        resolve_ffmpeg()
        stem_encode.require_mp3_encoder()
    except (FfmpegUnavailable, stem_encode.Mp3EncoderUnavailableError, ImportError) as exc:
        raise StemQualityError(f"publication capability unavailable: {exc}") from exc


def _require_declared_audio(part: str, quality: AudioQuality, audio: dict) -> None:
    """A compliant manifest must describe the actual playable stream geometry."""
    for key, measured in (("sample_rate", quality.sample_rate_hz), ("channels", quality.channels)):
        if audio.get(key) != measured:
            raise StemQualityError(f"{part}: declared {key} {audio.get(key)!r} differs from bytes {measured}")
    frames = audio.get("frame_count")
    if not isinstance(frames, int) or frames <= 0:
        raise StemQualityError(f"{part}: invalid declared frame_count {frames!r}")
    if abs(frames / quality.sample_rate_hz - quality.duration_seconds) > FRAME_MISMATCH_TOL_S:
        raise StemQualityError(f"{part}: declared frame_count {frames} differs from byte-derived duration")
    if "codec" in audio and audio["codec"] != quality.codec:
        raise StemQualityError(f"{part}: declared audio codec {audio['codec']!r} differs from {quality.codec}")


def _require_staged_part_paths(staging: Path, raw: dict) -> None:
    """Directory symlinks must not become dangling after the staging rename."""
    for part, declared in raw["files"].items():
        component = staging
        for name in Path(declared).parts:
            component = component / name
            if component.is_symlink():
                raise StemQualityError(f"{raw['stable_id']}: {part}: symlink in staged stem path")


def _measure_source(source: dict, source_path: Path | None, stable_id: str) -> tuple[Path, AudioQuality]:
    """Resolve and probe the source, identifying unavailable facts as a source refusal."""
    if source_path is None:
        recorded_path = source.get("path")
        if not isinstance(recorded_path, str) or not recorded_path.strip():
            raise StemQualityError(f"{stable_id}: missing source path for byte-derived quality")
        source_path = Path(recorded_path)
    try:
        return source_path, read_audio_quality(source_path)
    except StemArtifactError as exc:
        raise StemQualityError(f"{stable_id}: source quality unavailable: {exc}") from exc


def admit_staged_bundle(staging: Path, stable_id: str, source_path: Path | None = None) -> None:
    """Measure, assert and stamp; incoming quality and size_policy claims have no authority."""
    try:
        _require_capabilities()
        if staging.is_symlink() or not staging.is_dir():
            raise StemQualityError(f"{stable_id}: staging must be a real directory")
        manifest_path = staging / "manifest.json"
        _require_regular_file(manifest_path, label="manifest.json")
        raw = read_manifest_raw(manifest_path)
        if raw.get("schema_version") != 3:
            raise StemQualityError(f"{stable_id}: new publication requires schema v3")
        try:
            bundle = _load_v3_bundle(stable_id, staging.resolve(), raw)
        except (TypeError, ValueError, OverflowError) as exc:
            raise StemQualityError(f"{stable_id}: invalid staged manifest: {exc}") from exc
        _require_staged_part_paths(staging, raw)
        source = raw["source"]
        source_path, source_quality = _measure_source(source, source_path, stable_id)
        measured_parts: dict[str, dict] = {}
        for part, path in bundle.files.items():
            # The loader validates declarations and regular-file containment;
            # this validates suffix/magic and all encoded frame geometry.
            read_stem_container_metadata(path)
            quality = read_audio_quality(path)
            violations = quality_violations(source_quality, quality)
            if violations:
                raise StemQualityError(f"{stable_id}: {part}: {'; '.join(violations)}")
            if raw.get("codec") != quality.codec:
                raise StemQualityError(f"{stable_id}: {part}: declared codec differs from bytes {quality.codec}")
            _require_declared_audio(part, quality, raw["audio"])
            measured_parts[part] = quality.to_stem_manifest_dict()
        source["path"] = str(source_path)
        source["quality"] = source_quality.to_source_manifest_dict()
        raw["stem_quality"] = measured_parts
        raw["quality_policy"] = {"version": 1, "ceiling_kbps": STEM_OUTPUT_CEILING_KBPS, "verdict": "compliant"}
        raw.pop("codec_fallback", None)
        raw.pop("size_policy", None)
        manifest_path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8", newline="\n")
    except (StemArtifactError, StemSizeError, OSError) as exc:
        raise StemQualityError(f"{stable_id}: publication quality refused: {exc}") from exc
