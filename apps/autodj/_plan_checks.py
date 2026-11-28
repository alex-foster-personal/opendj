"""Validation helpers extracted from ``apps.autodj.plan``.

Split out to drop that file's total cyclomatic complexity. Behaviour is
unchanged; the helpers are re-exported from ``apps.autodj.plan``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from apps.autodj.contract.models import PlanEvent, TransitionPlan
from apps.autodj.plan import (
    FX_CONTROLS,
    PAGE_FX_REFUSAL,
    PAGE_UNBUILT_FX,
    ChannelStart,
    Validation,
    _check_authored_tempo,
    _check_crossfader,
    _check_out_position,
    _check_pitch_reach,
    hoistable,
    launch_bar,
    live_child,
    loop_engaged,
    play_start_bar,
)
from apps.autodj.profile import TrackProfile


def _page_order(plan: TransitionPlan, deck: int) -> list[PlanEvent]:
    """A deck's events in the order the page runs them: the sets compile hoists into prepare (only sets, no transport
    or ramp), then the timed events by dispatch bar, a quantized play at its ``launch_bar`` (never before the deck's
    last transport event, as compile dispatches it) and everything else at its bar, authored order within a bar."""
    events = [e for e in plan.events if e.deck == deck]
    dispatch: dict[int, float] = {}
    previous: float | None = None
    for event in (e for e in events if e.kind == "do" and e.name in ("play", "stop")):
        dispatch[id(event)] = launch_bar(event.at_bar, previous) if event.name == "play" else event.at_bar
        previous = event.at_bar
    timed = sorted((e for e in events if not hoistable(e, plan)), key=lambda e: dispatch.get(id(e), e.at_bar))
    return [*(e for e in events if hoistable(e, plan)), *timed]


def _check_trim_order(plan: TransitionPlan, start: ChannelStart, result: Validation) -> None:
    """One walk over the incoming deck's events in the order the page runs them: the sets compile hoists into prepare,
    then the timed events by dispatch bar (a quantized play at its ``launch_bar``, everything else at its bar), authored
    order within a bar. The deck is cued until the play's downbeat (``play_start_bar``) and quiet again from a stop,
    which also clears a launch still waiting; a closing fader ramp counts as open until its end. A trim that changes
    while the deck is audible with its fader open is a gain jump the room hears: a set when it lands, a ramp if the deck
    is audible with the fader open at any point of its span (a trim raised from 0 opens the channel and is allowed).
    Sol P1 #7594, three rounds: this one walk replaces the separate replay, transport query and ramp special cases."""
    deck = plan.in_.deck
    fader, trim = start.fader, start.trim
    closing: tuple[float, float] | None = None  # (end bar, target) of a fader ramp toward closed
    audible, launch, previous = False, None, None  # launch: the downbeat a pending quantized play starts on
    moves: list[tuple[float, float]] = []  # (start, end) of trim moves from an open trim, still to be judged

    def settle(now: float) -> None:
        """A closing fader ramp that has ended by ``now`` leaves the fader at its target."""
        nonlocal fader, closing
        if closing is not None and now >= closing[0]:
            fader, closing = closing[1], None

    def judge(now: float) -> None:
        """Every trim move running at ``now`` is heard if the deck is audible with its fader open then; a set is judged
        at its own bar only, so it leaves the list here whatever the verdict."""
        nonlocal moves
        settle(now)
        heard = (
            [(at, end) for at, end in moves if at <= now < end or at == end == now] if audible and fader > 0.0 else []
        )
        result.errors.extend(
            f"incoming trim at bar {at:g} lands while deck {deck} is heard: set the trim before its fader comes up or "
            "before it plays"
            for at, _end in heard
        )
        moves = [move for move in moves if move not in heard and move[1] > move[0]]  # a set (zero width) leaves at once

    for event in _page_order(plan, deck):  # prepare holds only hoisted sets: no play, no ramp is pending while it runs
        if launch is not None and event.at_bar >= launch:
            audible, at_launch, launch = True, launch, None
            judge(at_launch)
        settle(event.at_bar)
        if event.kind == "do" and event.name in ("play", "stop"):
            launch = play_start_bar(event.at_bar, previous) if event.name == "play" else None
            audible = audible and event.name == "play"
            previous = event.at_bar
        elif event.name == "fader":
            target = event.target()
            closing = (event.at_bar + event.over_bars, target) if event.kind == "ramp" and target < fader else None
            fader = fader if closing is not None else target
            judge(event.at_bar)
        elif event.name == "trim":
            if trim > 0.0:  # a set is a zero-width move: judged at its own bar only
                moves.append((event.at_bar, event.at_bar + (event.over_bars if event.kind == "ramp" else 0.0)))
            judge(event.at_bar)
            trim = event.target()
    if launch is not None:  # a downbeat after the deck's last event still starts it inside a ramp still running
        audible = True
        judge(launch)


def _fx_errors(plan: TransitionPlan) -> list[str]:
    """Spec 09-transitions-fx 4.2: transition FX reset and tail before handover."""
    errors: list[str] = []
    out = plan.out.deck
    uses_fx = any(e.name in FX_CONTROLS for e in plan.events)
    if not uses_fx:
        return errors
    if not any(
        e.kind == "do" and e.name == "fx_reset" and e.deck == out and e.at_bar == plan.bars for e in plan.events
    ):
        errors.append(
            f"the plan sets {', '.join(sorted({e.name for e in plan.events if e.name in FX_CONTROLS}))} but never "
            f"runs fx_reset at the handover (bar {plan.bars}): the deck would keep its effect"
        )
    level = _field_end(plan, out, "fx_noise", "level")
    if level is not None and level > 1e-9:
        errors.append(
            f"fx_noise level is {level:g} at the plan's end (bar {plan.bars}): cut the noise to 0 by the handover, "
            "or the next track starts under it"
        )
    sweep = _field_end(plan, out, "fx_noise", "sweep")
    if sweep is not None and abs(sweep) > 1e-9:
        errors.append(
            f"fx_noise sweep is {sweep:g} at the plan's end (bar {plan.bars}): bring the sweep back to 0 by the handover"
        )
    dry_close_end = 0.0
    for event in plan.events:
        if event.deck == out and event.name == "fx_dry" and event.kind in ("set", "ramp"):
            try:
                target = 0.0 if event.kind == "set" else event.target()
            except ValueError:
                continue
            if target < 1e-9:
                end = event.at_bar + (event.over_bars if event.kind == "ramp" else 0.0)
                dry_close_end = max(dry_close_end, end)
    if dry_close_end > plan.bars - 1 + 1e-9:
        errors.append(
            f"the dry closes at bar {dry_close_end:g}, under 1 bar before the handover at bar {plan.bars}: "
            "fx_reset would cut the echo tail"
        )
    return errors


def _field_end(plan: TransitionPlan, deck: int, name: str, field: str) -> float | None:
    """A field-split control's value at the plan's end: the latest-starting set or ramp wins, at its target."""
    lane = sorted(
        (e for e in plan.events if e.deck == deck and e.name == name and e.field == field and e.kind != "do"),
        key=lambda e: e.at_bar,
    )
    return lane[-1].value if lane else None


def _validate_live(
    plan: TransitionPlan, profiles: tuple[TrackProfile, TrackProfile], live: Mapping[str, Any], result: Validation
) -> None:
    """Checks against the AGENT-02 mirror: who holds what, where the out deck is, and what the page can run."""
    out_profile, in_profile = profiles
    unbuilt = sorted({event.name for event in plan.events if event.name in PAGE_UNBUILT_FX})
    if unbuilt:
        result.errors.append(f"the plan uses {', '.join(unbuilt)}: {PAGE_FX_REFUSAL}")
    decks = live_child(live, "decks", "live mirror decks")
    out_state = live_child(decks, str(plan.out.deck), "live mirror deck")
    in_state = live_child(decks, str(plan.in_.deck), "live mirror deck")
    if not isinstance(out_state, Mapping) or out_state.get("stable_id") != plan.out.track:
        result.errors.append(f"deck {plan.out.deck} does not hold the outgoing track {plan.out.track}")
        return
    if out_state.get("playing") is not True:
        result.errors.append(
            f"deck {plan.out.deck} is not playing: a plan continues a playing set; start the "
            "outgoing deck first with the command tool"
        )
    if isinstance(in_state, Mapping) and in_state.get("playing") is True:
        result.errors.append(f"deck {plan.in_.deck} is already playing; the incoming deck must be cued, not live")
    if isinstance(in_state, Mapping) and in_state.get("quantized_launch_armed") is not None:
        # Schedule and the page's runner refuse an armed deck as busy, so validation must refuse it too.
        result.errors.append(f"deck {plan.in_.deck} is armed to launch; pick an idle deck")
    if loop_engaged(out_state):
        # An engaged loop wraps the playhead, so the outgoing window is never reached and the plan would wait forever.
        result.errors.append(f"deck {plan.out.deck} has an engaged loop; release it so the plan can reach its window")
    if isinstance(in_state, Mapping) and loop_engaged(in_state):
        # The seek lands inside the loop; quantized launch keeps it, so the deck repeats loop bars instead of the plan window.
        result.errors.append(f"deck {plan.in_.deck} has an engaged loop; release it so the plan can play its window")
    _check_out_position(plan, out_profile, out_state, result)
    _check_crossfader(plan, live_child(live, "mixer"), result)
    _check_pitch_reach(plan, in_profile, (out_state, in_state), result)
    _check_authored_tempo(plan, plan.in_.deck, in_state, result)
    _check_authored_tempo(plan, plan.out.deck, out_state, result)
