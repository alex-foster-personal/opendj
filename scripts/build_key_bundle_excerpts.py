"""Decoded excerpt staging and manifest write for the key fixture bundle."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from apps.shared.hashing import sha256_audio_payload

from scripts.build_key_bundle_support import (
    BUILDER_VERSION,
    EXCERPT_S,
    GUARD_S,
    LANE,
    MIN_PEAK_DBFS,
    SAMPLE_RATE,
    START_FRACTION,
    BuildSpec,
    Denominators,
    PopulationRow,
    _macos_mik_side_counts,
)

_VOL_RE = re.compile(r"(mean|max)_volume:\s*(-?[\d.]+) dB")


def _probe_duration_s(path: Path) -> float | None:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=nk=1:nw=1",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        return None
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return None


def decode_excerpt(src: Path, out_path: Path, *, start_s: float, excerpt_s: float) -> dict[str, Any]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "info",
        "-ss",
        str(start_s),
        "-t",
        str(excerpt_s),
        "-i",
        str(src),
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-af",
        "volumedetect",
        "-f",
        "wav",
        "-y",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0:
        return {
            "ok": False,
            "reason": f"ffmpeg exit {proc.returncode}: {proc.stderr.strip()[-180:]}",
        }
    levels = {m.group(1): float(m.group(2)) for m in _VOL_RE.finditer(proc.stderr)}
    if "max" not in levels:
        return {"ok": False, "reason": "ffmpeg reported no volume statistics"}
    if levels["max"] < MIN_PEAK_DBFS:
        return {"ok": False, "reason": f"silent excerpt: peak {levels['max']:.1f} dBFS"}
    if not out_path.is_file() or out_path.stat().st_size < 1024:
        return {"ok": False, "reason": "ffmpeg wrote no usable wav"}
    return {
        "ok": True,
        "window_start_s": start_s,
        "excerpt_s": excerpt_s,
        "mean_volume_dbfs": levels.get("mean"),
        "max_volume_dbfs": levels["max"],
        "bytes": out_path.stat().st_size,
    }


def _excerpt_start(duration_s: float, excerpt_s: float) -> float:
    start = round(duration_s * START_FRACTION, 3)
    if start + excerpt_s > duration_s:
        start = round(max(0.0, (duration_s - excerpt_s) / 2.0), 3)
    return start


def _prepare_out(out: Path) -> Path:
    if out.exists():
        for meta in ("SHA256SUMS", "BUNDLE_ID"):
            (out / meta).unlink(missing_ok=True)
        wav_dir = out / "wav"
        if wav_dir.exists():
            shutil.rmtree(wav_dir)
    wav_dir = out / "wav"
    wav_dir.mkdir(parents=True, exist_ok=True)
    return wav_dir


def _stage_excerpt(
    row: PopulationRow,
    wav_dir: Path,
    spec: BuildSpec,
    den: Denominators,
) -> tuple[dict[str, Any], dict[str, str]] | None:
    excerpt_s = EXCERPT_S if row.duration_s >= EXCERPT_S else max(0.1, row.duration_s)
    if spec.allow_tiny and row.duration_s < EXCERPT_S:
        excerpt_s = max(0.1, row.duration_s)
    start = _excerpt_start(row.duration_s, excerpt_s)
    dest = wav_dir / f"{row.stable_id}.wav"
    decoded = decode_excerpt(row.src_path, dest, start_s=start, excerpt_s=excerpt_s)
    if not decoded["ok"]:
        reason = decoded["reason"]
        bucket = "silent" if "silent" in reason else "ffmpeg_fail"
        den.bump_drop(bucket)
        if dest.exists():
            dest.unlink()
        return None
    fixture = {
        "stable_id": row.stable_id,
        "wav": f"wav/{row.stable_id}.wav",
        "window_start_s": decoded["window_start_s"],
        "window_end_s": round(decoded["window_start_s"] + decoded["excerpt_s"], 3),
        "score_start_s": round(decoded["window_start_s"] + GUARD_S, 3),
        "score_end_s": round(decoded["window_start_s"] + decoded["excerpt_s"] - GUARD_S, 3),
        "excerpt_s": decoded["excerpt_s"],
        "source_duration_s": row.duration_s,
        "audio_payload_sha256": sha256_audio_payload(row.src_path),
        "rekordbox_scale_name": row.rb_scale_name,
        "mik_camelot": row.mik_camelot,
        "orig_path": row.orig_path,
        "rel": row.rel,
        "mik_tier": row.mik_tier,
        "peak_dbfs": decoded["max_volume_dbfs"],
    }
    truth = {"rekordbox": row.rb_scale_name, "mik_camelot": row.mik_camelot}
    return fixture, truth


def _write_staged(
    spec: BuildSpec,
    den: Denominators,
    fixtures: list[dict[str, Any]],
    truth: dict[str, dict[str, str]],
    sampled_flag: bool,
) -> dict[str, Any]:
    den.counts["n_fixtures"] = len(fixtures)
    if not fixtures:
        raise SystemExit(
            "[key-bundle] staged 0 fixtures after decode; refusing an empty bundle. "
            f"drops={den.drops} unmatched={den.unmatched}"
        )
    den.counts["mik_macos"] = _macos_mik_side_counts(spec.mik_macos)
    (spec.out / "key-truth.json").write_text(
        json.dumps({"schema": 1, "keys": truth}, indent=1),
        encoding="utf-8",
    )
    manifest = {
        "lane": LANE,
        "version": spec.version,
        "builder_version": BUILDER_VERSION,
        "paths_relative_to": "manifest",
        "stable_id": "rekordbox djmdContent.ID as string",
        "mik_truth_store": "windows",
        "excerpt_policy": {
            "excerpt_s": EXCERPT_S,
            "guard_s": GUARD_S,
            "start_fraction": START_FRACTION,
            "sample_rate": SAMPLE_RATE,
            "min_peak_dbfs": MIN_PEAK_DBFS,
            "why": (
                "identical decoded bytes for every candidate; portable bundle; "
                "S-KEY's inference window is 15 s so 60 s is 4x that; full-track "
                "WAVs of the 12 GB source would not be a bundle anyone pulls"
            ),
        },
        "reads": {
            "truth": "key-truth.json",
            "checksums": "SHA256SUMS",
            "scorer": "apps/analysis_bench/scorers/key_lane.py (version stamped in every artifact)",
        },
        "seed": spec.seed,
        "sample_size": spec.sample_size,
        "denominators": {**den.counts, "unmatched": den.unmatched, "drops": den.drops},
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "built_from": str(spec.out.resolve()),
        "fixtures": fixtures,
    }
    (spec.out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(
        f"[key-bundle] staged {spec.out}: {len(fixtures)} fixtures, "
        f"population {den.counts['population_present_rb_mik']}, "
        f"sampled={sampled_flag}",
        flush=True,
    )
    print(
        "[key-bundle] not sealed; run `python -m apps.analysis_bench fixtures seal "
        f"--lane key --version {spec.version} --dir {spec.out}`",
        flush=True,
    )
    return manifest
