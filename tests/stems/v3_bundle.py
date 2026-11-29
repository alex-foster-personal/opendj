"""Write a stem bundle that passes publication admission (schema v3, real source quality).

Since #16735 and #16909 (Tue 24 and Wed 25 Nov 2026) every new generation crosses
``apps.stems.publication_quality.admit_staged_bundle``: the manifest must be schema v3, its
``source.path`` must be a real audio file whose quality the parts may not exceed, and the
parts must be the policy MP3 the bytes prove. Fixtures that wrote WAV parts beside an invented
``/music/source.wav`` were refused (#17091 group 1). This writes real encoder output, so the
gate measures the same kind of bytes production hands it. Not a ``test_`` module; its users
mark themselves ``requires_audio_stack``.

-Claude
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from apps.stems.artifacts import read_mp3_metadata
from apps.stems.publication_quality import admit_staged_bundle
from apps.stems.stem_encode import encode_mp3
from tests.stems.stem_set_support import RATE

#: Part CBR rate; the source is encoded at the same rate, so no part exceeds it.
KBPS: int = 128


#: Default length: short, so bundles stay a few KB like the WAV fixtures they replace.
SECONDS: float = 0.2


def _noise(seed: int, seconds: float) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (0.3 * rng.uniform(-1.0, 1.0, size=(round(RATE * seconds), 2))).astype(np.float32)


def write_source(path: Path, *, seed: int = 0, seconds: float = SECONDS) -> Path:
    """A real 128 kbps MP3 source track the parts are judged against."""
    path.parent.mkdir(parents=True, exist_ok=True)
    encode_mp3(_noise(seed, seconds), RATE, path, cbr_kbps=KBPS)
    return path


def write_v3_bundle(
    bundle_dir: Path,
    stable_id: str,
    source: Path,
    *,
    parts: Sequence[str] = ("vocals", "instrumental"),
    layout: str = "roformer2",
    model: dict[str, str] | None = None,
    seed: int = 1,
    seconds: float = SECONDS,
    admitted: bool = True,
    audio: Mapping[str, np.ndarray] | None = None,
) -> Path:
    """Write ``bundle_dir`` as a schema v3 MP3 bundle of ``parts`` whose source is ``source``.

    ``audio`` gives a part's real signal (frames x 2 at ``RATE``) where its content matters;
    the other parts are noise of ``seconds``.
    """
    bundle_dir.mkdir(parents=True, exist_ok=True)
    frame_counts: set[int] = set()
    for index, part in enumerate(parts):
        path = bundle_dir / f"{part}.mp3"
        signal = audio[part] if audio and part in audio else _noise(seed * 10 + index, seconds)
        encode_mp3(signal, RATE, path, cbr_kbps=KBPS)
        frame_counts.add(read_mp3_metadata(path).frame_count)
    if len(frame_counts) != 1:
        raise AssertionError(f"encoded parts disagree on frame count: {sorted(frame_counts)}")
    manifest = {
        "schema_version": 3,
        "stable_id": stable_id,
        "layout": layout,
        "model": model or {"name": "roformer", "version": "1"},
        "codec": "mp3",
        "source": {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
        "audio": {"sample_rate": RATE, "frame_count": frame_counts.pop(), "channels": 2, "codec": "mp3"},
        "files": {part: f"{part}.mp3" for part in parts},
    }
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if admitted:
        # Stamp the quality evidence publication writes, so these bytes match what a pushed
        # bundle carries and a re-admission rewrites the manifest to the same bytes.
        admit_staged_bundle(bundle_dir, stable_id)
    return bundle_dir
