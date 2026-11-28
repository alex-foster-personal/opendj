"""WAV/FLAC IO for calibration clips (PCM16 bit-exact)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from scripts.bench.tryer_calibration.build_manifest_config import (
    AnchorError,
    ClipError,
    PCM16_MAX,
    PCM16_SCALE,
)


def _riff_chunks(raw: bytes) -> dict[bytes, bytes]:
    """Top-level RIFF chunks by id (the first of each)."""
    chunks: dict[bytes, bytes] = {}
    pos = 12
    while pos + 8 <= len(raw):
        chunk, size = raw[pos : pos + 4], int.from_bytes(raw[pos + 4 : pos + 8], "little")
        chunks.setdefault(chunk, raw[pos + 8 : pos + 8 + size])
        pos += 8 + size + (size & 1)
    return chunks


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    raw = path.read_bytes()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise AnchorError(f"{path} is not a RIFF/WAVE file")
    chunks = _riff_chunks(raw)
    fmt, data = chunks.get(b"fmt "), chunks.get(b"data")
    if fmt is None or data is None:
        raise AnchorError(f"{path}: missing fmt or data chunk")
    tag, channels, rate = (
        int.from_bytes(fmt[0:2], "little"),
        int.from_bytes(fmt[2:4], "little"),
        int.from_bytes(fmt[4:8], "little"),
    )
    bits = int.from_bytes(fmt[14:16], "little")
    if tag == 0xFFFE:
        tag = int.from_bytes(fmt[24:26], "little")
    if tag == 3 and bits == 32:
        samples = np.frombuffer(data, dtype="<f4").astype(np.float64)
    elif tag == 1 and bits == 16:
        samples = np.frombuffer(data, dtype="<i2").astype(np.float64) / 32768.0
    else:
        raise AnchorError(f"{path}: unsupported wav format tag={tag} bits={bits}")
    return samples.reshape(-1, channels), rate


def write_wav_pcm16(path: Path, samples: np.ndarray, rate: int) -> None:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).round().astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(samples.shape[1])
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def trim(samples: np.ndarray, rate: int, window: tuple[float, float]) -> np.ndarray:
    return samples[round(window[0] * rate) : round(window[1] * rate)]


def read_wav_pcm16(path: Path) -> tuple[np.ndarray, int]:
    """A render's samples as int16, refusing anything that is not 16-bit PCM (no silent requantization)."""
    raw = path.read_bytes()
    samples, rate = read_wav(path)
    fmt = raw.find(b"fmt ")
    tag, bits = int.from_bytes(raw[fmt + 8 : fmt + 10], "little"), int.from_bytes(raw[fmt + 22 : fmt + 24], "little")
    if (tag, bits) != (1, 16):
        raise ClipError(
            f"{path}: render is format tag {tag}, {bits} bits; clips copy only 16-bit PCM renders bit-exactly"
        )
    return np.round(samples * PCM16_SCALE).astype(np.int16), rate


def write_flac_pcm16(path: Path, samples: np.ndarray, rate: int) -> None:
    """Lossless 16-bit FLAC of int16 samples: the file decodes to exactly these samples."""
    import soundfile  # the 'analysis' extra; try_pair already requires it

    if samples.dtype != np.int16:
        raise ClipError(f"{path}: refusing {samples.dtype} samples; clips are written from int16 only")
    soundfile.write(str(path), samples, rate, subtype="PCM_16", format="FLAC")
