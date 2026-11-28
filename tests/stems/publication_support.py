"""Disposable real CBR MP3 bundles for shared publication tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from apps.stems.stem_encode import encode_mp3
from tests.stems.recompress_support import FRAMES, PARTS, RATE, _noise, sf


def compliant_bundle(
    path: Path, *, source: Path | None = None, payload: str = "", stable_id: str | None = None
) -> Path:
    """Write actual CBR parts below a real source's quality and byte ceilings."""
    path.mkdir(parents=True, exist_ok=True)
    if source is None:
        source = path.parent / f"{path.name}-source.wav"
        sf.write(source, _noise(42), RATE, format="WAV", subtype="PCM_16")
    for entry in path.iterdir():
        if entry.is_file():
            entry.unlink()
    for index, part in enumerate(PARTS):
        encode_mp3(_noise(index), RATE, path / f"{part}.mp3", cbr_kbps=64)
    manifest = {
        "schema_version": 3,
        "stable_id": stable_id or path.name,
        "layout": "demucs4",
        "model": {"name": "test", "version": "1"},
        "codec": "mp3",
        "source": {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
        "files": {part: f"{part}.mp3" for part in PARTS},
        "audio": {"sample_rate": RATE, "channels": 2, "frame_count": FRAMES},
        "test_payload": payload,
    }
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8", newline="\n")
    return path
