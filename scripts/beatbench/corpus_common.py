"""Digest and shard-merge guards shared by human-beat bench corpora.

GTZAN and Raveform scorers import this module from their corpus readers so
fixture identity and analyzer provenance are not forked. Nothing here imports
`mir_eval` or `numpy`, so the test venv can exercise the real merge and digest
paths.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from apps.shared.hashing import sha256_file_hex


def fixtures_digest(requested: dict[str, Any]) -> str:
    """One digest over every fixture byte the run ASKED FOR, scored or not."""
    parts = [
        f"{key}|{clip.get('annotation_sha256')}|{clip.get('decode_fingerprint')}|{clip.get('audio_sha256')}"
        for key, clip in sorted(requested.items())
    ]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def digest_inputs_for(
    pairs: dict[str, Any], results: dict[str, dict[str, Any]], audio_root: str
) -> dict[str, dict[str, Any]]:
    """What `fixtures_digest` hashes: one entry per REQUESTED pair."""
    inputs: dict[str, dict[str, Any]] = {}
    for key, (wav, annotation_path) in sorted(pairs.items()):
        full = str(Path(audio_root) / wav) if audio_root else wav
        annotation = Path(audio_root) / annotation_path if audio_root else Path(annotation_path)
        audio = Path(audio_root) / wav if audio_root else Path(wav)
        row = results.get(full) or results.get(wav)
        fingerprint = None if row is None else row.get("decode_fingerprint")
        inputs[key] = {
            "annotation_sha256": hashlib.sha256(annotation.read_bytes()).hexdigest(),
            "decode_fingerprint": fingerprint,
            "audio_sha256": sha256_file_hex(audio),
        }
    return inputs


PROVENANCE_KEYS = (
    "producer",
    "producer_version",
    "beat_this_version",
    "torch_version",
    "numpy_version",
    "torchaudio_version",
    "soundfile_version",
    "runner_sha256",
    "checkpoint",
    "model_sha256",
    "device",
    "gpu",
    "threshold",
    "fps",
)

NULLABLE_PROVENANCE_KEYS = frozenset({"gpu"})


def load_results(paths: list[Path]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Merge per-shard runner JSON, refusing to merge shards that disagree."""
    merged: dict[str, dict[str, Any]] = {}
    provenance: dict[str, Any] = {}
    source: dict[str, str] = {}
    provenance_source: Path | None = None
    for path in paths:
        payload = json.loads(path.read_text())
        absent = [key for key in PROVENANCE_KEYS if key not in payload]
        if absent:
            raise SystemExit(
                f"error: {path} is missing required analyzer provenance: "
                f"{', '.join(absent)}. A shard that does not say what produced "
                "it cannot be shown to have measured the same thing as its "
                "siblings, and defaulting the field to null would make every "
                "such shard compare equal to every other."
            )
        empty = [
            key
            for key in PROVENANCE_KEYS
            if key not in NULLABLE_PROVENANCE_KEYS and (payload[key] is None or payload[key] == "")
        ]
        if empty:
            raise SystemExit(
                f"error: {path} carries required analyzer provenance with no "
                f"value: {', '.join(empty)}. Presence was checked and value was "
                "not, which is the same defect one level down: "
                "`resolve_checkpoint_sha256` returns None when it cannot find "
                "the weights that were loaded, and a null agrees with every "
                "other null, so shards analyzed with UNKNOWN weights compared "
                "equal and merged (Codex P1 BLOCKING, PR #1660). The only key "
                f"whose null is meaningful is {sorted(NULLABLE_PROVENANCE_KEYS)}, "
                "where it says there was no accelerator."
            )
        shard = {key: payload[key] for key in PROVENANCE_KEYS}
        if not provenance:
            provenance = shard
            provenance_source = path
        elif shard != provenance:
            differing = {
                key: {str(provenance_source): provenance[key], str(path): shard[key]}
                for key in PROVENANCE_KEYS
                if shard[key] != provenance[key]
            }
            raise SystemExit(
                "error: shards disagree on analyzer provenance, so merging them "
                "would produce a hybrid benchmark:\n" + json.dumps(differing, indent=2)
            )
        results = payload.get("results", {})
        rows = results.items() if isinstance(results, dict) else ((r["audio"], r) for r in results)
        for key, row in rows:
            if key in merged:
                raise SystemExit(
                    f"error: {key!r} appears in both {source[key]} and {path}. "
                    "Shards must partition the corpus; an overlap means one clip "
                    "was analyzed twice and only one result would survive."
                )
            merged[key] = row
            source[key] = str(path)
    return merged, provenance
