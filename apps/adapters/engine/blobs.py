"""Pure decoders for Engine DJ v2 Track blobs, without database access.

Layouts: libdjinterop's src/djinterop/engine/v2/{quick_cues,loops,beat_data}_blob.cpp
at https://github.com/xsco/libdjinterop. Quick cues and beat data use qCompress;
loops are raw little-endian records. Complete known payloads may have opaque
extension bytes. Malformed known fields always fail the whole decode.
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from typing import Literal


class EngineBlobError(ValueError):
    """An Engine DJ blob cannot be read completely or contains invalid values."""


@dataclass(frozen=True)
class EngineQuickCue:
    index: int
    position_ms: float
    color_rgb: int
    name: str


@dataclass(frozen=True)
class EngineLoop:
    index: int
    start_ms: float
    length_ms: float
    color_rgb: int
    name: str


@dataclass(frozen=True)
class EngineBeatMarker:
    position_ms: float
    beat_number: int
    beats_until_next: int
    bpm: float | None


def _finite(value: float, field: str) -> float:
    if not math.isfinite(value):
        raise EngineBlobError(f"{field} must be finite")
    return value


def _sample_rate(value: float) -> float:
    if _finite(value, "sample rate") <= 0:
        raise EngineBlobError("sample rate must be positive")
    return value


def _milliseconds(samples: float, sample_rate: float) -> float:
    return _finite(samples * 1000.0 / sample_rate, "millisecond position or length")


class _Reader:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.offset = 0

    @property
    def remaining(self) -> int:
        return len(self.payload) - self.offset

    def take(self, size: int, field: str) -> bytes:
        if size > self.remaining:
            raise EngineBlobError(f"truncated {field}")
        start = self.offset
        self.offset += size
        return self.payload[start : self.offset]

    def integer(self, size: int, order: Literal["big", "little"], field: str) -> int:
        return int.from_bytes(self.take(size, field), order, signed=True)

    def byte(self, field: str) -> int:
        return self.take(1, field)[0]

    def double(self, order: Literal[">", "<"], field: str) -> float:
        return _finite(struct.unpack(f"{order}d", self.take(8, field))[0], field)

    def label(self) -> str:
        raw = self.take(self.byte("label length"), "label")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EngineBlobError("label is not UTF-8") from exc

    def color(self) -> int:
        # Stored as alpha/red/green/blue; callers use packed RGB only.
        return int.from_bytes(self.take(4, "colour")[1:], "big")

    def count(self, order: Literal["big", "little"], maximum: int, field: str) -> int:
        count = self.integer(8, order, field)
        if not 0 <= count <= maximum:
            raise EngineBlobError(f"invalid {field}: {count}")
        return count


def inflate_qcompress(blob: bytes) -> bytes:
    """Inflate one complete zlib stream with its four-byte big-endian size."""
    if len(blob) < 4:
        raise EngineBlobError("truncated qCompress length")
    declared = int.from_bytes(blob[:4], "big")
    stream = zlib.decompressobj()
    try:
        # One extra byte detects a false small size without unbounded inflation.
        payload = stream.decompress(blob[4:], declared + 1)
    except zlib.error as exc:
        raise EngineBlobError("qCompress inflate failed") from exc
    if len(payload) != declared:
        raise EngineBlobError("qCompress declared length differs from inflated size")
    if not stream.eof:
        raise EngineBlobError("incomplete qCompress stream")
    if stream.unused_data or stream.unconsumed_tail:
        raise EngineBlobError("extra data outside qCompress stream")
    return payload


def _pad_position(samples: float) -> float:
    if samples < 0 and samples != -1:
        raise EngineBlobError("pad position must be non-negative or unset (-1)")
    return samples


def decode_quick_cues(blob: bytes, sample_rate: float) -> tuple[EngineQuickCue, ...]:
    """Read set hot pads, retaining original zero-based slots and RGB colours."""
    sample_rate = _sample_rate(sample_rate)
    reader = _Reader(inflate_qcompress(blob))
    count = reader.count("big", 8, "quick-cue count")
    cues = []
    for index in range(count):
        name = reader.label()
        position = _pad_position(reader.double(">", "quick-cue position"))
        color = reader.color()
        if position != -1:
            cues.append(EngineQuickCue(index, _milliseconds(position, sample_rate), color, name))
    # Main cues are required trailer fields, not hot pads.
    reader.double(">", "adjusted main cue")
    reader.byte("main-cue adjusted flag")
    reader.double(">", "default main cue")
    return tuple(cues)


def decode_loops(blob: bytes, sample_rate: float) -> tuple[EngineLoop, ...]:
    """Read raw (uncompressed) loops with both endpoints set; omit half-set pads."""
    sample_rate = _sample_rate(sample_rate)
    reader = _Reader(blob)
    count = reader.count("little", 8, "loop count")
    loops = []
    for index in range(count):
        name = reader.label()
        start = _pad_position(reader.double("<", "loop start"))
        end = _pad_position(reader.double("<", "loop end"))
        start_set = reader.byte("loop start-set flag")
        end_set = reader.byte("loop end-set flag")
        color = reader.color()
        if not (start_set and end_set) or start == -1 or end == -1:
            continue
        if end <= start:
            raise EngineBlobError("set loop end must exceed start")
        loops.append(
            EngineLoop(
                index,
                _milliseconds(start, sample_rate),
                _milliseconds(end - start, sample_rate),
                color,
                name,
            )
        )
    return tuple(loops)


def _grid(reader: _Reader) -> list[tuple[float, int, int]]:
    count = reader.count("big", max(0, (reader.remaining - 8) // 24), "beat-grid count")
    markers = []
    for _ in range(count):
        offset = reader.double("<", "beat-grid position")
        beat = reader.integer(8, "little", "beat number")
        beats_until_next = reader.integer(4, "little", "beats until next marker")
        reader.integer(4, "little", "unknown beat-grid value")
        markers.append((offset, beat, beats_until_next))
    return markers


def decode_beat_data(blob: bytes) -> tuple[EngineBeatMarker, ...]:
    """Prefer adjusted markers, otherwise default; the terminal BPM is unknown.

    BPM uses the outgoing beat count and distance to the next marker. Preserve
    preroll offsets and beat numbers; do not extrapolate beyond the final marker.
    Both grids must be structurally complete, including the unselected grid.
    """
    reader = _Reader(inflate_qcompress(blob))
    sample_rate = _sample_rate(reader.double(">", "sample rate"))
    if reader.double(">", "track sample count") < 0:
        raise EngineBlobError("track sample count must be non-negative")
    reader.byte("beat-grid set flag")
    default, adjusted = _grid(reader), _grid(reader)
    grid = adjusted or default
    markers = []
    for index, (offset, beat, beats_until_next) in enumerate(grid):
        bpm = None
        if index + 1 < len(grid):
            distance = _finite(grid[index + 1][0] - offset, "beat-grid distance")
            if distance <= 0 or beats_until_next <= 0:
                raise EngineBlobError("beat-grid distance and outgoing beat count must be positive")
            bpm = _finite(60.0 * sample_rate * beats_until_next / distance, "beat-grid BPM")
        markers.append(EngineBeatMarker(_milliseconds(offset, sample_rate), beat, beats_until_next, bpm))
    return tuple(markers)
