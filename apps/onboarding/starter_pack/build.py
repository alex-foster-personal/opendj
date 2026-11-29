"""Producer side: build a starter pack from a folder of tracks (ONBOARD-17120).

    python -m apps.onboarding.starter_pack build \\
        --tracks DIR --licence licence.json --out OUT_DIR [--backend NAME ...] [--scratch DIR] [--no-analyse]

``licence.json`` names the pack and gives every audio file in ``--tracks`` its
title, artist, licence, licence URL, source URL and attribution line. A file
with no entry (or an entry with no file) refuses the build: an unlicensed
track never ships.

Analysis is the FULL pipeline the library runs on a new track: the scratch
data dir gets a real folder ingest, then ``apps.analysis.run`` once per
backend (the first-import lanes by default: loudness, beatgrid, key,
waveform), then every stored record is exported. ``--scratch DIR`` keeps that
data dir; a rebuild against it re-runs analysis only for missing rows
(``apps.analysis.run`` is only-missing by default), which is what makes a
rebuild byte-identical: the output depends only on the audio, the licence
file and the stored records, never on the clock. ``--no-analyse`` exports what
the scratch dir already holds and fails if any track has nothing stored.

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 the same inputs build a byte-identical pack.
    [if] two builds from one analysed data dir differ in any byte [then ⛔️]
  ✔︎ ✅ 🎯 a track with no licence entry refuses the build.
    [if] build succeeds with an audio file missing from licence.json [then ⛔️]

-Claude
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from apps.onboarding.contract import AUDIO_SUFFIXES
from apps.onboarding.starter_pack import library
from apps.onboarding.starter_pack.manifest import (
    ATTRIBUTION_NAME,
    MANIFEST_NAME,
    SCHEMA,
    StarterPackError,
    canonical_json,
    parse_manifest,
    sha256_file,
)

#: The lanes a first import fills (apps.analysis.lane_enums.DEFAULT_FIRST_IMPORT_LANES).
DEFAULT_BACKENDS: tuple[str, ...] = (
    "own_loudness.backfill",
    "own_beatgrid.backfill",
    "own_key.backfill",
    "own_waveform.backfill",
)
_TRACK_FIELDS = ("title", "artist", "licence", "licence_url", "source_url", "attribution")


def _load_licence(path: Path, audio_names: list[str]) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    pack = raw.get("pack")
    tracks = raw.get("tracks")
    if not isinstance(pack, dict) or not isinstance(tracks, dict):
        raise StarterPackError("licence_invalid", f"{path}: needs a 'pack' object and a 'tracks' object")
    for key in ("id", "name", "version", "description"):
        if not isinstance(pack.get(key), str) or not pack[key].strip():
            raise StarterPackError("licence_invalid", f"{path}: pack.{key} must be a non-empty string")
    missing = sorted(set(audio_names) - set(tracks))
    extra = sorted(set(tracks) - set(audio_names))
    if missing or extra:
        raise StarterPackError(
            "licence_invalid", f"{path}: audio without a licence entry {missing}; entries without audio {extra}"
        )
    for name, entry in tracks.items():
        for key in _TRACK_FIELDS:
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise StarterPackError("licence_invalid", f"{path}: tracks[{name!r}].{key} must be a non-empty string")
    return raw


def _track_id(name: str) -> str:
    stem = Path(name).stem.lower()
    return "".join(c if c.isalnum() else "-" for c in stem).strip("-")


def _analyse(scratch: Path, pairs: list[tuple[str, str]], backends: tuple[str, ...]) -> None:
    pairs_json = scratch / "pairs.json"
    pairs_json.write_text(json.dumps([list(p) for p in pairs]), encoding="utf-8")
    env = {**os.environ, "MDT_DATA_DIR": str(scratch)}
    for backend in backends:
        argv = [sys.executable, "-m", "apps.analysis.run", "--backend", backend, "--pairs-json", str(pairs_json)]
        result = subprocess.run(argv, env=env, check=False)
        if result.returncode != 0:
            raise StarterPackError("analysis_failed", f"{' '.join(argv)} exited {result.returncode}")


def _attribution_text(pack: dict[str, Any], entries: list[dict[str, Any]]) -> str:
    lines = [f"{pack['name']} (version {pack['version']})", "", pack["description"], ""]
    for entry in entries:
        lines += [
            f"{entry['artist']} - {entry['title']}",
            f"  {entry['attribution']}",
            f"  Licence: {entry['licence']} <{entry['licence_url']}>",
            f"  Source: {entry['source_url']}",
            "",
        ]
    return "\n".join(lines)


def _file_entry(root: Path, rel: str) -> dict[str, Any]:
    path = root / rel
    return {"path": rel, "sha256": sha256_file(path), "size": path.stat().st_size}


def build_pack(
    *,
    tracks_dir: Path,
    licence_path: Path,
    out_dir: Path,
    backends: tuple[str, ...] = DEFAULT_BACKENDS,
    scratch: Path | None = None,
    analyse: bool = True,
) -> Path:
    """Write the pack into ``out_dir`` (which must be empty or absent). Returns the manifest path."""
    audio = sorted(p for p in tracks_dir.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES)
    if not audio:
        raise StarterPackError("no_tracks", f"{tracks_dir} has no audio files")
    licence = _load_licence(licence_path, [p.name for p in audio])
    if out_dir.exists() and any(out_dir.iterdir()):
        raise StarterPackError("out_not_empty", f"{out_dir} is not empty; builds write into a fresh directory")
    (out_dir / "audio").mkdir(parents=True, exist_ok=True)
    (out_dir / "analysis").mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="opendj-starter-pack-") as tmp:
        scratch = scratch if scratch is not None else Path(tmp)
        staged = scratch / "starter-pack-audio"
        staged.mkdir(parents=True, exist_ok=True)
        for src in audio:
            if not (staged / src.name).exists():
                shutil.copy2(src, staged / src.name)
        staged_paths = [staged / p.name for p in audio]
        mapping = library.ingest_audio(scratch, staged_paths, actor="starter-pack-build")
        if analyse:
            _analyse(scratch, [(mapping[p], str(p)) for p in staged_paths], backends)

        tracks: list[dict[str, Any]] = []
        for src, staged_path in zip(audio, staged_paths, strict=True):
            track_id = _track_id(src.name)
            shutil.copyfile(src, out_dir / "audio" / src.name)
            analysis_rel = f"analysis/{track_id}.json"
            exported = library.export_analysis(scratch, mapping[staged_path])
            (out_dir / analysis_rel).write_text(canonical_json(exported), encoding="utf-8")
            entry = licence["tracks"][src.name]
            tracks.append(
                {
                    "id": track_id,
                    **{key: entry[key] for key in _TRACK_FIELDS},
                    "audio": _file_entry(out_dir, f"audio/{src.name}"),
                    "analysis": _file_entry(out_dir, analysis_rel),
                }
            )
            stored_backends = sorted({r["backend"] for r in exported["records"]})
            print(f"[OK] {src.name}: {len(exported['records'])} analysis records ({', '.join(stored_backends)})")

    pack = licence["pack"]
    (out_dir / ATTRIBUTION_NAME).write_text(
        _attribution_text(pack, [licence["tracks"][p.name] for p in audio]), encoding="utf-8"
    )
    manifest = {
        "schema": SCHEMA,
        **{key: pack[key] for key in ("id", "name", "version", "description")},
        "attribution": _file_entry(out_dir, ATTRIBUTION_NAME),
        "analysis_backends": list(backends),
        "tracks": tracks,
    }
    parse_manifest(manifest)  # the builder never writes a manifest the installer would refuse
    manifest_path = out_dir / MANIFEST_NAME
    manifest_path.write_text(canonical_json(manifest), encoding="utf-8")
    return manifest_path


__all__ = ["DEFAULT_BACKENDS", "build_pack"]
