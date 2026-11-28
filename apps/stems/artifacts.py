"""Validation for precomputed Demucs four-stem artifact bundles.

Mini-PRD
========

``private-path-redacted/<stable_id>/manifest.json`` is the only supported artifact
contract.  Version 1 has this exact shape::

    {
      "schema_version": 1,
      "stable_id": "canonical-track-id",
      "model": {"name": "htdemucs", "version": "4.0.1"},
      "source": {"path": "/music/source.flac", "sha256": "...64 hex..."},
      "files": {
        "vocals": "vocals.wav", "drums": "drums.wav",
        "bass": "bass.wav", "other": "other.wav"
      }
    }

* [if] every declared part is a regular WAV within its own bundle [then \u26d4]
  the reader exposes it only after metadata validation.
* [if] sample rate, frame count, or channels differ across parts [then \u26d4]
  the bundle is rejected instead of reporting a false, playable stem set.
* [if] a manifest, stable id, model, source provenance, or file entry is
  malformed [then \u26d4] validation fails explicitly; this module never
  generates, repairs, or substitutes audio.

Schema-v3 writers may also add measured ``source.quality`` and per-part
``stem_quality`` blocks. The source block records container, codec, lossless,
bitrate_kbps, sample_rate_hz, channels, duration_s and bytes; each part block
records codec, bitrate_kbps, bitrate_mode and part_bytes, alongside the older
quality aliases. These fields are additive evidence: their absence in an old
manifest means unknown, not a reason to invent values. The v3 loader projects
the playback fields it needs and ignores these extra raw keys.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from pathlib import Path

LOGGER = logging.getLogger(__name__)

from apps.stems import artifacts_flac as _flac_md
from apps.stems import mp3_metadata as _mp3_md

# Bind submodule helpers on this module for tests that import from
# apps.stems.artifacts (not part of __all__).
_flac_block_size_from_header = _flac_md._flac_block_size_from_header
_flac_valid_frame_header_at = _flac_md._flac_valid_frame_header_at
_find_mp3_sync = _mp3_md._find_mp3_sync
_id3v2_skip_size = _mp3_md._id3v2_skip_size
_validate_mp3_xing_tail = _mp3_md._validate_mp3_xing_tail


from apps.stems.artifact_quality import AudioQuality, read_audio_quality  # noqa: E402
from apps.stems.artifact_types import StemArtifactError, WavMetadata  # noqa: E402
from apps.stems.artifacts_bundle import (  # noqa: E402
    StemArtifactDisposition,
    classify_bundle_top_level_artifact,
    load_stem_bundle as _load_stem_bundle_impl,
    read_manifest_raw,
    read_stem_container_metadata,
    resolve_manifest_stem_path,
    _require_regular_file,
)
from apps.stems.artifacts_models import (  # noqa: E402
    DEFAULT_STEMS_DIR,
    FRAME_MISMATCH_TOL_S,
    PRODUCTION_ROFORMER_STEMS_DIR,
    ROFORMER_PARTS,
    STEM_LAYOUTS,
    STEM_PARTS,
    DemucsModel,
    StemBundle,
    StemBundleNotFoundError,
    StemManifest,
    StemPart,
    StemSourceProvenance,
    stems_accept_v2,
    validate_stable_id,
)
from apps.stems.artifacts_summary import (  # noqa: E402
    STEM_SUMMARY_TTL_S,
    _STEM_SUMMARY_CACHE,
    _STEM_SUMMARY_LOCK,
    bulk_stem_summaries as _bulk_stem_summaries_impl,
    summarize_stem_bundle,
)
from apps.stems.flac_metadata import read_flac_metadata  # noqa: E402
from apps.stems.mp3_metadata import read_mp3_metadata, scan_mp3_frames  # noqa: E402
from apps.stems.wav_metadata import read_wav_metadata  # noqa: E402

load_stem_bundle = _load_stem_bundle_impl
load_stem_bundle.__module__ = __name__
bulk_stem_summaries = _bulk_stem_summaries_impl
bulk_stem_summaries.__module__ = __name__


def stem_roots(primary: Path | None = None) -> tuple[Path, ...]:
    """Stem stores to search, in precedence order.

    Demucs 4-part first: it drives more controls (DRUMS included), so where a
    track has both, the richer bundle wins.
    """
    first = Path(primary) if primary is not None else DEFAULT_STEMS_DIR
    return (first, PRODUCTION_ROFORMER_STEMS_DIR) if first != PRODUCTION_ROFORMER_STEMS_DIR else (first,)


def stem_label_clip_api_path(stable_id: str, part: str, *, api_prefix: str = "/api/v1") -> str:
    """Relative API path for streaming one validated stem part in a label task."""
    validate_stable_id(stable_id)
    if part not in STEM_PARTS and part not in ROFORMER_PARTS:
        raise StemArtifactError(f"unsupported stem part for label clip: {part!r}")
    prefix = api_prefix.rstrip("/")
    return f"{prefix}/tracks/{stable_id}/stems/{part}"


def validate_label_stem_clip(
    stable_id: str,
    part: str,
    *,
    stems_dir: Path = DEFAULT_STEMS_DIR,
    roots: Sequence[Path] | None = None,
) -> StemBundle:
    """Load a bundle for a labelling clip; refuse when the part is missing or invalid."""
    bundle = load_stem_bundle(stable_id, stems_dir=stems_dir, roots=roots)
    if part not in bundle.files:
        raise StemArtifactError(f"bundle for {stable_id!r} has no part {part!r}")
    return bundle


__all__ = [
    "AudioQuality",
    "read_audio_quality",
    "DEFAULT_STEMS_DIR",
    "ROFORMER_PARTS",
    "PRODUCTION_ROFORMER_STEMS_DIR",
    "STEM_LAYOUTS",
    "STEM_PARTS",
    "STEM_SUMMARY_TTL_S",
    "StemArtifactDisposition",
    "DemucsModel",
    "StemArtifactError",
    "StemBundle",
    "StemBundleNotFoundError",
    "StemManifest",
    "StemPart",
    "StemSourceProvenance",
    "WavMetadata",
    "bulk_stem_summaries",
    "classify_bundle_top_level_artifact",
    "load_stem_bundle",
    "read_manifest_raw",
    "read_flac_metadata",
    "read_mp3_metadata",
    "read_stem_container_metadata",
    "read_wav_metadata",
    "resolve_manifest_stem_path",
    "scan_mp3_frames",
    "stem_roots",
    "summarize_stem_bundle",
    "stem_label_clip_api_path",
    "validate_label_stem_clip",
    "validate_stable_id",
]
