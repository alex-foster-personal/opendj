"""Score a caller-given playlist order edge by edge (#15612).

Walks the order with the PLAY IT solver's own edge scorer, so an edge here
scores exactly what the solver's ``per_step_trace`` gives the same step: the
same target energy per slot and the same artist-repeat window. A term the
scorer cannot measure is named in ``unscored``, never filled with 0.5.
"""

from __future__ import annotations

from dataclasses import dataclass

from apps.shared.harmonic import TrackFeature

from .constants import AVG_TRACK_MINUTES
from .energy_curve import target_energy_at
from .set_goal import SetGoal
from .solver import (
    ARTIST_REPEAT_COOLDOWN,
    _bpm_delta_pct,
    _camelot_dist_or_none,
    _infer_hint,
    _score_candidate_inline,
)

# An edge scoring under this reads as an abrupt transition.
ABRUPT_EDGE_SCORE: float = 0.5


@dataclass(frozen=True, slots=True)
class EdgeScore:
    from_id: str
    to_id: str
    score: float
    camelot_distance: int | None
    bpm_delta_pct: float | None
    transition_hint: str
    unscored: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OrderScore:
    edges: list[EdgeScore]
    # J: the mean edge score (0.0 for an order with no edge).
    objective: float
    abrupt_edges: int
    unscored_edges: int


def score_order(features: list[TrackFeature], goal: SetGoal) -> OrderScore:
    """Score each neighbour pair of ``features`` in the order given."""
    edges: list[EdgeScore] = []
    for slot_idx in range(1, len(features)):
        prev = features[slot_idx - 1]
        cand = features[slot_idx]
        recent = features[max(0, slot_idx - ARTIST_REPEAT_COOLDOWN) : slot_idx]
        score, relaxed, unscored = _score_candidate_inline(
            prev=prev,
            cand=cand,
            target_energy_slot=target_energy_at(goal, slot_idx * AVG_TRACK_MINUTES),
            recent_artists_set={f.artist for f in recent},
        )
        edges.append(
            EdgeScore(
                from_id=prev.stable_id,
                to_id=cand.stable_id,
                score=score,
                camelot_distance=_camelot_dist_or_none(prev.key_camelot, cand.key_camelot),
                bpm_delta_pct=_bpm_delta_pct(prev.bpm, cand.bpm),
                transition_hint=_infer_hint(prev, cand, relaxed),
                unscored=unscored,
            )
        )
    return OrderScore(
        edges=edges,
        objective=sum(e.score for e in edges) / len(edges) if edges else 0.0,
        abrupt_edges=sum(1 for e in edges if e.score < ABRUPT_EDGE_SCORE),
        unscored_edges=sum(1 for e in edges if e.unscored),
    )
