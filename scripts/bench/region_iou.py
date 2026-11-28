#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = ["soundfile>=0.12", "numpy<2"]
# ///
"""Region-IoU audit: does the demucs config change the REGION LIST users see?

The shipped product is not separated audio, it is a list of vocal-presence
intervals (PreviewStrip bars). Every bench so far scored AUDIO (SI-SDR). This
script scores the REGIONS, reusing the production maths verbatim by importing
``scripts/vocal_region_worker`` (torch-free at module level) - the calibrated
thresholds (on 0.10 / off 0.05 / merge 1.5 s / min 1.0 s / hop 0.5 s) are NOT
re-derived here.

No new separation compute: every stem is already on disk. For a config the
vocal stem is the ladder rung, the mix denominator is the track mixture, which
is exactly what the live worker feeds ``ratio_envelope``.

Requirements (mini-PRD):
  ✔︎ ✅ region IoU per (config, track) against a truth region list
    [if] a rung file named in the ladder is absent [then ⛔️] raise, no skip
    [if] a config scores IoU 1.0 against itself [then] it is the reference and
      is labelled, never counted as evidence
  ✔︎ ✅ degenerate arms are MANDATORY, not optional
    [if] the raw mixture (do-nothing) matches truth as well as a real config
      [then] the metric is degenerate and the report must say so
    [if] the instrumental complement scores like the vocal stem [then] the
      metric cannot tell vocals from not-vocals - say so
  ✔︎ ✅ fail fast on shape/rate mismatch, never pad or truncate silently
    [if] stem and mixture differ in sample rate or frame count [then ⛔️]

Run: uv run scripts/bench/region_iou.py
Writes: scripts/bench/region_iou.json

-Claude
"""

from __future__ import annotations

import json
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "scripts"))

from vocal_region_worker import (  # noqa: E402  (path import, see docstring)
    HOP_S,
    ratio_envelope,
    regions_payload,
)

_BENCH = _REPO / "scripts" / "bench"
_OUT = _BENCH / "region_iou.json"

Span = tuple[float, float]


# ----- audio -> envelope (verbatim shape of worker._rms_envelope) ------------


def _read_mono(path: Path) -> tuple[np.ndarray, int]:
    if not path.is_file():
        raise FileNotFoundError(f"stem missing: {path}")
    data, sr = sf.read(str(path), dtype="float64", always_2d=True)
    return data.mean(axis=1), int(sr)


def _rms_envelope(mono: np.ndarray, sr: int, hop_s: float = HOP_S) -> list[float]:
    """Mean over channels then per-hop RMS over whole frames only - the same
    framing the worker applies to the resampled 44.1k tensor."""
    hop = int(sr * hop_s)
    n = len(mono) // hop
    if n == 0:
        raise ValueError(f"clip shorter than one {hop_s}s hop ({len(mono)} samples)")
    frames = mono[: n * hop].reshape(n, hop)
    return [float(v) for v in np.sqrt((frames**2).mean(axis=1))]


@dataclass
class Mix:
    """A track's mixture: the ratio denominator, read once and reused."""

    slug: str
    duration_s: float
    sr: int
    mono: np.ndarray
    env: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.env = _rms_envelope(self.mono, self.sr)


def _load_mix(path: Path, slug: str) -> Mix:
    mono, sr = _read_mono(path)
    return Mix(slug=slug, duration_s=len(mono) / sr, sr=sr, mono=mono)


def _regions_for_stem(stem_path: Path, mix: Mix) -> dict[str, Any]:
    """Production pipeline for one vocal stem against its mixture."""
    mono, sr = _read_mono(stem_path)
    if sr != mix.sr:
        raise ValueError(
            f"sample-rate mismatch: {stem_path.name} @ {sr} Hz vs mixture "
            f"{mix.slug} @ {mix.sr} Hz - refusing to compare"
        )
    if len(mono) != len(mix.mono):
        raise ValueError(
            f"frame-count mismatch: {stem_path.name} has {len(mono)} frames vs "
            f"mixture {mix.slug} {len(mix.mono)} - refusing to pad or truncate"
        )
    env = _rms_envelope(mono, sr)
    return regions_payload(ratio_envelope(env, mix.env, HOP_S), mix.duration_s)


def _regions_from_mono(mono: np.ndarray, mix: Mix) -> dict[str, Any]:
    """Same pipeline for an in-memory stem (degenerate arms)."""
    env = _rms_envelope(mono, mix.sr)
    return regions_payload(ratio_envelope(env, mix.env, HOP_S), mix.duration_s)


# ----- interval-set IoU ------------------------------------------------------


def _spans(payload: dict[str, Any]) -> list[Span]:
    return [(r["start_s"], r["end_s"]) for r in payload["regions"]]


def _total(spans: list[Span]) -> float:
    return sum(e - s for s, e in spans)


def _intersection(a: list[Span], b: list[Span]) -> float:
    """Total overlap in seconds. Spans from envelope_to_regions are already
    sorted and non-overlapping (merge pass guarantees it)."""
    total, i, j = 0.0, 0, 0
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if hi > lo:
            total += hi - lo
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return total


def _iou(a: list[Span], b: list[Span]) -> float:
    inter = _intersection(a, b)
    union = _total(a) + _total(b) - inter
    if union <= 0:
        raise ValueError("both region lists are empty - IoU undefined")
    return inter / union


def _score(pred: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    p, t = _spans(pred), _spans(truth)
    inter = _intersection(p, t)
    return {
        "iou": round(_iou(p, t), 4),
        "precision": round(inter / _total(p), 4) if _total(p) else 0.0,
        "recall": round(inter / _total(t), 4) if _total(t) else 0.0,
        "coverage_pct": pred["coverage_pct"],
        "n_regions": len(pred["regions"]),
    }


# ----- track assembly --------------------------------------------------------


@dataclass
class Track:
    slug: str
    kind: str  # "truth" | "pseudo"
    mix: Mix
    truth_stem: Path | None
    truth_label: str
    rungs: dict[str, Path]
    insts: dict[str, Path]


def _musdb_tracks() -> list[Track]:
    """clips-musdb/: 2 MUSDB tracks with a TRUE vocal stem and 10 rungs."""
    manifest = json.loads((_BENCH / "ladder_musdb.json").read_text())
    ids = [c["id"] for c in manifest["clips"]]
    tracks: list[Track] = []
    for slug in ("al-james-schoolboy-facination", "zeno-signs"):
        d = _BENCH / "clips-musdb"
        tracks.append(
            Track(
                slug=slug,
                kind="truth",
                mix=_load_mix(d / f"{slug}-mixture.flac", slug),
                truth_stem=d / f"{slug}-truth-vocals.flac",
                truth_label="MUSDB true vocal stem",
                rungs={i: d / f"{slug}-{i}.flac" for i in ids},
                insts={i: d / f"{slug}-{i}.inst.flac" for i in ids},
            )
        )
    return tracks


_RESCALE_PEAK = 0.99  # run_shootout_cuda._write_flac pins hot files to this
_RESCALE_TOL = 5e-5  # 16-bit quantisation of that pinned peak


def _bears_rescale_signature(path: Path) -> bool:
    """True when a clip was peak-normalised on write.

    ``run_shootout_cuda._write_flac`` rescales any file peaking above 0.99 down
    to exactly 0.99, PER FILE. Its docstring argues this "cannot move a score"
    because SI-SDR is scale invariant - true for SI-SDR, false here. The region
    maths thresholds a vocals/mix RATIO, so an independent gain on the vocal
    stem shifts that ratio straight through the calibrated 0.10/0.05 gates.
    Any track whose stems bear this signature cannot be scored honestly.
    """
    data, _ = sf.read(str(path), dtype="float64", always_2d=True)
    return abs(float(np.abs(data).max()) - _RESCALE_PEAK) < _RESCALE_TOL


def _rescale_audit(paths: list[Path]) -> list[str]:
    return [p.name for p in paths if _bears_rescale_signature(p)]


def _kamili_exclusion() -> dict[str, Any]:
    """clips/ (the Kamili ladder) is EXCLUDED, and the exclusion is evidence.

    It has no mixture and no true stem on disk. The mixture is in principle
    reconstructable (instrumental = mixture - vocals, so rung + inst == mix),
    but every rung and complement was peak-normalised independently, so the
    reconstruction is config-dependent and the ratio is not recoverable.
    Reporting a pseudo-reference IoU here would measure normalisation gains,
    not separator quality.
    """
    manifest = json.loads((_BENCH / "ladder.json").read_text())
    ids = [c["id"] for c in manifest["clips"]]
    d = _BENCH / "clips"
    stems = [d / f"{i}.flac" for i in ids] + [d / f"{i}.inst.flac" for i in ids]
    rescaled = _rescale_audit(stems)

    ref_id = Path(manifest["reference"]).name.split(".")[0]
    voc, _sr = _read_mono(d / f"{ref_id}.flac")
    inst, _ = _read_mono(d / f"{ref_id}.inst.flac")
    alt, _ = _read_mono(d / "rung-01.flac")
    alt_inst, _ = _read_mono(d / "rung-01.inst.flac")
    drift = float(np.abs((voc + inst) - (alt + alt_inst)).max())

    return {
        "track": "kamili",
        "excluded": True,
        "reason": "per-file peak normalisation destroys the vocals/mix ratio",
        "rescaled_stems": f"{len(rescaled)}/{len(stems)} pinned to peak 0.99",
        "mixture_reconstruction_drift": round(drift, 6),
        "detail": "instrumental = mixture - vocals, so rung + inst should "
        "rebuild one identical mixture for every config; it does "
        "not, because each stem was rescaled by its own gain. The "
        "ratio the region maths thresholds is therefore not "
        "recoverable from these clips at any reference choice.",
        "consequence": "the Kamili ladder can support SI-SDR (scale "
        "invariant) but CANNOT support any ratio-based or "
        "region-based metric. Regenerate without the "
        "_write_flac peak-normalise to use it here.",
    }


def _musdb_short_track() -> Track:
    """clips/musdb/: a third MUSDB track with truth, but only 6.8 s long -
    13 envelope frames, so it is reported separately as low-power."""
    d = _BENCH / "clips" / "musdb"
    ids = [f"rung-{n:02d}" for n in range(1, 11)]
    return Track(
        slug="musdb-short",
        kind="truth",
        mix=_load_mix(d / "mixture.flac", "musdb-short"),
        truth_stem=d / "truth-vocals.flac",
        truth_label="MUSDB true vocal stem (6.8 s excerpt)",
        rungs={i: d / f"musdb-{i}.flac" for i in ids},
        insts={},
    )


# ----- audit -----------------------------------------------------------------


def _params_by_id() -> dict[str, str]:
    manifest = json.loads((_BENCH / "ladder.json").read_text())
    return {c["id"]: c["params"] for c in manifest["clips"]}


def _audit_track(track: Track, params: dict[str, str]) -> dict[str, Any]:
    # A rescaled stem would make every ratio below meaningless - see
    # _bears_rescale_signature. Refuse rather than emit an artefact.
    tainted = _rescale_audit([track.truth_stem, *track.rungs.values(), *track.insts.values()])
    if tainted:
        raise ValueError(
            f"{track.slug}: {len(tainted)} stems bear the peak-0.99 rescale "
            f"signature ({tainted[:3]}...) - the vocals/mix ratio is not "
            f"recoverable, refusing to score"
        )

    truth_payload = _regions_for_stem(track.truth_stem, track.mix)
    if not truth_payload["regions"]:
        raise ValueError(f"{track.slug}: reference produced ZERO regions")

    arms: list[dict[str, Any]] = []
    config_payloads: dict[str, dict[str, Any]] = {}
    for rung_id, path in track.rungs.items():
        payload = _regions_for_stem(path, track.mix)
        config_payloads[rung_id] = payload
        row = {
            "arm": rung_id,
            "kind": "config",
            "params": params.get(rung_id, "?"),
            **_score(payload, truth_payload),
        }
        if track.kind == "pseudo" and path == track.truth_stem:
            row["kind"] = "config-is-reference"
            row["note"] = "self-comparison, excluded from spread"
        arms.append(row)

    # Degenerate arm 1: do nothing. Feed the raw mixture in as if it were the
    # vocal stem - the ratio is 1.0 wherever the mix is audible.
    arms.append(
        {
            "arm": "DEGENERATE do-nothing (raw mixture as stem)",
            "kind": "degenerate",
            "params": "no separation at all",
            **_score(_regions_from_mono(track.mix.mono, track.mix), truth_payload),
        }
    )

    # Degenerate arm 2: everything is vocal. One region over the whole clip.
    trivial = {
        "regions": [{"start_s": 0.0, "end_s": round(track.mix.duration_s, 2)}],
        "coverage_pct": 100.0,
    }
    arms.append(
        {
            "arm": "DEGENERATE all-vocal-everywhere",
            "kind": "degenerate",
            "params": "single region spanning the clip",
            **_score(trivial, truth_payload),
        }
    )

    # Degenerate arm 3: the anti-config. The instrumental complement contains
    # everything EXCEPT vocals; if it scores like a real config the metric
    # cannot distinguish vocals from not-vocals.
    if track.insts:
        worst = sorted(track.insts)[-1]
        arms.append(
            {
                "arm": f"DEGENERATE anti-config (instrumental of {worst})",
                "kind": "degenerate",
                "params": "mixture minus vocals, scored as if it were vocals",
                **_score(_regions_for_stem(track.insts[worst], track.mix), truth_payload),
            }
        )

    # Equal IoU could still be different regions scoring alike. Fingerprint the
    # actual span list so "these configs are indistinguishable" is a claim about
    # the output users see, not about the score.
    groups: dict[str, list[str]] = {}
    for rung_id, payload in config_payloads.items():
        key = json.dumps(_spans(payload))
        groups.setdefault(key, []).append(rung_id)
    identical_groups = [
        {"configs": v, "n_regions": len(json.loads(k)), "spans": json.loads(k)}
        for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))
    ]

    configs = [a for a in arms if a["kind"] == "config"]
    ious = [a["iou"] for a in configs]
    degens = {a["arm"]: a["iou"] for a in arms if a["kind"] == "degenerate"}
    return {
        "track": track.slug,
        "reference_kind": track.kind,
        "reference": track.truth_label,
        "duration_s": round(track.mix.duration_s, 3),
        "truth_regions": len(truth_payload["regions"]),
        "truth_coverage_pct": truth_payload["coverage_pct"],
        "arms": arms,
        "spread": {
            "min_iou": round(min(ious), 4),
            "max_iou": round(max(ious), 4),
            "range": round(max(ious) - min(ious), 4),
            "stdev": round(statistics.pstdev(ious), 4),
            "n_configs": len(configs),
        },
        "degenerate_iou": degens,
        "best_config_beats_all_degenerate": max(ious) > max(degens.values()),
        "distinct_region_lists": len(identical_groups),
        "identical_config_groups": identical_groups,
    }


def main() -> None:
    params = _params_by_id()
    tracks = _musdb_tracks() + [_musdb_short_track()]
    results = [_audit_track(t, params) for t in tracks]
    excluded = [_kamili_exclusion()]

    primary = [r for r in results if r["reference_kind"] == "truth" and r["duration_s"] > 30]
    all_ranges = [r["spread"]["range"] for r in primary]
    verdict = {
        "primary_tracks": [r["track"] for r in primary],
        "max_spread_across_configs": round(max(all_ranges), 4),
        "config_choice_material": max(all_ranges) >= 0.05,
        "any_track_where_best_config_beats_degenerate": any(r["best_config_beats_all_degenerate"] for r in primary),
    }
    out = {
        "schema": 1,
        "what": "region-list IoU (temporal intersection-over-union of vocal "
        "presence intervals), production maths from "
        "scripts/vocal_region_worker.py, no new separation compute",
        "params": {
            "hop_s": HOP_S,
            "on_ratio": 0.10,
            "off_ratio": 0.05,
            "merge_gap_s": 1.5,
            "min_region_s": 1.0,
        },
        "verdict": verdict,
        "tracks": results,
        "excluded_tracks": excluded,
    }
    _OUT.write_text(json.dumps(out, indent=1) + "\n")

    for r in results:
        print(f"\n=== {r['track']}  ({r['reference_kind']}: {r['reference']})")
        print(f"    {r['duration_s']}s, truth {r['truth_regions']} regions, {r['truth_coverage_pct']}% coverage")
        print(f"    {'arm':52s} {'IoU':>7s} {'cov%':>7s} {'n':>3s} {'prec':>6s} {'rec':>6s}")
        for a in r["arms"]:
            print(
                f"    {a['arm'][:52]:52s} {a['iou']:7.4f} {a['coverage_pct']:7.1f} "
                f"{a['n_regions']:3d} {a['precision']:6.3f} {a['recall']:6.3f}"
            )
        print(
            f"    SPREAD across {r['spread']['n_configs']} configs: "
            f"range={r['spread']['range']:.4f} stdev={r['spread']['stdev']:.4f}"
        )
        print(f"    best config beats every degenerate arm: {r['best_config_beats_all_degenerate']}")
        print(f"    DISTINCT region lists across 10 configs: {r['distinct_region_lists']}")
        for g in r["identical_config_groups"]:
            print(f"      byte-identical: {','.join(g['configs'])}")
    for x in excluded:
        print(f"\n=== {x['track']}  EXCLUDED: {x['reason']}")
        print(f"    {x['rescaled_stems']}, reconstruction drift {x['mixture_reconstruction_drift']}")
        print(f"    {x['consequence']}")
    print(f"\nVERDICT: {json.dumps(verdict, indent=1)}")
    print(f"wrote {_OUT}")


if __name__ == "__main__":
    main()
