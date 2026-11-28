"""Build the key-lane fixture bundle: decoded excerpts + rekordbox + MIK truth.

Homed in ``scripts/`` rather than ``apps/analysis_key/`` because it reads vendor
dbs and decodes audio. ``apps.analysis_key`` stays free of that.

This STAGES ``private-path-redacted/<version>/`` (wavs, ``key-truth.json``, a pre-seal
manifest). It does NOT seal: run

    python -m apps.analysis_bench fixtures seal --lane key --version v1 \\
        --dir private-path-redacted

afterward. Sealing twice would rewrite identity metadata.

Excerpt policy (stated in the manifest): 60 s excerpts starting at 25 percent
of the track, 2 s guard at each end of the scoring window, decoded once to
44.1 kHz mono WAV, silence assert peak >= -40 dBFS. A track too short for a
60 s excerpt is dropped into a named ``too_short`` bucket, not folded into
``present``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from apps.shared.paths import DATA_DIR

from scripts.build_key_bundle_excerpts import (
    _prepare_out,
    _stage_excerpt,
    _write_staged,
    decode_excerpt,
)
from scripts.build_key_bundle_join import (
    _count_rekordbox,
    _population_from_present,
    _present_from_rekordbox,
    _require_live_rekordbox,
    _sample_population,
)
from scripts.build_key_bundle_support import (
    BUILDER_VERSION,
    DEFAULT_SAMPLE_SIZE,
    DEFAULT_SEED,
    DEFAULT_VERSION,
    LANE,
    BuildSpec,
    CopyRow,
    Denominators,
    PopulationRow,
    _index_copy_manifest,
    _is_parseable_mik_key,
    _match_mik_to_copy,
    _refuse_tiny_rekordbox,
    _rel_from_windows_mik_file,
    load_copy_manifest,
    read_mik_windows,
)

__all__ = [
    "BUILDER_VERSION",
    "BuildSpec",
    "CopyRow",
    "DEFAULT_SAMPLE_SIZE",
    "DEFAULT_SEED",
    "DEFAULT_VERSION",
    "Denominators",
    "LANE",
    "PopulationRow",
    "build",
    "decode_excerpt",
    "load_copy_manifest",
    "main",
    "read_mik_windows",
    "_index_copy_manifest",
    "_match_mik_to_copy",
    "_rel_from_windows_mik_file",
]


def build(spec: BuildSpec) -> dict[str, Any]:
    _require_live_rekordbox(spec.rekordbox)
    den = Denominators()
    rb_counts = _count_rekordbox(spec.rekordbox)
    den.counts["djmd_content"] = rb_counts["djmd_content"]
    _refuse_tiny_rekordbox(
        spec.rekordbox,
        rb_counts["djmd_content"],
        allow_tiny=spec.allow_tiny,
    )

    copy_rows = load_copy_manifest(spec.copy_manifest)
    den.counts["copy_manifest_lines"] = len(copy_rows)
    by_orig, by_base, by_rel = _index_copy_manifest(copy_rows)
    audio_root = spec.audio_root
    audio_files = [p for p in audio_root.rglob("*") if p.is_file()] if audio_root.exists() else []
    den.counts["audio_root_files"] = len(audio_files)
    den.counts["audio_root"] = str(audio_root)

    present_by_rel = _present_from_rekordbox(spec, by_orig, den)
    mik_songs = read_mik_windows(spec.mik_windows)
    den.counts["mik_windows_song"] = len(mik_songs)
    den.counts["mik_windows_parseable_key"] = sum(1 for s in mik_songs if _is_parseable_mik_key(s.get("main_key")))
    mik_winners = _match_mik_to_copy(mik_songs, by_orig, by_base, by_rel, den)
    population = _population_from_present(spec, present_by_rel, mik_winners, den)
    sampled, sampled_flag = _sample_population(population, spec, den)

    wav_dir = _prepare_out(spec.out)
    fixtures: list[dict[str, Any]] = []
    truth: dict[str, dict[str, str]] = {}
    for row in sampled:
        staged = _stage_excerpt(row, wav_dir, spec, den)
        if staged is None:
            continue
        fixture, pair = staged
        fixtures.append(fixture)
        truth[row.stable_id] = pair
    return _write_staged(spec, den, fixtures, truth, sampled_flag)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.build_key_bundle")
    sub = parser.add_subparsers(dest="command", required=True)
    build_cmd = sub.add_parser("build", help="stage decoded excerpts + truth")
    build_cmd.add_argument("--version", default=DEFAULT_VERSION)
    build_cmd.add_argument("--rekordbox", required=True, type=Path)
    build_cmd.add_argument("--mik-windows", required=True, type=Path)
    build_cmd.add_argument("--mik-macos", type=Path, default=None)
    build_cmd.add_argument("--audio-root", required=True, type=Path)
    build_cmd.add_argument("--copy-manifest", required=True, type=Path)
    build_cmd.add_argument("--seed", type=int, default=DEFAULT_SEED)
    build_cmd.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    build_cmd.add_argument(
        "--out",
        type=Path,
        default=None,
        help="default private-path-redacted/<version>/",
    )
    build_cmd.add_argument(
        "--allow-tiny",
        action="store_true",
        help="permit <100 djmdContent rows / short wavs; tests only",
    )
    args = parser.parse_args(argv)
    out = args.out or (DATA_DIR / "bench" / LANE / args.version)
    build(
        BuildSpec(
            version=args.version,
            rekordbox=args.rekordbox,
            mik_windows=args.mik_windows,
            audio_root=args.audio_root,
            copy_manifest=args.copy_manifest,
            out=out,
            seed=args.seed,
            sample_size=args.sample_size,
            allow_tiny=args.allow_tiny,
            mik_macos=args.mik_macos,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
