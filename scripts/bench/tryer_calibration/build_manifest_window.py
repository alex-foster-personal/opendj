"""Played-window trimming on rendered mixes."""

from __future__ import annotations

from apps.autodj.http import RenderPlanError, TrackProfile, build_service
from apps.transition_score.contract import Candidate, TryResult

from scripts.bench.tryer_calibration.build_manifest_config import CFG

_AUTODJ = build_service()


def shared_start_bar(result: TryResult, out_p: TrackProfile, in_p: TrackProfile) -> float:
    """The outgoing bar every render of this try starts on (try_plans renders all plans from one start)."""
    return min(
        _AUTODJ.layout_of(_AUTODJ.parse_plan(c.plan), out_p, in_p, CFG.CONTEXT_BARS).start_out_bar
        for c in result.candidates
    )


def played_window(
    candidate: Candidate, out_p: TrackProfile, in_p: TrackProfile, start_bar: float, render_s: float
) -> tuple[float, float]:
    """(start, end) seconds in the render: the plan's span plus PLAYED_CONTEXT_BARS each side."""
    plan = _AUTODJ.parse_plan(candidate.plan)
    layout = _AUTODJ.layout_of(plan, out_p, in_p, CFG.CONTEXT_BARS, start_out_bar=start_bar)
    first = plan.out.start_bar + min(0.0, min((e.at_bar for e in plan.events), default=0.0))
    start = out_p.time_of_bar(first - CFG.PLAYED_CONTEXT_BARS) - layout.start_out_s
    if in_p.bpm is None:
        raise RenderPlanError(f"{in_p.stable_id}: no tempo, so its bars cannot be trimmed")
    end = render_s - trailing_trim_s(in_p.bpm, layout.in_ratio, layout.in_fold)
    if not 0.0 <= start < end <= render_s:
        raise RenderPlanError(
            f"{candidate.id}: played window {start:.2f}..{end:.2f} s is outside the {render_s:.2f} s render"
        )
    return start, end


def trailing_trim_s(in_bpm: float, in_ratio: float, in_fold: float) -> float:
    """Seconds of trailing context to drop: the unplayed plan-clock bars, each spanning ``in_fold`` incoming bars."""
    incoming_bar_render_s = 240.0 / in_bpm / in_ratio
    return (CFG.CONTEXT_BARS - CFG.PLAYED_CONTEXT_BARS) * in_fold * incoming_bar_render_s
