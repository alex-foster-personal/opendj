"""Greedy beam PLAY IT solver (PLAY-02). Deterministic; no randomness."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from apps.shared.harmonic import (
    CAMELOT_STEP_BUDGET_COMPATIBLE,
    CAMELOT_STEP_BUDGET_HARDCUT,
    MAX_BPM_DIFF_PCT,
    TrackFeature,
    bpm_compatibility,
    camelot_compatibility,
    key_to_camelot,
)
from apps.shared.harmonic import (
    camelot_distance as _camelot_distance,
)

from .constants import AVG_TRACK_MINUTES
from .energy_curve import target_energy_at
from .improve import EdgeCost, Locks, edge_penalty, improve
from .or_opt import or_opt_relocate
from .pinning import _best_start_occurrence
from .set_goal import SetGoal

PinRole = Literal["opener", "peak", "closer"] | None

W_KEY: float = 0.35
W_BPM: float = 0.35
W_ENERGY: float = 0.25
W_ARTIST: float = 0.05
_TERM_WEIGHTS: dict[str, float] = {
    "key": W_KEY,
    "bpm": W_BPM,
    "energy": W_ENERGY,
    "artist": W_ARTIST,
}

ARTIST_REPEAT_COOLDOWN: int = 8
_BPM_RELAX_WINDOW_PCT: float = 10.0
_OR_OPT_BUDGET_MS: float = 300.0
_OR_OPT_MAX_TRACKS: int = 60

UnmetKind = Literal["bpm_window", "camelot_hardcut", "artist_repeat", "energy_miss"]


@dataclass(slots=True)
class UnmetConstraint:
    kind: UnmetKind
    position: int
    detail: dict[str, float | str] = field(default_factory=dict)


@dataclass(slots=True)
class StepTrace:
    position: int
    stable_id: str
    score: float
    camelot_distance: int | None
    bpm_delta_pct: float | None
    target_energy: float
    actual_energy: float
    transition_hint: str
    pin_role: PinRole = None
    unscored: tuple[str, ...] = ()


@dataclass(slots=True)
class SolveResult:
    order: list[str]
    per_step_scores: list[float]
    per_step_trace: list[StepTrace]
    constraints_unmet: list[UnmetConstraint]
    solve_ms: float
    unscored_edges: int = 0


def _camelot_dist_or_none(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    try:
        return _camelot_distance(key_to_camelot(a), key_to_camelot(b))
    except ValueError:
        return None


def _bpm_delta_pct(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    return (max(a, b) / min(a, b) - 1.0) * 100.0


def _infer_hint(prev: TrackFeature, cand: TrackFeature, bpm_relaxed: bool) -> str:
    dist = _camelot_dist_or_none(prev.key_camelot, cand.key_camelot)
    if dist is not None and dist >= CAMELOT_STEP_BUDGET_HARDCUT:
        return "hardcut"
    if bpm_relaxed:
        return "bpm-stretch"
    if dist is not None and dist == 0:
        return "bpm-match"
    if dist is not None and dist <= CAMELOT_STEP_BUDGET_COMPATIBLE:
        return f"camelot-step-{dist}"
    return "mixed"


@dataclass(slots=True)
class _BeamState:
    occurrence_order: tuple[int, ...]
    score_sum: float
    traces: tuple[StepTrace, ...]
    unmet: tuple[UnmetConstraint, ...]
    recent_artists: tuple[str | None, ...]


def _weighted_mean(terms: dict[str, float]) -> float:
    """Weighted mean over the measured terms only (AGENT-33)."""
    weight = sum(_TERM_WEIGHTS[name] for name in terms)
    if weight == 0.0:
        return 0.0
    return sum(_TERM_WEIGHTS[name] * value for name, value in terms.items()) / weight


def _bpm_term(prev: TrackFeature, cand: TrackFeature) -> tuple[float | None, bool]:
    """BPM score and whether the wider window was used. None when a tempo is unknown."""
    prev_bpm = prev.bpm
    cand_bpm = cand.bpm
    if prev_bpm is None or cand_bpm is None or prev_bpm <= 0 or cand_bpm <= 0:
        return None, False
    tight = bpm_compatibility(prev_bpm, cand_bpm, max_diff_pct=MAX_BPM_DIFF_PCT)
    if tight > 0.0:
        return tight, False
    relaxed = bpm_compatibility(prev_bpm, cand_bpm, max_diff_pct=_BPM_RELAX_WINDOW_PCT)
    if relaxed > 0.0:
        return relaxed * 0.5, True
    return tight, False


def _key_term(prev: TrackFeature, cand: TrackFeature) -> float | None:
    """Camelot compatibility, or None when a key is unknown or unparseable."""
    pk = prev.key_camelot
    ck = cand.key_camelot
    if not pk or not ck:
        return None
    with contextlib.suppress(ValueError):
        return camelot_compatibility(pk, ck)
    return None


def _energy_term(cand: TrackFeature, target_energy_slot: float) -> float | None:
    """Distance from the goal energy slot, or None when energy is unknown."""
    if cand.energy is None:
        return None
    return max(0.0, 1.0 - abs(target_energy_slot - float(cand.energy)) / 9.0)


def _artist_term(cand: TrackFeature, recent_artists_set: set[str | None]) -> float | None:
    """Artist-repeat score, or None when the artist is unknown."""
    if cand.artist is None:
        return None
    return 0.0 if cand.artist in recent_artists_set else 1.0


def _score_candidate_inline(
    *,
    prev: TrackFeature,
    cand: TrackFeature,
    target_energy_slot: float,
    recent_artists_set: set[str | None],
) -> tuple[float, bool, tuple[str, ...]]:
    """Score one edge. A term that cannot be measured is omitted, never filled with a neutral value."""
    terms: dict[str, float] = {}
    bpm_score, bpm_relaxed = _bpm_term(prev, cand)
    if bpm_score is not None:
        terms["bpm"] = bpm_score
    key_score = _key_term(prev, cand)
    if key_score is not None:
        terms["key"] = key_score
    energy_score = _energy_term(cand, target_energy_slot)
    if energy_score is not None:
        terms["energy"] = energy_score
    artist_score = _artist_term(cand, recent_artists_set)
    if artist_score is not None:
        terms["artist"] = artist_score
    unscored = tuple(name for name in ("key", "bpm", "energy", "artist") if name not in terms)
    return _weighted_mean(terms), bpm_relaxed, unscored


# (score, stable_id, occurrence, track, bpm_relaxed, unscored), the sort key first.
_Scored = tuple[float, str, int, TrackFeature, bool, tuple[str, ...]]


def _advance(
    state: _BeamState,
    *,
    prev: TrackFeature,
    scored: _Scored,
    slot_idx: int,
    target_energy_slot: float,
    pin_role: PinRole,
    record_unmet: bool,
) -> _BeamState:
    """Extend `state` by one scored candidate, building its trace.

    `record_unmet` is False for a pinned slot, which keeps the parent's unmet
    constraints unchanged; free slots record bpm_window and camelot_hardcut.
    """
    score, _sid, occurrence, cand, relaxed, unscored = scored
    dist = _camelot_dist_or_none(prev.key_camelot, cand.key_camelot)
    delta = _bpm_delta_pct(prev.bpm, cand.bpm)
    trace = StepTrace(
        position=slot_idx,
        stable_id=cand.stable_id,
        score=score,
        camelot_distance=dist,
        bpm_delta_pct=delta,
        target_energy=target_energy_slot,
        actual_energy=float(cand.energy) if cand.energy is not None else 0.0,
        transition_hint=_infer_hint(prev, cand, relaxed),
        pin_role=pin_role,
        unscored=unscored,
    )
    unmet = list(state.unmet)
    if record_unmet and relaxed:
        unmet.append(
            UnmetConstraint(
                kind="bpm_window",
                position=slot_idx,
                detail={
                    "delta_pct": delta if delta is not None else 0.0,
                    "stable_id": cand.stable_id,
                },
            )
        )
    if record_unmet and dist is not None and dist >= CAMELOT_STEP_BUDGET_HARDCUT:
        unmet.append(
            UnmetConstraint(
                kind="camelot_hardcut",
                position=slot_idx,
                detail={"distance": float(dist), "stable_id": cand.stable_id},
            )
        )
    return _BeamState(
        occurrence_order=(*state.occurrence_order, occurrence),
        score_sum=state.score_sum + score,
        traces=(*state.traces, trace),
        unmet=tuple(unmet),
        recent_artists=(*state.recent_artists, cand.artist),
    )


def _expand_free_slot(
    state: _BeamState,
    *,
    tracks: list[TrackFeature],
    slot_idx: int,
    target_energy_slot: float,
    beam_width: int,
    excluded: set[int] | frozenset[int] = frozenset(),
    role_by_occurrence: Mapping[int, PinRole] | None = None,
) -> list[_BeamState]:
    """Score every unchosen, unexcluded track and keep the top `beam_width`.

    Returns `[state]` unchanged when no candidate is left.
    """
    roles = role_by_occurrence or {}
    chosen = set(state.occurrence_order) | excluded
    prev = tracks[state.occurrence_order[-1]]
    recent_set = set(state.recent_artists[-ARTIST_REPEAT_COOLDOWN:])
    scored: list[_Scored] = []
    for occurrence, cand in enumerate(tracks):
        if occurrence in chosen:
            continue
        score, relaxed, unscored = _score_candidate_inline(
            prev=prev,
            cand=cand,
            target_energy_slot=target_energy_slot,
            recent_artists_set=recent_set,
        )
        scored.append((score, cand.stable_id, occurrence, cand, relaxed, unscored))
    if not scored:
        return [state]
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [
        _advance(
            state,
            prev=prev,
            scored=entry,
            slot_idx=slot_idx,
            target_energy_slot=target_energy_slot,
            pin_role=roles.get(entry[2]),
            record_unmet=True,
        )
        for entry in scored[:beam_width]
    ]


def _advance_reserved_slot(
    state: _BeamState,
    *,
    tracks: list[TrackFeature],
    occurrence: int,
    pin_role: PinRole,
    slot_idx: int,
    target_energy_slot: float,
) -> _BeamState | None:
    """Place the pinned `occurrence` at `slot_idx`, or None if already used."""
    if occurrence in state.occurrence_order:
        return None
    prev = tracks[state.occurrence_order[-1]]
    cand = tracks[occurrence]
    score, relaxed, unscored = _score_candidate_inline(
        prev=prev,
        cand=cand,
        target_energy_slot=target_energy_slot,
        recent_artists_set=set(state.recent_artists[-ARTIST_REPEAT_COOLDOWN:]),
    )
    return _advance(
        state,
        prev=prev,
        scored=(score, cand.stable_id, occurrence, cand, relaxed, unscored),
        slot_idx=slot_idx,
        target_energy_slot=target_energy_slot,
        pin_role=pin_role,
        record_unmet=False,
    )


def _initial_beam(
    tracks: list[TrackFeature],
    goal: SetGoal,
    start_occurrence: int,
    pin_role: PinRole = None,
) -> _BeamState:
    start = tracks[start_occurrence]
    start_trace = StepTrace(
        position=0,
        stable_id=start.stable_id,
        score=1.0,
        camelot_distance=None,
        bpm_delta_pct=None,
        target_energy=target_energy_at(goal, 0.0),
        actual_energy=float(start.energy) if start.energy is not None else 0.0,
        transition_hint="start",
        pin_role=pin_role,
    )
    return _BeamState(
        occurrence_order=(start_occurrence,),
        score_sum=1.0,
        traces=(start_trace,),
        unmet=(),
        recent_artists=(start.artist,),
    )


def _prune(next_beams: list[_BeamState], beam_width: int) -> list[_BeamState]:
    next_beams.sort(key=lambda s: (-s.score_sum, s.occurrence_order))
    return next_beams[:beam_width]


def _best_beam(beams: list[_BeamState]) -> _BeamState:
    top_score = max(x.score_sum for x in beams)
    return min(
        [b for b in beams if b.score_sum == top_score],
        key=lambda s: s.occurrence_order,
    )


def _result(order: list[str], best: _BeamState, t0: float) -> SolveResult:
    solve_ms = (time.perf_counter() - t0) * 1000.0
    return SolveResult(
        order=order,
        per_step_scores=[t.score for t in best.traces],
        per_step_trace=list(best.traces),
        constraints_unmet=list(best.unmet),
        solve_ms=solve_ms,
        unscored_edges=sum(1 for t in best.traces if t.unscored),
    )


def _goal_has_pins(goal: SetGoal) -> bool:
    return bool(goal.opener_pins or goal.peak_pins or goal.closer_pin is not None)


def _locks_from_goal(goal: SetGoal, total: int) -> Locks:
    from .pinning import assign_peak_pin_slots

    positions: set[int] = set()
    if goal.opener_pins:
        positions.add(0)
    if goal.closer_pin is not None:
        positions.add(total - 1)
    positions.update(assign_peak_pin_slots(goal, total).keys())
    return Locks(positions=frozenset(positions), adjacencies=frozenset())


def _edge_cost_for_improve(tracks: list[TrackFeature], goal: SetGoal, reference_order: list[str]) -> EdgeCost:
    """Static edge penalties for improve; slot energy from the beam reference order (#15314 style)."""
    by_id = {t.stable_id: t for t in tracks}
    slot_by_id = {sid: i for i, sid in enumerate(reference_order)}

    def cost(a: str, b: str) -> float:
        slot_index = slot_by_id[b]
        recent: set[str | None] = set()
        for i in range(slot_index):
            recent.add(by_id[reference_order[i]].artist)
        score, _, _ = _score_candidate_inline(
            prev=by_id[a],
            cand=by_id[b],
            target_energy_slot=target_energy_at(goal, slot_index * AVG_TRACK_MINUTES),
            recent_artists_set=recent,
        )
        return 1.0 - score

    return cost


def _rescore_traces_for_order(
    tracks: list[TrackFeature],
    goal: SetGoal,
    order: list[str],
    *,
    pin_roles: Mapping[int, PinRole] | None = None,
) -> tuple[list[StepTrace], float]:
    by_id = {t.stable_id: t for t in tracks}
    traces: list[StepTrace] = []
    score_sum = 0.0
    recent_artists: list[str | None] = []
    roles = pin_roles or {}
    for slot_idx, stable_id in enumerate(order):
        cand = by_id[stable_id]
        target = target_energy_at(goal, slot_idx * AVG_TRACK_MINUTES)
        if slot_idx == 0:
            traces.append(
                StepTrace(
                    position=0,
                    stable_id=stable_id,
                    score=1.0,
                    camelot_distance=None,
                    bpm_delta_pct=None,
                    target_energy=target,
                    actual_energy=float(cand.energy) if cand.energy is not None else 0.0,
                    transition_hint="start",
                    pin_role=roles.get(0),
                )
            )
            score_sum = 1.0
            recent_artists.append(cand.artist)
            continue
        prev = by_id[order[slot_idx - 1]]
        recent_set = set(recent_artists[-ARTIST_REPEAT_COOLDOWN:])
        score, relaxed, unscored = _score_candidate_inline(
            prev=prev,
            cand=cand,
            target_energy_slot=target,
            recent_artists_set=recent_set,
        )
        traces.append(
            StepTrace(
                position=slot_idx,
                stable_id=stable_id,
                score=score,
                camelot_distance=_camelot_dist_or_none(prev.key_camelot, cand.key_camelot),
                bpm_delta_pct=_bpm_delta_pct(prev.bpm, cand.bpm),
                target_energy=target,
                actual_energy=float(cand.energy) if cand.energy is not None else 0.0,
                transition_hint=_infer_hint(prev, cand, relaxed),
                pin_role=roles.get(slot_idx),
                unscored=unscored,
            )
        )
        score_sum += score
        recent_artists.append(cand.artist)
    return traces, score_sum


def _trace_objective(traces: tuple[StepTrace, ...] | list[StepTrace]) -> float:
    """Contextual improve objective for an already-scored open path."""
    return sum(edge_penalty(1.0 - trace.score) for trace in traces[1:])


def _finalize_order(
    *,
    tracks: list[TrackFeature],
    goal: SetGoal,
    order: list[str],
    best: _BeamState,
    t0: float,
) -> SolveResult:
    total = len(tracks)
    final_order = order
    result_state = best
    if len(order) == len(set(order)):
        pin_roles = {trace.position: trace.pin_role for trace in best.traces if trace.pin_role is not None}
        reference = list(order)
        cost = _edge_cost_for_improve(tracks, goal, reference)
        locks = _locks_from_goal(goal, total) if _goal_has_pins(goal) else Locks()
        candidate_order = improve(reference, cost, locks=locks).order
        candidate_traces, score_sum = _rescore_traces_for_order(tracks, goal, candidate_order, pin_roles=pin_roles)
        if _trace_objective(candidate_traces) < _trace_objective(best.traces) - 1e-12:
            final_order = candidate_order
            result_state = _BeamState(
                occurrence_order=best.occurrence_order,
                score_sum=score_sum,
                traces=tuple(candidate_traces),
                unmet=best.unmet,
                recent_artists=best.recent_artists,
            )

        if 3 <= total <= _OR_OPT_MAX_TRACKS:
            reference = list(final_order)
            cost = _edge_cost_for_improve(tracks, goal, reference)
            stable_ids = tuple(reference)
            costs = {(a, b): 0.0 if a == b else cost(a, b) for a in stable_ids for b in stable_ids}

            def cached_cost(a: str, b: str) -> float:
                return costs[a, b]

            relocated_order = or_opt_relocate(
                reference,
                cached_cost,
                fixed_positions=locks.positions,
                budget_ms=_OR_OPT_BUDGET_MS,
            )
            if relocated_order != reference:
                relocated_traces, relocated_score_sum = _rescore_traces_for_order(
                    tracks, goal, relocated_order, pin_roles=pin_roles
                )
                if _trace_objective(relocated_traces) < _trace_objective(result_state.traces) - 1e-12:
                    final_order = relocated_order
                    result_state = _BeamState(
                        occurrence_order=best.occurrence_order,
                        score_sum=relocated_score_sum,
                        traces=tuple(relocated_traces),
                        unmet=best.unmet,
                        recent_artists=best.recent_artists,
                    )
    if _goal_has_pins(goal):
        _check_pins_honored(goal, final_order, total)
    return _result(final_order, result_state, t0)


def suggest_order(
    *,
    tracks: list[TrackFeature],
    goal: SetGoal,
    beam_width: int = 8,
    seed: int = 0,
) -> SolveResult:
    """Greedy beam search. Deterministic. Same inputs -> identical order."""
    if not goal.peak_pins and not goal.opener_pins and goal.closer_pin is None:
        return _suggest_order_unpinned(tracks=tracks, goal=goal, beam_width=beam_width, seed=seed)
    return _suggest_order_pinned(tracks=tracks, goal=goal, beam_width=beam_width, seed=seed)


def _beam_unpinned(
    *,
    tracks: list[TrackFeature],
    goal: SetGoal,
    beam_width: int = 8,
) -> tuple[list[str], _BeamState]:
    """Greedy beam order without the post-beam improvement pass."""
    if not tracks:
        empty = _BeamState(occurrence_order=(), score_sum=0.0, traces=(), unmet=(), recent_artists=())
        return [], empty

    start_occurrence = _best_start_occurrence(tracks, goal)
    beams: list[_BeamState] = [_initial_beam(tracks, goal, start_occurrence)]

    for slot_idx in range(1, len(tracks)):
        target_energy_slot = target_energy_at(goal, slot_idx * AVG_TRACK_MINUTES)
        next_beams: list[_BeamState] = []
        for state in beams:
            next_beams.extend(
                _expand_free_slot(
                    state,
                    tracks=tracks,
                    slot_idx=slot_idx,
                    target_energy_slot=target_energy_slot,
                    beam_width=beam_width,
                )
            )
        beams = _prune(next_beams, beam_width)
        if not beams:
            break

    best = _best_beam(beams)
    order = [tracks[occurrence].stable_id for occurrence in best.occurrence_order]
    return order, best


def _suggest_order_unpinned(
    *,
    tracks: list[TrackFeature],
    goal: SetGoal,
    beam_width: int = 8,
    seed: int = 0,
) -> SolveResult:
    """Greedy beam search without track pins."""
    del seed
    t0 = time.perf_counter()
    if not tracks:
        return SolveResult([], [], [], [], 0.0)
    order, best = _beam_unpinned(tracks=tracks, goal=goal, beam_width=beam_width)
    return _finalize_order(tracks=tracks, goal=goal, order=order, best=best, t0=t0)


def _beam_pinned(
    *,
    tracks: list[TrackFeature],
    goal: SetGoal,
    beam_width: int = 8,
) -> tuple[list[str], _BeamState]:
    """Pinned beam order without the post-beam improvement pass."""
    from .pinning import (
        PinUnsatisfiableError,
        plan_reservations,
        start_occurrence_for_pinned,
    )

    if not tracks:
        empty = _BeamState(occurrence_order=(), score_sum=0.0, traces=(), unmet=(), recent_artists=())
        return [], empty

    reservations = plan_reservations(tracks, goal)
    reserved_occurrences = {r.occurrence for r in reservations.values()}
    role_by_occurrence = {r.occurrence: r.role for r in reservations.values()}

    start_occurrence = start_occurrence_for_pinned(tracks, goal, reservations)
    if 0 in reservations and reservations[0].occurrence != start_occurrence:
        raise PinUnsatisfiableError("opener_unsatisfiable")

    beams: list[_BeamState] = [_initial_beam(tracks, goal, start_occurrence, role_by_occurrence.get(start_occurrence))]
    total = len(tracks)

    for slot_idx in range(1, total):
        target_energy_slot = target_energy_at(goal, slot_idx * AVG_TRACK_MINUTES)
        fixed = reservations.get(slot_idx)
        next_beams: list[_BeamState] = []
        for state in beams:
            if fixed is None:
                next_beams.extend(
                    _expand_free_slot(
                        state,
                        tracks=tracks,
                        slot_idx=slot_idx,
                        target_energy_slot=target_energy_slot,
                        beam_width=beam_width,
                        excluded=reserved_occurrences,
                        role_by_occurrence=role_by_occurrence,
                    )
                )
                continue
            placed = _advance_reserved_slot(
                state,
                tracks=tracks,
                occurrence=fixed.occurrence,
                pin_role=fixed.role,
                slot_idx=slot_idx,
                target_energy_slot=target_energy_slot,
            )
            if placed is not None:
                next_beams.append(placed)
        beams = _prune(next_beams, beam_width)
        if not beams:
            break

    if not beams:
        raise PinUnsatisfiableError("opener_unsatisfiable")

    best = _best_beam(beams)
    order = [tracks[occurrence].stable_id for occurrence in best.occurrence_order]
    return order, best


def _suggest_order_pinned(
    *,
    tracks: list[TrackFeature],
    goal: SetGoal,
    beam_width: int = 8,
    seed: int = 0,
) -> SolveResult:
    """Greedy beam search honoring SET-04 track pins."""
    del seed
    t0 = time.perf_counter()
    if not tracks:
        return SolveResult([], [], [], [], 0.0)
    order, best = _beam_pinned(tracks=tracks, goal=goal, beam_width=beam_width)
    return _finalize_order(tracks=tracks, goal=goal, order=order, best=best, t0=t0)


def _check_pins_honored(goal: SetGoal, order: list[str], total: int) -> None:
    """Raise PinUnsatisfiableError when `order` breaks a SET-04 pin."""
    from .pinning import PinUnsatisfiableError, assign_peak_pin_slots

    if goal.opener_pins and order[0] not in goal.opener_pins:
        raise PinUnsatisfiableError("opener_unsatisfiable")
    if goal.closer_pin is not None and order[-1] != goal.closer_pin:
        raise PinUnsatisfiableError("closer_unsatisfiable")
    peak_slots = set(assign_peak_pin_slots(goal, total).keys())
    for slot, stable_id in enumerate(order):
        if stable_id in goal.peak_pins and slot not in peak_slots:
            raise PinUnsatisfiableError("peak_window_too_small")
