"""Shared constants and errors for try-er calibration manifest building."""

from __future__ import annotations

from pathlib import Path

from apps.autodj.http import RenderPlanError
from apps.transition_score.http import PairNotTryable

#: A pair is skipped (reason recorded) only when THIS pair cannot be tried: a track without audio or analysis, no
#: proposal, an unrenderable plan. A renderer or engine failure would hit every pair, so it aborts the build instead
#: of quietly publishing a partial session.
SKIPPABLE_PAIR_ERRORS: tuple[type[Exception], ...] = (PairNotTryable, RenderPlanError)
#: DjError codes that are about this pair's tracks; any other DjError (an engine or HTTP failure) aborts.
SKIPPABLE_DJ_CODES: frozenset[str] = frozenset({"not_found"})
SESSIONS_ROOT: Path = Path(__file__).parent / "sessions"
BENCH_ROOT: Path = Path(__file__).resolve().parents[1]


class CFG:
    """Session settings, all in one place."""

    TRY_N: int = 24
    TASTE_VARIANTS: int = 3
    PLAYED_CONTEXT_BARS: int = 2
    CORE_LANES: tuple[str, ...] = ("blend", "crossfade", "filter")
    MIN_FREE_GB: float = 13.0
    CONTEXT_BARS: int = 4
    ANCHOR_DELAY_MS: float = 40.0
    ANCHOR_MAX_RESIDUAL_DB: float = -40.0
    PHRASE_BARS: int = 8
    #: Layer-2 (taste) factor names the scorer may emit (file 15 section 2). Anything
    #: else in ``Candidate.factors`` is hygiene and is never fitted against taste.
    LAYER2_FACTORS: tuple[str, ...] = (
        "mix_point_placement",
        "key_relation",
        "energy_step",
        "overlap_length",
        "timbre_distance",
        "chroma_distance",
        "variety",
    )


class ClipError(RuntimeError):
    """A clip cannot be written as an exact copy of its render."""


class AnchorError(RuntimeError):
    """The low anchor cannot be derived faithfully from this render."""


#: Under each pair's render dir, where try_pair keeps every candidate's 16-bit mix and deck WAVs
#: (``keep_renders_in``: ``<cid>/mix.wav`` and ``<cid>/decks/``); the pair's render dir is always deleted.
KEPT_RENDERS = "kept"

PCM16_SCALE = 32768.0
PCM16_MAX = 32767.0
