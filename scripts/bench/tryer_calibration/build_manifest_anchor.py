"""Low anchor derivation from per-deck renders."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from apps.transition_score.contract import Candidate

from scripts.bench.tryer_calibration.build_manifest_config import (
    CFG,
    AnchorError,
    PCM16_MAX,
    PCM16_SCALE,
)
from scripts.bench.tryer_calibration.build_manifest_wav import (
    read_wav,
    read_wav_pcm16,
    trim,
    write_flac_pcm16,
)


def kept_render(candidate: Candidate) -> Path:
    """The candidate's kept 16-bit mix, or AnchorError when the try kept none (a refused candidate)."""
    if candidate.render_path is None:
        raise AnchorError(f"candidate {candidate.id} has no kept render (refused: {candidate.refused})")
    return Path(candidate.render_path)


def decks_dir_of(candidate: Candidate) -> Path:
    """Where try_pair kept this render's per-deck WAVs (beside the kept mix)."""
    render = kept_render(candidate)
    for option in (render.parent / "decks",):
        if (option / f"deck{candidate.plan['in']['deck']}.wav").is_file():
            return option
    raise AnchorError(f"no deck{candidate.plan['in']['deck']}.wav beside {render}; is --decks-out kept?")


def delayed_anchor(mix: np.ndarray, out_deck: np.ndarray, in_deck: np.ndarray, rate: int) -> np.ndarray:
    """Re-mix with the incoming deck ANCHOR_DELAY_MS late, after proving the deck sum is the mix."""
    if not (mix.shape == out_deck.shape == in_deck.shape):
        raise AnchorError(f"shape mismatch mix={mix.shape} out={out_deck.shape} in={in_deck.shape}")
    residual = mix - (out_deck + in_deck)
    level = 10 * math.log10((np.mean(residual**2) + 1e-20) / (np.mean(mix**2) + 1e-20))
    if level > CFG.ANCHOR_MAX_RESIDUAL_DB:
        raise AnchorError(f"deck sum differs from the mix by {level:.1f} dB (> {CFG.ANCHOR_MAX_RESIDUAL_DB} dB)")
    shift = round(CFG.ANCHOR_DELAY_MS * rate / 1000.0)
    late = np.zeros_like(in_deck)
    late[shift:] = in_deck[:-shift]
    return out_deck + late


def anchor_pcm16(anchor: np.ndarray) -> tuple[np.ndarray, float]:
    """The anchor as int16, scaled by ONE constant gain (returned in dB) when it would pass full scale; never clipped."""
    peak = float(np.max(np.abs(anchor), initial=0.0)) * PCM16_SCALE
    gain = min(1.0, PCM16_MAX / peak) if peak > 0 else 1.0
    return np.round(anchor * PCM16_SCALE * gain).astype(np.int16), 20.0 * math.log10(gain)


def render_anchor(top: Candidate, target: Path, window: tuple[float, float]) -> float:
    """Write the trimmed anchor; return the constant gain in dB applied to keep it unclipped (0.0 when none)."""
    decks = decks_dir_of(top)
    mix, rate = read_wav_pcm16(kept_render(top))
    out_deck, _ = read_wav_pcm16(decks / f"deck{top.plan['out']['deck']}.wav")
    in_deck, _ = read_wav_pcm16(decks / f"deck{top.plan['in']['deck']}.wav")
    mix_f, out_f, in_f = (a.astype(np.float64) / PCM16_SCALE for a in (mix, out_deck, in_deck))
    samples, gain_db = anchor_pcm16(trim(delayed_anchor(mix_f, out_f, in_f, rate), rate, window))
    write_flac_pcm16(target, samples, rate)
    return gain_db
