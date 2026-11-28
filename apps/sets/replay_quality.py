"""Replay-fidelity residual windows (private-path-redacted section 11).

Given aligned reference (``master.wav``) and offline-rendered PCM, each 10 s window
reports residual RMS relative to the mix RMS in dB. The window passes at 40 dB
below the mix; any window above -20 dB is a hard veto. Rendering and alignment
are the caller's job.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
import numpy.typing as npt

WINDOW_S: Final[float] = 10.0
PASS_DB: Final[float] = -40.0
VETO_DB: Final[float] = -20.0

ReplayVerdict = Literal["pass", "fail", "veto"]


@dataclass(frozen=True, slots=True)
class ReplayResidualReport:
    window_db: tuple[float, ...]
    verdict: ReplayVerdict


def _rms(block: npt.NDArray[np.float64]) -> float:
    return float(np.sqrt(np.mean(np.square(block)))) if block.size else 0.0


def _relative_db(residual: float, mix: float) -> float:
    if residual == 0.0:
        return -math.inf
    if mix == 0.0:
        return math.inf
    return 20.0 * math.log10(residual / mix)


def score_replay_residual(
    reference: npt.ArrayLike, rendered: npt.ArrayLike, *, sample_rate: int
) -> ReplayResidualReport:
    """Score aligned PCM (frames first, any channel count) in 10 s windows."""
    ref = np.asarray(reference, dtype=np.float64)
    out = np.asarray(rendered, dtype=np.float64)
    if ref.shape != out.shape:
        raise ValueError(f"reference shape {ref.shape} differs from rendered shape {out.shape}")
    if sample_rate <= 0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate}")
    step = int(WINDOW_S * sample_rate)
    window_db = tuple(
        _relative_db(_rms(ref[start : start + step] - out[start : start + step]), _rms(ref[start : start + step]))
        for start in range(0, len(ref), step)
    )
    if any(db > VETO_DB for db in window_db):
        verdict: ReplayVerdict = "veto"
    elif all(db <= PASS_DB for db in window_db):
        verdict = "pass"
    else:
        verdict = "fail"
    return ReplayResidualReport(window_db=window_db, verdict=verdict)
