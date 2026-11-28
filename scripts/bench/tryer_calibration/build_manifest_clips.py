"""Clip copying and hidden key entries."""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

import numpy as np

from apps.transition_score.contract import Candidate

from scripts.bench.tryer_calibration.build_manifest_anchor import kept_render
from scripts.bench.tryer_calibration.build_manifest_config import ClipError
from scripts.bench.tryer_calibration.build_manifest_selection import (
    cue_bars,
    exit_bar,
    family_of,
)
from scripts.bench.tryer_calibration.build_manifest_wav import (
    read_wav_pcm16,
    trim,
    write_flac_pcm16,
)
from scripts.bench.tryer_calibration.pairs import CalibrationPair


def _copy_clip(source: Path, clips: Path, window: tuple[float, float]) -> str:
    """A bit-exact slice of the 16-bit render."""
    cid = secrets.token_hex(6)
    samples, rate = read_wav_pcm16(source)
    write_flac_pcm16(clips / f"{cid}.flac", trim(samples, rate, window), rate)
    return cid


def _copy_decks(
    candidate: Candidate, clips: Path, cid: str, window: tuple[float, float], in_delay_ms: float = 0.0
) -> dict[str, str]:
    """Each deck's kept render, sliced to the clip's played window as lossless FLAC beside the clip
    (``clips/<cid>/decks/deck<N>.flac``), so a review page can draw the two-deck lanes the try-er panel draws.
    The anchor's incoming deck is delayed by the same ``in_delay_ms`` as its mix (zeros in front, never clipped)."""
    source = kept_render(candidate).parent / "decks"
    required: list[int] = []
    for n in (candidate.plan["out"]["deck"], candidate.plan["in"]["deck"]):
        if n not in required:
            required.append(n)
    for n in required:
        filename = f"deck{n}.wav"
        if not (source / filename).is_file():
            raise ClipError(f"candidate {candidate.id} missing {filename}")
    if source.is_dir():
        on_disk = {
            int(match.group(1))
            for path in source.iterdir()
            if path.is_file() and (match := re.match(r"^deck(\d+)\.wav$", path.name))
        }
        extra = sorted(on_disk - set(required))
        if extra:
            names = ", ".join(f"deck{n}.wav" for n in extra)
            raise ClipError(f"candidate {candidate.id} has extra deck renders: {names}")
    target = clips / cid / "decks"
    target.mkdir(parents=True)
    paths: dict[str, str] = {}
    for n in required:
        samples, rate = read_wav_pcm16(source / f"deck{n}.wav")
        if in_delay_ms and n == candidate.plan["in"]["deck"]:
            pad = np.zeros((round(in_delay_ms / 1000.0 * rate), *samples.shape[1:]), dtype=np.int16)
            samples = np.concatenate([pad, samples])[: len(samples)]
        write_flac_pcm16(target / f"deck{n}.flac", trim(samples, rate, window), rate)
        paths[str(n)] = f"clips/{cid}/decks/deck{n}.flac"
    return paths


def _key_entry(pair: CalibrationPair, role: str, candidate: Candidate, features: dict[str, float]) -> dict[str, Any]:
    return {
        "pair_id": pair.pair_id,
        "role": role,
        "candidate_id": candidate.id,
        "family": family_of(candidate),
        "style": candidate.style,
        "bars": candidate.bars,
        "cue_bars": list(cue_bars(candidate)),
        "exit_bar": exit_bar(candidate),
        "plan": candidate.plan,
        "plan_sha256": candidate.plan_sha256,
        "score": candidate.score,
        "vetoes": [v.to_json() for v in candidate.vetoes],
        "measured": candidate.measured.to_json(),
        "unknown": candidate.unknown,
        "metrics": candidate.metrics,
        "scorer_version": candidate.scorer_version,
        "factors": candidate.factors,
        "features": features,
    }
