"""
Harmonic mixing engine for DJ Copilot.

Requirements:
- [x] R1: Camelot wheel compatibility (same key, +-1, major/minor switch)
- [x] R2: BPM range matching (configurable tolerance, default +-6%)
- [x] R3: Energy matching via star ratings
- [x] R4: Suggest next tracks from library sorted by compatibility score
- [x] R5: Integration test against real djay Pro library data

NL Tests:
- [if] two tracks share the same Camelot key [then] compatibility = 1.0
- [if] Camelot keys differ by +1 or -1 [then] compatibility >= 0.8
- [if] BPM within 3% [then] BPM score >= 0.9
- [if] BPM differs by >10% [then] BPM score = 0.0
- [if] both tracks are 5-star [then] energy score = 1.0
- [if] a key, BPM or energy term cannot be measured [then] it is omitted and weights renormalise (AGENT-33)
- [if] suggest_next called with real library [then] returns sorted recommendations
"""

from __future__ import annotations

import contextlib
import math
from dataclasses import dataclass
from datetime import datetime

from apps.shared.harmonic_camelot import (  # noqa: F401  # re-exported: callers import the Camelot names from here
    _CAMELOT_RULES_BY_ID,
    _KEY_TO_CAMELOT,
    CAMELOT_RULE_IDS,
    CAMELOT_RULES,
    CLASH_RELATION,
    CLASH_SCORE,
    DEFAULT_CAMELOT_RULE_IDS,
    DROP,
    KEY_MOVES,
    LIFT,
    LONG_BLEND_KEY_CLASH_RELATIONS,
    NEUTRAL,
    CamelotKey,
    CamelotMove,
    CamelotRule,
    _camelot_distance,
    _move_matches,
    camelot_distance,
    camelot_rule_matches,
    camelot_rules_allow,
    key_to_camelot,
    shift_camelot,
)

# ---------------------------------------------------------------------------
# Module-level constants (Phase 13)
# ---------------------------------------------------------------------------
# Tight step-to-step BPM window used by the PLAY IT solver + AI-01 filter.
# The companion bpm_compatibility() keeps its historical 10.0% default so
# the 45 ported tests remain green; Phase 13's higher layers pass this
# tighter window explicitly.
MAX_BPM_DIFF_PCT: float = 6.0

# Camelot step budgets: 0/2 = harmonically compatible, 4 = stretchy mix,
# 6+ = hard cut. Exposed here so the solver + UI share one scale.
CAMELOT_STEP_BUDGET_COMPATIBLE: int = 2
CAMELOT_STEP_BUDGET_STRETCHY: int = 4
CAMELOT_STEP_BUDGET_HARDCUT: int = 6


# ---------------------------------------------------------------------------
# Compatibility Scorers
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class KeyCompat:
    """How the incoming key sits against the outgoing one: the Camelot RULE, its score and the move it makes."""

    relation: str  # a CAMELOT_RULES id, or CLASH_RELATION
    score: float  # the rule's prior, 0..1
    move: str  # "lift", "drop" or "neutral"
    interval: str  # the tonic interval heard, for reasons


def key_compat(key_out: str, key_in: str) -> KeyCompat:
    """Score the move FROM ``key_out`` TO ``key_in`` by Camelot rule, directionally.

    Accepts Camelot ("8A") and standard ("Am") notation. The first rule whose
    move takes the outgoing key to the incoming one wins (the cells are
    disjoint, see tests/shared/test_camelot_rules.py); a pair no rule covers
    is a ``clash`` at the clash floor. 5B -> 6A is ``diagonal`` 0.75 while
    8B -> 7A is ``wrong_way_diagonal`` 0.30: the distance table this replaced
    could not tell them apart.
    """
    out_key = key_to_camelot(key_out)
    in_key = key_to_camelot(key_in)
    for rule in CAMELOT_RULES:
        for move in rule.moves:
            if _move_matches(move, out_key, in_key):
                return KeyCompat(rule.id, rule.score, move.direction, move.interval)
    return KeyCompat(CLASH_RELATION, CLASH_SCORE, NEUTRAL, "no Camelot relation")


def camelot_compatibility(key1: str, key2: str) -> float:
    """The ``key_compat`` score of mixing FROM ``key1`` TO ``key2`` (0.0-1.0)."""
    return key_compat(key1, key2).score


def bpm_compatibility(bpm1: float | None, bpm2: float | None, max_diff_pct: float = 10.0) -> float:
    """Score BPM compatibility (0.0-1.0).

    - Identical BPM = 1.0
    - Within max_diff_pct = linear falloff to 0.0
    - Half/double tempo gets a bonus (treated as close match)
    - 0 or None BPM = 0.0
    """
    if bpm1 is None or bpm2 is None or bpm1 <= 0 or bpm2 <= 0:
        return 0.0

    # Check direct ratio
    ratio = max(bpm1, bpm2) / min(bpm1, bpm2)
    direct_diff_pct = (ratio - 1.0) * 100.0

    # Check half/double tempo
    half_double_diff_pct = float("inf")
    for multiplier in (2.0, 0.5):
        adjusted = bpm2 * multiplier
        adj_ratio = max(bpm1, adjusted) / min(bpm1, adjusted)
        adj_diff = (adj_ratio - 1.0) * 100.0
        half_double_diff_pct = min(half_double_diff_pct, adj_diff)

    # Use the better of direct or half/double, with a small penalty for tempo shift
    if half_double_diff_pct < direct_diff_pct:
        effective_diff = half_double_diff_pct
        # Small penalty for needing tempo adjustment
        tempo_penalty = 0.15
    else:
        effective_diff = direct_diff_pct
        tempo_penalty = 0.0

    if effective_diff > max_diff_pct:
        return 0.0

    # Quadratic falloff: gentle near 0%, steep near max
    # 3% diff -> ~0.91, 6% diff -> ~0.64, 10% -> 0.0
    normalized = effective_diff / max_diff_pct
    score = 1.0 - (normalized**2)
    return max(0.0, score - tempo_penalty)


def energy_compatibility(rating1: int | None, rating2: int | None) -> float | None:
    """Score energy compatibility via star ratings (0.0-1.0).

    - Same rating = 1.0
    - Difference of N stars = linear falloff
    - Unrated (0 or None) = unscored, returns None
    """
    if rating1 is None or rating2 is None or rating1 == 0 or rating2 == 0:
        return None

    diff = abs(rating1 - rating2)
    max_diff = 4  # max possible diff between 1-5 star ratings
    return 1.0 - (diff / max_diff) * 0.75


# ---------------------------------------------------------------------------
# Combined Track Compatibility
# ---------------------------------------------------------------------------

# Weights for the combined score
WEIGHT_KEY = 0.50
WEIGHT_BPM = 0.30
WEIGHT_ENERGY = 0.20

_TRACK_TERM_WEIGHTS = {
    "key": WEIGHT_KEY,
    "bpm": WEIGHT_BPM,
    "energy": WEIGHT_ENERGY,
}
TRACK_TERMS = ("key", "bpm", "energy")


def _track_weighted_mean(terms: dict[str, float]) -> float:
    weight = sum(_TRACK_TERM_WEIGHTS[name] for name in terms)
    if weight == 0.0:
        return 0.0
    return sum(_TRACK_TERM_WEIGHTS[name] * value for name, value in terms.items()) / weight


def track_compatibility_terms(
    current_key: str | None,
    current_bpm: float | None,
    current_rating: int | None,
    candidate_key: str | None,
    candidate_bpm: float | None,
    candidate_rating: int | None,
) -> dict[str, float]:
    """Measured key, BPM and energy scores keyed by term name.

    An unmeasurable term is omitted, never filled with a neutral value (AGENT-33).
    """
    terms: dict[str, float] = {}
    if current_key and candidate_key:
        with contextlib.suppress(ValueError):
            terms["key"] = camelot_compatibility(current_key, candidate_key)
    if current_bpm is not None and candidate_bpm is not None and current_bpm > 0 and candidate_bpm > 0:
        terms["bpm"] = bpm_compatibility(current_bpm, candidate_bpm)
    energy_score = energy_compatibility(current_rating, candidate_rating)
    if energy_score is not None:
        terms["energy"] = energy_score
    return terms


def track_compatibility(
    current_key: str | None,
    current_bpm: float | None,
    current_rating: int | None,
    candidate_key: str | None,
    candidate_bpm: float | None,
    candidate_rating: int | None,
) -> float:
    """Combined compatibility score (0.0-1.0) from key, BPM, and energy.

    Missing terms are unscored; the score is the weighted mean of measured
    terms with weights renormalised over those terms (AGENT-33).
    """
    return _track_weighted_mean(
        track_compatibility_terms(
            current_key,
            current_bpm,
            current_rating,
            candidate_key,
            candidate_bpm,
            candidate_rating,
        )
    )


# ---------------------------------------------------------------------------
# Suggest Next Track
# ---------------------------------------------------------------------------


def suggest_next(
    current_key: str | None,
    current_bpm: float,
    current_rating: int,
    library: list[dict],
    top_n: int = 5,
    exclude_titles: list[str] | None = None,
) -> list[dict]:
    """Suggest next tracks from library, sorted by compatibility score.

    Args:
        current_key: Current track's key (Camelot or standard notation)
        current_bpm: Current track's BPM
        current_rating: Current track's star rating (0-5)
        library: List of track dicts with title, artist, key, bpm, rating
        top_n: Max results to return
        exclude_titles: Track titles to exclude (e.g. current track)

    Returns:
        List of track dicts with added "score" field, sorted descending by score.
    """
    if not library:
        return []

    exclude_set = set(exclude_titles) if exclude_titles else set()
    scored: list[dict] = []

    for track in library:
        if track.get("title", "") in exclude_set:
            continue

        score = track_compatibility(
            current_key=current_key,
            current_bpm=current_bpm,
            current_rating=current_rating,
            candidate_key=track.get("key") or None,
            candidate_bpm=track.get("bpm", 0.0) or 0.0,
            candidate_rating=track.get("rating", 0) or 0,
        )

        result = dict(track)
        result["score"] = round(score, 4)
        scored.append(result)

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_n]


# ---------------------------------------------------------------------------
# TrackFeature (Phase 13)
# ---------------------------------------------------------------------------
#
# Shared feature struct consumed by the PLAY IT solver (apps/dj_copilot)
# and the AI-01 suggester. Lives here because it's the common input to the
# whole harmonic-math pipeline; the solver + suggester import it rather
# than re-declaring per-module.


@dataclass(slots=True)
class TrackFeature:
    """Compact scoring features for a single track.

    Fields
    ------
    stable_id: open-dj stable id (see apps.shared.state.ids).
    artist:    Primary artist string; used by artist-repeat cooldown. May
               be ``None`` on libraries that have not been enriched.
    bpm:       Tempo in beats-per-minute, post Phase 6 analysis.
    key_camelot: Camelot notation ("8A", "12B"). Use ``key_to_camelot`` to
               parse other notations before constructing.
    energy:    MIK / Phase 6 energy rating on the 1-10 scale.
    title:     Track title; used for recording-identity drops in suggest-next.
    last_played_at: Imported last-played timestamp for recency scoring.
    never_played: When True, history term treats the track as never played.
    genre:     Raw genre string; genre-aware consumers canonicalize it.
    """

    stable_id: str
    artist: str | None
    bpm: float | None
    key_camelot: str | None
    energy: int | None
    title: str | None = None
    last_played_at: datetime | None = None
    never_played: bool = False
    genre: str | None = None


def harmonic_missing_for_rank(feature: TrackFeature) -> dict[str, list[str]]:
    """Field gaps when ``feature`` is the reference for ``track_compatibility`` ranking."""
    missing: dict[str, list[str]] = {"bpm": [], "key": [], "energy": []}
    if feature.bpm is None:
        missing["bpm"].append(feature.stable_id)
    if not feature.key_camelot:
        missing["key"].append(feature.stable_id)
    if feature.energy is None:
        missing["energy"].append(feature.stable_id)
    return missing


#: #10142, spec 07 section 3: the cost of a static key shift by its size, and the extra cost per semitone on vocals.
KEY_SHIFT_COSTS: dict[int, float] = {0: 0.0, 1: 0.05, 2: 0.15, 3: 0.30}
KEY_SHIFT_VOCAL_COST = 0.10
#: The net gain over no shift a suggestion must clear.
KEY_SHIFT_MIN_GAIN = 0.15


def best_key_shift(
    key_out: str,
    key_in: str,
    *,
    max_shift: int = 2,
    keylock_in: bool = True,
    ratio_in: float = 1.0,
    vocal_overlap: bool = False,
) -> tuple[int, float]:
    """The incoming key shift that lands best in key, and its net gain over none; ``(0, 0.0)`` below the bar."""
    out_key = str(key_to_camelot(key_out))
    in_key = str(key_to_camelot(key_in))
    tempo_semis = 0.0 if keylock_in else 12.0 * math.log2(ratio_in)

    def net(shift: int) -> float:
        heard = shift + tempo_semis
        detune = abs(heard - round(heard))
        score = key_compat(out_key, shift_camelot(in_key, round(heard))).score * (1.0 - (detune / 0.5) ** 2)
        return score - KEY_SHIFT_COSTS[abs(shift)] - (KEY_SHIFT_VOCAL_COST * abs(shift) if vocal_overlap else 0.0)

    shifts = sorted(range(-max_shift, max_shift + 1), key=abs)
    best = max(shifts, key=net)  # max keeps the first of ties, the smaller |s|
    gain = net(best) - net(0)
    return (best, round(gain, 6)) if best != 0 and gain >= KEY_SHIFT_MIN_GAIN - 1e-9 else (0, 0.0)
