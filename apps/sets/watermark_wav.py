"""RIFF INFO watermark for WAV set segments (pure stdlib; SET-01 personal-review-only mark).

SET-11 writes WAV segments, and `watermark.py` only knows ID3 on MP3. This stamps the same privacy
note as an `ICMT` comment inside a `LIST`/`INFO` chunk: an existing INFO list keeps its other
entries and has its `ICMT` replaced, otherwise one INFO list is appended after the last chunk.
No other chunk's bytes move or change, so the `data` chunk stays byte-identical, and stamping twice
leaves the file as the first stamp left it.

Spec reference: Microsoft/IBM RIFF (1991), the LIST/INFO chunk and its ICMT subchunk.
"""

from __future__ import annotations

import os
import struct
import tempfile
from pathlib import Path

from apps.sets.watermark import PRIVACY_NOTE_DEFAULT

_HEADER = struct.Struct("<4sI")


def _chunks(blob: bytes, start: int, end: int, what: str) -> list[tuple[bytes, bytes]]:
    """(id, payload) for each chunk in blob[start:end]; ValueError when a chunk runs past `end`."""
    found: list[tuple[bytes, bytes]] = []
    offset = start
    while offset < end:
        if offset + _HEADER.size > end:
            raise ValueError(f"{what}: truncated chunk header at byte {offset}")
        chunk_id, size = _HEADER.unpack_from(blob, offset)
        body = offset + _HEADER.size
        if body + size > end:
            raise ValueError(f"{what}: chunk {chunk_id!r} at byte {offset} runs past the end")
        found.append((chunk_id, blob[body : body + size]))
        offset = body + size + (size & 1)
    return found


def _chunk(chunk_id: bytes, payload: bytes) -> bytes:
    return _HEADER.pack(chunk_id, len(payload)) + payload + (b"\x00" if len(payload) & 1 else b"")


def _parse(path: Path) -> list[tuple[bytes, bytes]]:
    blob = path.read_bytes()
    if len(blob) < 12 or blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        raise ValueError(f"{path} is not a RIFF WAVE file")
    (riff_size,) = struct.unpack_from("<I", blob, 4)
    if 8 + riff_size > len(blob):
        raise ValueError(f"{path}: RIFF size {riff_size} runs past the end of the file")
    return _chunks(blob, 12, 8 + riff_size, str(path))


def _is_info(chunk_id: bytes, payload: bytes) -> bool:
    return chunk_id == b"LIST" and payload[:4] == b"INFO"


def read_wav_comment(path: Path) -> str | None:
    """The `ICMT` text of the file's INFO list, or None when it has none."""
    path = Path(path)
    for chunk_id, payload in _parse(path):
        if not _is_info(chunk_id, payload):
            continue
        for sub_id, text in _chunks(payload, 4, len(payload), f"{path} INFO list"):
            if sub_id == b"ICMT":
                return text.rstrip(b"\x00").decode("utf-8")
    return None


def stamp_wav(path: Path, *, privacy_note: str = PRIVACY_NOTE_DEFAULT) -> Path:
    """Write `privacy_note` as the WAV's one `ICMT`, in place; ValueError leaves a non-WAV untouched."""
    path = Path(path)
    chunks = _parse(path)
    icmt = _chunk(b"ICMT", privacy_note.encode("utf-8") + b"\x00")
    out: list[bytes] = []
    stamped = False
    for chunk_id, payload in chunks:
        if _is_info(chunk_id, payload):
            kept = b"".join(
                _chunk(sub_id, text)
                for sub_id, text in _chunks(payload, 4, len(payload), f"{path} INFO list")
                if sub_id != b"ICMT"
            )
            # The first INFO list carries the one ICMT; a later one keeps only its other entries.
            if not stamped:
                out.append(_chunk(b"LIST", b"INFO" + kept + icmt))
                stamped = True
            elif kept:
                out.append(_chunk(b"LIST", b"INFO" + kept))
            continue
        out.append(_chunk(chunk_id, payload))
    if not stamped:
        out.append(_chunk(b"LIST", b"INFO" + icmt))
    body = b"WAVE" + b"".join(out)
    blob = _HEADER.pack(b"RIFF", len(body)) + body
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(blob)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path
