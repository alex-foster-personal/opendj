"""Immutable audio quality measured from container bytes, never manifest claims.

[if] an MP3 is measured [then] all audio frame headers establish its bitrate, [else stop].
[if] a part exceeds a source axis [then] its named ceiling violation is returned, [else stop].
"""

from __future__ import annotations

import json
import math
import struct
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from apps.stems.artifact_types import StemArtifactError
from apps.stems.artifacts_flac import read_flac_metadata
from apps.stems.mp3_frame import (
    _find_mp3_sync,
    _id3v2_skip_size,
    _mp3_side_info_len,
    _mpeg_bitrate_kbps,
    _mpeg_layer3_frame_size,
    _mpeg_sample_rate,
    _parse_mpeg_frame_header,
)
from apps.stems.mp3_metadata import read_mp3_metadata
from apps.stems.mp3_scan import scan_mp3_frames
from apps.stems.stem_mp4 import StemMp4Error, resolve_ffprobe
from apps.stems.stem_size_policy import STEM_OUTPUT_CEILING_KBPS, SourceQuality, stem_output_spec
from apps.stems.wav_metadata import read_wav_metadata


@dataclass(frozen=True, slots=True)
class AudioQuality:
    """Actual stream facts; MP3 bitrate is from audio headers, not file size."""

    container: str
    codec: str
    lossless: bool
    sample_rate_hz: int
    bit_depth: int | None
    channels: int
    duration_seconds: float
    size_bytes: int
    bitrate_kbps: float
    effective_kbps: float
    bitrate_mode: str

    def __post_init__(self) -> None:
        for name in ("sample_rate_hz", "channels", "duration_seconds", "size_bytes", "bitrate_kbps", "effective_kbps"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise StemArtifactError(f"invalid audio quality {name}: {value!r}")
        if self.bit_depth is not None and (not math.isfinite(self.bit_depth) or self.bit_depth <= 0):
            raise StemArtifactError(f"invalid audio quality bit_depth: {self.bit_depth!r}")

    def as_source_quality(self) -> SourceQuality:
        return SourceQuality(
            container=self.container,
            codec=self.codec,
            lossless=self.lossless,
            sample_rate_hz=self.sample_rate_hz,
            bit_depth=self.bit_depth,
            channels=self.channels,
            duration_s=self.duration_seconds,
            size_bytes=self.size_bytes,
        )

    def to_dict(self) -> dict[str, str | bool | int | float | None]:
        return asdict(self)

    def to_source_manifest_dict(self) -> dict[str, str | bool | int | float | None]:
        """Serialize measured source facts with the schema-v3 manifest aliases."""
        quality = self.to_dict()
        quality.update({"duration_s": self.duration_seconds, "bytes": self.size_bytes})
        return quality

    def to_stem_manifest_dict(self) -> dict[str, str | bool | int | float | None]:
        """Serialize measured part facts with the schema-v3 manifest alias."""
        quality = self.to_dict()
        quality["part_bytes"] = self.size_bytes
        return quality


def quality_violations(source: AudioQuality, part: AudioQuality) -> tuple[str, ...]:
    """Compare every measured axis and the canonical MP3 CBR output policy."""
    spec = stem_output_spec(source.as_source_quality())
    breaches: list[str] = []
    if part.container != "mp3" or part.codec != spec.codec:
        breaches.append(f"codec {part.container}/{part.codec}, allowed mp3/mp3")
    if part.bitrate_mode != "cbr":
        breaches.append(f"bitrate_mode {part.bitrate_mode}, allowed cbr")
    if part.lossless and not source.lossless:
        breaches.append("lossless True exceeds source False")
    limits = (
        ("bitrate_kbps", part.bitrate_kbps, min(source.effective_kbps, STEM_OUTPUT_CEILING_KBPS)),
        ("sample_rate_hz", part.sample_rate_hz, spec.sample_rate_hz),
        ("channels", part.channels, source.channels),
        ("size_bytes", part.size_bytes, source.size_bytes),
    )
    for axis, measured, allowed in limits:
        if measured > allowed:
            breaches.append(f"{axis} {measured} exceeds allowed {allowed}")
    if source.bit_depth is not None and part.bit_depth is not None and part.bit_depth > source.bit_depth:
        breaches.append(f"bit_depth {part.bit_depth} exceeds allowed {source.bit_depth}")
    return tuple(breaches)


def _mp3_quality(path: Path) -> AudioQuality:
    metadata = read_mp3_metadata(path)
    data = path.read_bytes()
    offset = _find_mp3_sync(data, _id3v2_skip_size(data))
    version, _, _, _, _, _ = _parse_mpeg_frame_header(data[offset : offset + 4])
    frame_count = scan_mp3_frames(data, sync=offset, file_name=path.name, expected_version_id=version)
    rates: list[int] = []
    audio_bytes = 0
    first = True
    for _ in range(frame_count):
        ver, layer, bitrate, sample_rate, padding, channels = _parse_mpeg_frame_header(data[offset : offset + 4])
        hz = _mpeg_sample_rate(ver, sample_rate)
        kbps = _mpeg_bitrate_kbps(ver, layer, bitrate)
        size = _mpeg_layer3_frame_size(ver, kbps, hz, padding)
        if channels != metadata.channels:
            raise StemArtifactError(f"{path.name} MP3 channels changed at byte offset {offset}")
        tag_offset = offset + 4 + _mp3_side_info_len(ver, channels)
        is_metadata = first and data[tag_offset : tag_offset + 4] in {b"Info", b"Xing"}
        if not is_metadata:
            rates.append(kbps)
            audio_bytes += size
        first = False
        offset += size
    if not rates:
        raise StemArtifactError(f"{path.name} has no MP3 audio frames")
    mode = "cbr" if len(set(rates)) == 1 else "vbr"
    frame_bitrate = (
        rates[0]
        if mode == "cbr"
        else audio_bytes * 8 / (len(rates) * (1152 if version == 3 else 576) / metadata.sample_rate) / 1000
    )
    return _quality(
        path,
        container="mp3",
        codec="mp3",
        lossless=False,
        geometry=(metadata.sample_rate, None, metadata.channels),
        duration=len(rates) * (1152 if version == 3 else 576) / metadata.sample_rate,
        bitrate=frame_bitrate,
        mode=mode,
    )


def _quality(
    path: Path,
    *,
    container: str,
    codec: str,
    lossless: bool,
    geometry: tuple[int, int | None, int],
    duration: float,
    bitrate: float | None = None,
    mode: str = "lossless",
) -> AudioQuality:
    sample_rate, bit_depth, channels = geometry
    size = path.stat().st_size
    if not math.isfinite(duration) or duration <= 0:
        raise StemArtifactError(f"{path.name} invalid duration_seconds: {duration!r}")
    effective = size * 8 / duration / 1000
    return AudioQuality(
        container,
        codec,
        lossless,
        sample_rate,
        bit_depth,
        channels,
        duration,
        size,
        effective if bitrate is None else bitrate,
        effective,
        mode,
    )


def _flac_bit_depth(path: Path) -> int:
    """Extract precision from the first mandatory FLAC STREAMINFO block."""
    with path.open("rb") as handle:
        header = handle.read(42)
    if len(header) != 42 or header[4] & 0x7F or int.from_bytes(header[5:8], "big") != 34:
        raise StemArtifactError(f"{path.name} invalid FLAC STREAMINFO header")
    return ((int.from_bytes(header[18:26], "big") >> 36) & 0x1F) + 1


def _wav_format_quality(path: Path) -> tuple[str, int]:
    """Read PCM encoding and precision from an already validated RIFF stream."""
    with path.open("rb") as handle:
        offset = 12
        while offset < path.stat().st_size:
            handle.seek(offset)
            header = handle.read(8)
            size = struct.unpack("<I", header[4:8])[0]
            if header[:4] == b"fmt ":
                return _wav_fmt_quality(handle.read(min(size, 40)), path.name)
            offset += 8 + size + size % 2
    raise StemArtifactError(f"{path.name} missing WAV fmt")


def _wav_fmt_quality(payload: bytes, name: str) -> tuple[str, int]:
    """Resolve extensible fmt precision and refuse unsupported PCM subformats."""
    audio_format = struct.unpack("<H", payload[:2])[0]
    bit_depth = struct.unpack("<H", payload[14:16])[0]
    if audio_format == 0xFFFE:
        if len(payload) < 40:
            raise StemArtifactError(f"{name} truncated extensible WAV fmt")
        audio_format = struct.unpack("<H", payload[24:26])[0]
        valid_bits = struct.unpack("<H", payload[18:20])[0]
        bit_depth = valid_bits or bit_depth
    if audio_format not in {1, 3}:
        raise StemArtifactError(f"{name} unsupported WAV subformat {audio_format}")
    return ("pcm_float" if audio_format == 3 else "pcm"), bit_depth


def _lossless_quality(path: Path, container: str) -> AudioQuality:
    if container == "flac":
        metadata = read_flac_metadata(path)
        bit_depth = _flac_bit_depth(path)
        codec = "flac"
    else:
        metadata = read_wav_metadata(path)
        codec, bit_depth = _wav_format_quality(path)
    return _quality(
        path,
        container=container,
        codec=codec,
        lossless=True,
        geometry=(metadata.sample_rate, bit_depth, metadata.channels),
        duration=metadata.frame_count / metadata.sample_rate,
    )


def _ffprobe_source_stream(payload: dict, name: str) -> tuple[dict, dict]:
    """Select one audio stream in a supported source container."""
    streams = [s for s in payload["streams"] if s.get("codec_type") == "audio"]
    if len(streams) != 1:
        raise StemArtifactError(f"{name} expected one source audio stream, got {len(streams)}")
    fmt = payload["format"]
    container = str(fmt["format_name"])
    if not set(container.split(",")) & {"aiff", "mov", "mp4", "m4a", "3gp", "3g2", "mj2"}:
        raise StemArtifactError(f"{name} unsupported quality container {container!r}")
    return streams[0], fmt


def _ffprobe_codec_quality(stream: dict, name: str) -> tuple[str, bool, int | None]:
    """Distinguish compressed/lossless codecs and require meaningful PCM precision."""
    codec = str(stream["codec_name"])
    lossless = codec == "alac" or codec.startswith("pcm_")
    if codec not in {"aac", "alac", "mp3"} and not codec.startswith("pcm_"):
        raise StemArtifactError(f"{name} unsupported quality codec {codec!r}")
    bits = int(stream.get("bits_per_raw_sample") or stream.get("bits_per_sample") or 0)
    if lossless and bits <= 0:
        raise StemArtifactError(f"{name} unknown lossless bit_depth")
    return codec, lossless, bits if lossless else None


def _ffprobe_quality(path: Path) -> AudioQuality:
    """Metadata-only probe for supported AIFF and ISO media source containers."""
    try:
        result = subprocess.run(
            [resolve_ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        payload = json.loads(result.stdout)
        stream, fmt = _ffprobe_source_stream(payload, path.name)
        container = str(fmt["format_name"])
        codec, lossless, bit_depth = _ffprobe_codec_quality(stream, path.name)
        return _quality(
            path,
            container=container,
            codec=codec,
            lossless=lossless,
            geometry=(int(stream["sample_rate"]), bit_depth, int(stream["channels"])),
            duration=float(stream.get("duration") or fmt["duration"]),
            bitrate=float(stream["bit_rate"]) / 1000 if stream.get("bit_rate") else None,
            mode="lossless" if lossless else "unknown",
        )
    except (StemMp4Error, subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as exc:
        raise StemArtifactError(f"cannot probe audio quality for {path.name}: {exc}") from exc


def read_audio_quality(path: Path) -> AudioQuality:
    """Probe actual magic and stream headers, without decoding audio."""
    try:
        with path.open("rb") as source:
            magic = source.read(12)
        if magic[:4] == b"fLaC":
            return _lossless_quality(path, "flac")
        if magic[:4] == b"RIFF" and magic[8:12] == b"WAVE":
            return _lossless_quality(path, "wav")
        if magic[:3] == b"ID3" or (len(magic) > 1 and magic[0] == 0xFF and magic[1] & 0xE0 == 0xE0):
            return _mp3_quality(path)
        return _ffprobe_quality(path)
    except OSError as exc:
        raise StemArtifactError(f"cannot read audio quality for {path.name}: {exc}") from exc
