#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "mir_eval==0.8.2",
#     "numpy==1.26.4",
# ]
# ///
"""Score our beat tracker against Raveform human beat and downbeat annotations.

Parent issue #4478 (BEATMAP). This arm mirrors `score_gtzan.py`: MIREX trim,
mir_eval F / CMLt / AMLt, fixture digest over every requested pair, and shard
provenance merge guards from `corpus_common`. It adds downbeat agreement
against Raveform bar-1 truth via `apps.analysis_bench.scorers.beatgrid`.

USAGE (PYTHONPATH must point at the repository root):

    PYTHONPATH=<repo root> uv run --script scripts/beatbench/score_raveform.py \\
        --pairs  <pairs.json: {key: [wav_path, beat_csv_path]}> \\
        --results out0.json [out1.json ...] \\
        --audio-root <root with audio and structures/beats/> \\
        --expect-fixtures-digest establish \\
        --out raveform-scores.json

See `private-path-redacted` for the corpus layout and licenses.
"""

from __future__ import annotations

import argparse
import json
import statistics as st
import sys
from pathlib import Path
from typing import Any

import numpy as np

from scripts.beatbench.gates import ESTABLISH_DIGEST, fixtures_digest_argument, refusals
from scripts.beatbench.raveform_corpus import (
    digest_inputs_for,
    fixtures_digest,
    load_annotation,
    load_results,
)

TRIM_S = 5.0
TOLERANCE_S = 0.07
F_MEASURE_AGREEMENT_BAND = 1e-3
RATIO_NOISE_FLOOR = 1e-6
RAVEFORM_KNOWN_UNANALYZABLE: frozenset[str] = frozenset()


def score_one(reference: list[float], estimate: list[float]) -> dict[str, Any] | None:
    """mir_eval beat scores for one clip plus signed offset summary."""
    import mir_eval

    ref = mir_eval.beat.trim_beats(np.array(sorted(reference), dtype=float), min_beat_time=TRIM_S)
    est = mir_eval.beat.trim_beats(np.array(sorted(estimate), dtype=float), min_beat_time=TRIM_S)
    if ref.size == 0:
        return None
    f = mir_eval.beat.f_measure(ref, est, f_measure_threshold=TOLERANCE_S)
    cmlc, cmlt, amlc, amlt = mir_eval.beat.continuity(ref, est)
    offsets_ms: list[float] = []
    if est.size and ref.size:
        for t in est:
            idx = int(np.argmin(np.abs(ref - t)))
            offsets_ms.append((t - ref[idx]) * 1000.0)
    return {
        "f_measure": float(f),
        "cmlc": float(cmlc),
        "cmlt": float(cmlt),
        "amlc": float(amlc),
        "amlt": float(amlt),
        "n_reference": int(ref.size),
        "n_estimate": int(est.size),
        "offset_median_ms": float(st.median(offsets_ms)) if offsets_ms else None,
        "offset_abs_p95_ms": (float(np.percentile(np.abs(offsets_ms), 95)) if offsets_ms else None),
    }


def our_scorer_figures(reference: list[float], estimate: list[float]) -> dict[str, float | None] | None:
    """This repo's F and continuity on the same trimmed inputs as mir_eval."""
    import mir_eval

    try:
        from apps.analysis_bench.scorers.beatgrid import score_continuity, score_positions
    except Exception:
        return None
    ref = mir_eval.beat.trim_beats(np.array(sorted(reference), dtype=float), min_beat_time=TRIM_S)
    est = mir_eval.beat.trim_beats(np.array(sorted(estimate), dtype=float), min_beat_time=TRIM_S)
    if ref.size == 0:
        return None
    positions = score_positions(list(ref), list(est), tolerance_s=TOLERANCE_S)
    cont = score_continuity(list(ref), list(est))
    return {
        "f_measure": float(positions.f_measure),
        "cmlt": None if cont.cmlt is None else float(cont.cmlt),
        "amlt": None if cont.amlt is None else float(cont.amlt),
    }


def downbeat_agreement(ref_downbeats: list[float], estimate_downbeats: list[float] | None) -> float | None:
    """Fraction of reference downbeats matched within tolerance."""
    try:
        from apps.analysis_bench.scorers.beatgrid import score_downbeats
    except Exception:
        return None
    scored = score_downbeats(ref_downbeats, estimate_downbeats, tolerance_s=TOLERANCE_S)
    return None if scored.agreement is None else float(scored.agreement)


def score_all(
    pairs: dict[str, Any],
    results: dict[str, dict[str, Any]],
    audio_root: str,
    digest_inputs: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Per-clip scores and unscorable lists."""
    per_clip: dict[str, Any] = {}
    unscorable: dict[str, list[str]] = {"no_result": [], "runner_error": [], "no_reference": []}
    for key, (wav, beats_path) in sorted(pairs.items()):
        full = str(Path(audio_root) / wav) if audio_root else wav
        annotation = Path(audio_root) / beats_path if audio_root else Path(beats_path)
        r = results.get(full) or results.get(wav)
        if r is None:
            unscorable["no_result"].append(key)
            continue
        if r.get("error"):
            unscorable["runner_error"].append(key)
            continue
        beats = r.get("beats") or []
        est_downbeats = r.get("downbeats")
        reference, ref_downbeats = load_annotation(annotation)
        scored = score_one(reference, beats)
        if scored is None:
            unscorable["no_reference"].append(key)
            continue
        our_figures = our_scorer_figures(reference, beats)
        scored["our_f_measure"] = None if our_figures is None else our_figures["f_measure"]
        scored["our_cmlt"] = None if our_figures is None else our_figures["cmlt"]
        scored["our_amlt"] = None if our_figures is None else our_figures["amlt"]
        scored["downbeat_agreement"] = downbeat_agreement(ref_downbeats, est_downbeats)
        scored["n_reference_downbeats"] = len(ref_downbeats)
        scored["annotation_sha256"] = digest_inputs[key]["annotation_sha256"]
        scored["decode_fingerprint"] = r.get("decode_fingerprint")
        scored["estimate_was_empty"] = not beats
        per_clip[key] = scored
    return per_clip, unscorable


def _percentiles(xs: list[float]) -> dict[str, float]:
    s = sorted(xs)
    return {
        "p05": s[int(0.05 * (len(s) - 1))],
        "p25": s[int(0.25 * (len(s) - 1))],
        "p50": s[int(0.50 * (len(s) - 1))],
        "p75": s[int(0.75 * (len(s) - 1))],
        "p95": s[int(0.95 * (len(s) - 1))],
    }


def _attach_our_scorer_summary(summary: dict[str, Any], per_clip: dict[str, Any]) -> None:
    ours = [c["our_f_measure"] for c in per_clip.values() if c["our_f_measure"] is not None]
    if ours:
        summary["our_scorer_f_mean"] = st.mean(ours)
        summary["our_scorer_n"] = len(ours)
        gaps = [abs(c["our_f_measure"] - c["f_measure"]) for c in per_clip.values() if c["our_f_measure"] is not None]
        summary["our_scorer_max_abs_gap_vs_mir_eval"] = max(gaps)
        summary["our_scorer_clips_disagreeing_over_1e_3"] = sum(1 for g in gaps if g > F_MEASURE_AGREEMENT_BAND)
        for name in ("cmlt", "amlt"):
            paired = [(c[f"our_{name}"], c[name]) for c in per_clip.values() if c.get(f"our_{name}") is not None]
            summary[f"our_{name}_n_comparable"] = len(paired)
            summary[f"our_{name}_n_declined"] = len(per_clip) - len(paired)
            if not paired:
                summary[f"our_{name}_note"] = "UNMEASURED: no clip produced a comparable value on both sides."
                continue
            deltas = [mine - theirs for mine, theirs in paired]
            summary[f"our_{name}_mean"] = st.mean(m for m, _ in paired)
            summary[f"mir_eval_{name}_mean_same_clips"] = st.mean(t for _, t in paired)
            summary[f"our_{name}_max_abs_gap_vs_mir_eval"] = max(abs(d) for d in deltas)
            summary[f"our_{name}_clips_disagreeing_over_1e_6"] = sum(1 for d in deltas if abs(d) > RATIO_NOISE_FLOOR)
    else:
        summary["our_scorer_f_mean"] = None
        summary["our_scorer_note"] = (
            "UNMEASURED: apps.analysis_bench was not importable in this "
            "environment, so the scorer cross-check did not run."
        )


def _report(
    args: argparse.Namespace,
    summary: dict[str, Any],
    per_clip: dict[str, Any],
    unscorable: dict[str, list[str]],
    digest: str,
) -> int:
    print(
        f"[raveform] scored {len(per_clip)} clips "
        f"({summary['n_scored_with_empty_estimate']} empty estimate); "
        f"unscorable {summary['unscorable_by_reason']}"
    )
    print(f"[raveform] fixtures digest {digest}")
    print(
        f"[raveform] mir_eval F={summary['f_measure_mean']:.4f} "
        f"CMLt={summary['cmlt_mean']:.4f} AMLt={summary['amlt_mean']:.4f}"
    )
    if summary.get("downbeat_agreement_mean") is not None:
        print(f"[raveform] downbeat agreement={summary['downbeat_agreement_mean']:.4f}")
    else:
        print("[raveform] downbeat agreement=UNMEASURED")
    median_offset = summary["offset_vs_human_median_ms"]
    offset_text = (
        "UNMEASURED (no clip produced a beat to offset)" if median_offset is None else f"{median_offset:+.1f} ms"
    )
    print(f"[raveform] offset vs HUMAN beats: median {offset_text}")
    print(f"[raveform] global shift (median offset) recorded in summary")
    print(f"[raveform] -> {args.out}")

    problems = refusals(summary, unscorable, known_unanalyzable=RAVEFORM_KNOWN_UNANALYZABLE)
    if problems:
        for problem in problems:
            print(f"[raveform] FAIL {problem}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    import mir_eval

    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", required=True, help="JSON {key: [wav, beat_csv]}")
    ap.add_argument("--results", nargs="+", required=True, help="runner output JSON(s)")
    ap.add_argument("--audio-root", default="", help="prefix joined to paths in --pairs")
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--expect-fixtures-digest",
        required=True,
        type=fixtures_digest_argument,
        help=f"fixtures digest or {ESTABLISH_DIGEST!r} for a first round",
    )
    args = ap.parse_args()

    pairs = json.loads(Path(args.pairs).read_text())
    results, provenance = load_results([Path(p) for p in args.results])
    digest_inputs = digest_inputs_for(pairs, results, args.audio_root)
    per_clip, unscorable = score_all(pairs, results, args.audio_root, digest_inputs)
    if not per_clip:
        print("[raveform] nothing scored: no clip had both a result and a reference", file=sys.stderr)
        return 1

    digest = fixtures_digest(digest_inputs)
    if args.expect_fixtures_digest == ESTABLISH_DIGEST:
        print(
            f"[raveform] establishing fixtures digest {digest}. Pass it as "
            "--expect-fixtures-digest on every later round over this corpus."
        )
    elif args.expect_fixtures_digest != digest:
        print(
            f"[raveform] FIXTURE MISMATCH: scored fixtures hash to {digest}, expected {args.expect_fixtures_digest}.",
            file=sys.stderr,
        )
        return 3

    f_vals = [c["f_measure"] for c in per_clip.values()]
    cmlt = [c["cmlt"] for c in per_clip.values()]
    amlt = [c["amlt"] for c in per_clip.values()]
    offsets = [c["offset_median_ms"] for c in per_clip.values() if c["offset_median_ms"] is not None]
    db_agree = [c["downbeat_agreement"] for c in per_clip.values() if c["downbeat_agreement"] is not None]

    summary: dict[str, Any] = {
        "n_scored": len(per_clip),
        "n_unscored": sum(len(v) for v in unscorable.values()),
        "unscorable_by_reason": {k: len(v) for k, v in unscorable.items()},
        "n_scored_with_empty_estimate": sum(1 for c in per_clip.values() if c.get("estimate_was_empty")),
        "fixtures_digest": digest,
        "analyzer_provenance": provenance,
        "trim_s": TRIM_S,
        "tolerance_s": TOLERANCE_S,
        "mir_eval_version": getattr(mir_eval, "__version__", "unknown"),
        "f_measure_mean": st.mean(f_vals),
        "f_measure_percentiles": _percentiles(f_vals),
        "cmlt_mean": st.mean(cmlt),
        "amlt_mean": st.mean(amlt),
        "downbeat_agreement_mean": st.mean(db_agree) if db_agree else None,
        "offset_vs_human_median_ms": st.median(offsets) if offsets else None,
        "offset_vs_human_mean_ms": st.mean(offsets) if offsets else None,
        "offset_vs_human_percentiles_ms": _percentiles(offsets) if offsets else None,
        "global_shift_ms": st.median(offsets) if offsets else None,
    }
    _attach_our_scorer_summary(summary, per_clip)

    Path(args.out).write_text(
        json.dumps(
            {"schema": 2, "corpus": "raveform", "summary": summary, "clips": per_clip, "unscorable": unscorable},
            indent=1,
        )
    )
    return _report(args, summary, per_clip, unscorable, digest)


if __name__ == "__main__":
    raise SystemExit(main())
