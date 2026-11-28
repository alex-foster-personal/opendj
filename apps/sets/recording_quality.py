"""Set recording quality: the format the master mix is written in (SETREC).

Each choice states its predicted size per hour, worked out from the format:

  * an uncompressed format is exact: sample rate x channels x bytes per sample
    x 3600;
  * a lossless compressed format (FLAC) is an ESTIMATE: the uncompressed size
    times :data:`FLAC_TYPICAL_RATIO`, the share of the PCM size FLAC typically
    keeps on loud, mastered dance music;
  * a lossy format (AAC) is NOMINAL: bitrate x 3600 / 8. ffmpeg's native aac
    encoder holds an average bitrate with a bit reservoir, not strict CBR, so a
    real file lands within a few percent of it (plus a 7-byte ADTS header per
    frame); stated as an estimate.

Only formats the BUNDLED ffmpeg (``scripts/build_ffmpeg_lgpl.py``) can encode
are offered: AAC (native LGPL encoder, ADTS stream), FLAC and PCM WAV. A new
codec needs that build to gain an encoder first, which is a full app build,
not a hot fix.

The choice is stored as one small JSON file in the sets root and read at each
recording start; an existing recording is never converted or rewritten.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

QualityId = Literal["aac192", "aac320", "flac", "wav"]
SegmentFormat = Literal["aac", "flac", "wav"]

#: Where the choice is stored, inside the sets root.
QUALITY_FILENAME = "recording-quality.json"
#: A reasonable size at good quality: AAC 192 kbps, about 86 MB an hour.
DEFAULT_QUALITY: QualityId = "aac192"
#: The rate the size estimates are stated at: the page's usual AudioContext rate.
NOMINAL_SAMPLE_RATE = 48_000
NOMINAL_CHANNELS = 2
NOMINAL_BIT_DEPTH = 16
SECONDS_PER_HOUR = 3600
#: FLAC output size over PCM size, typical for loud mastered dance music
#: (quiet or sparse material compresses further). An estimate, stated as one.
FLAC_TYPICAL_RATIO = 0.65


@dataclass(frozen=True)
class RecordingQuality:
    id: QualityId
    label: str
    segment_format: SegmentFormat
    lossless: bool
    compressed: bool
    #: True when the bytes per hour are a typical-ratio estimate, not exact.
    size_is_estimate: bool
    #: Nominal bitrate of a lossy choice; None for the lossless ones.
    bitrate_kbps: int | None = None


QUALITIES: dict[QualityId, RecordingQuality] = {
    "aac192": RecordingQuality("aac192", "Compressed (AAC 192 kbps)", "aac", False, True, True, 192),
    "aac320": RecordingQuality("aac320", "Compressed high (AAC 320 kbps)", "aac", False, True, True, 320),
    "flac": RecordingQuality("flac", "Compressed lossless (FLAC)", "flac", True, True, True),
    "wav": RecordingQuality("wav", "Uncompressed lossless (WAV)", "wav", True, False, False),
}


class RecordingQualityInvalid(ValueError):
    """A quality id that is not one of :data:`QUALITIES`, or an unreadable store."""


def pcm_bytes_per_hour(
    sample_rate: int = NOMINAL_SAMPLE_RATE,
    channels: int = NOMINAL_CHANNELS,
    bit_depth: int = NOMINAL_BIT_DEPTH,
) -> int:
    """Exact uncompressed PCM bytes for one hour."""
    return sample_rate * channels * (bit_depth // 8) * SECONDS_PER_HOUR


def bytes_per_hour(quality: RecordingQuality) -> int:
    """Predicted bytes per hour for ``quality`` at the nominal format."""
    pcm = pcm_bytes_per_hour()
    if quality.segment_format == "aac":
        assert quality.bitrate_kbps is not None, quality
        return quality.bitrate_kbps * 1000 * SECONDS_PER_HOUR // 8
    elif quality.segment_format == "wav":
        return pcm
    elif quality.segment_format == "flac":
        return round(pcm * FLAC_TYPICAL_RATIO)
    raise RecordingQualityInvalid(f"no size formula for {quality.segment_format!r}")


def describe_qualities() -> list[dict[str, object]]:
    """Every choice with its predicted size per hour, for the routes and UI."""
    return [
        {
            "id": q.id,
            "label": q.label,
            "segment_format": q.segment_format,
            "lossless": q.lossless,
            "compressed": q.compressed,
            "bytes_per_hour": bytes_per_hour(q),
            "size_is_estimate": q.size_is_estimate,
            "bitrate_kbps": q.bitrate_kbps,
            "size_basis": _size_basis(q),
        }
        for q in QUALITIES.values()
    ]


def _size_basis(q: RecordingQuality) -> str:
    if q.bitrate_kbps is not None:
        return f"{q.bitrate_kbps} kbps nominal average bitrate x 3600 / 8 (estimate, within a few percent)"
    pcm = f"{NOMINAL_SAMPLE_RATE} Hz, {NOMINAL_CHANNELS} channels, {NOMINAL_BIT_DEPTH}-bit"
    if q.size_is_estimate:
        return f"{pcm}, x {FLAC_TYPICAL_RATIO} typical FLAC ratio (estimate)"
    elif not q.size_is_estimate:
        return f"{pcm} (exact)"
    raise RecordingQualityInvalid(f"no size basis for {q.id!r}")


def quality_by_id(quality_id: str) -> RecordingQuality:
    if quality_id not in QUALITIES:
        raise RecordingQualityInvalid(f"quality {quality_id!r} is not one of {sorted(QUALITIES)}")
    return QUALITIES[quality_id]  # type: ignore[index]


def read_quality(sets_root: Path) -> RecordingQuality:
    """The stored choice, or :data:`DEFAULT_QUALITY` when none was stored."""
    path = Path(sets_root) / QUALITY_FILENAME
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return QUALITIES[DEFAULT_QUALITY]
    except (OSError, ValueError) as exc:
        raise RecordingQualityInvalid(f"{path} could not be read: {exc}") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("quality"), str):
        raise RecordingQualityInvalid(f"{path} does not hold a quality choice: {parsed!r}")
    return quality_by_id(parsed["quality"])


def write_quality(sets_root: Path, quality_id: str) -> RecordingQuality:
    """Store ``quality_id`` for the NEXT recording; a running one is unchanged."""
    quality = quality_by_id(quality_id)
    path = Path(sets_root) / QUALITY_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"quality": quality.id}), encoding="utf-8")
    os.replace(tmp, path)
    return quality


def quality_payload(sets_root: Path) -> dict[str, object]:
    """``{"quality", "default", "choices"}`` for the GET and PUT routes."""
    return {
        "quality": read_quality(sets_root).id,
        "default": DEFAULT_QUALITY,
        "choices": describe_qualities(),
    }


__all__ = [
    "DEFAULT_QUALITY",
    "FLAC_TYPICAL_RATIO",
    "QUALITIES",
    "QUALITY_FILENAME",
    "RecordingQuality",
    "RecordingQualityInvalid",
    "SegmentFormat",
    "bytes_per_hour",
    "describe_qualities",
    "pcm_bytes_per_hour",
    "quality_by_id",
    "quality_payload",
    "read_quality",
    "write_quality",
]
