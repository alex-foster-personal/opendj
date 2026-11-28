"""The deterministic chooser (``propose_transition``).

No model: given two profiles, an optional intent and (live) where the outgoing
deck is now, it tries every available style over the best window pairs,
builds each plan, validates it, and ranks by window/pair score minus what
validation found. It is what an agent calls first, and what AutoPlay can use
to climb to rung 3 with no LLM at all (canon doc, "Works without an LLM").

Intents follow the canon doc's "From a prompt to parameters" table. Free text
is matched by keywords, and the parsed intent is returned so the caller can
see what was understood instead of trusting a silent guess.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from apps.autodj.contract.models import CONFIDENCE_FACTOR_NAMES, PROPOSE_GATES
from apps.autodj.contract.models import INTENTS as _CONTRACT_INTENTS
from apps.autodj.contract.models import WIND_DOWN as _CONTRACT_WIND_DOWN
from apps.autodj.notation import print_score
from apps.autodj.plan import (
    SHAPE_STYLES,
    TransitionPlan,
    Validation,
    beat_sync_reach_pct,
    bpm_gap_pct,
    first_dispatch_bar,
    glide_span,
    live_beat_sync_fold,
    live_mapping,
    pair_beat_sync_fold,
    parse_plan,
    validate_plan,
)
from apps.autodj.profile import (
    DECK_LOAD_TRIM_DB,
    VOCAL_BAR_THRESHOLD,
    Section,
    TrackProfile,
    _finite_number,
    match_trim_db,
    stem_status,
    trim_db_of_knob,
)
from apps.autodj.scoring import PairScore, rank_key, score_windows
from apps.autodj.sections import BREAKDOWN, BRIDGE, PEAK_LABELS, UNKNOWN
from apps.autodj.styles import (
    FALLBACK_CROSSFADE_BARS,
    HIT_GATED,
    HIT_ON_ALIGNED_DROP,
    HIT_ON_EXIT,
    HIT_ON_HANDOVER,
    HIT_ON_START,
    STYLES,
    Style,
    default_hit_bar,
    exit_bar,
    hit_bounds,
    plan_tempo_mode,
    short_crossfade_events,
)
from apps.autodj.styles import style as resolve_style
from apps.autodj.vocal_handoff import DUCK_BEATS, VOCAL_OVERLAP_MAX_S, VocalCue, vocal_cue
from apps.autodj.windows import FALLBACK_BARS, MixWindow, incoming_mixability_reason, mix_windows, window_at
from apps.shared.harmonic import LIFT, LONG_BLEND_KEY_CLASH_RELATIONS, best_key_shift, key_compat, shift_camelot

SMOOTH = "smooth"
ENERGY_UP = "energy_up"
WIND_DOWN = _CONTRACT_WIND_DOWN
SHOWY = "showy"
VOCALS_CLEAN = "vocals_clean"
INTENTS = _CONTRACT_INTENTS

_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (VOCALS_CLEAN, ("vocal", "vocals", "acapella", "lyrics")),
    (WIND_DOWN, ("wind down", "chill", "calm", "down", "slow", "slower", "mellow", "cool")),
    (ENERGY_UP, ("energy", "hype", "peak", "bang", "faster", "harder", "up")),
    (SHOWY, ("showy", "surprise", "creative", "trick", "flashy", "wild")),
    (SMOOTH, ("smooth", "seamless", "nobody", "subtle", "blend")),
)

#: The parameter styles (AGENT-34): every intent offers all four, after its older styles so the preference bonus of
#: those does not move; score_pair weights are untouched.
PARAM_STYLES: tuple[str, ...] = (
    "crossfade",
    "rise",
    "wave",
    "melt",
    "lull_then_drop",
    "bass_phrase_swap",
    "cut_in_fade_out",
    "center_cut",
    "dissolve",
)

#: D13: the shape a style's plans carry, from the plan module's own map.
SHAPE_OF_STYLE: dict[str, str] = {style_name: shape for shape, style_name in SHAPE_STYLES.items()}

#: Styles each intent tries, in order of preference, and the bars it prefers.
_PREFERENCES: dict[str, tuple[tuple[str, int], ...]] = {
    SMOOTH: (
        ("long_blend", 32),
        ("bass_swap_blend", 32),
        ("bass_swap_blend", 16),
        ("filter_sweep", 8),
        ("crossfade", 16),
        ("three_band_fade", 16),
        ("wave", 16),
        ("melt", 16),
        ("rise", 16),
        ("lull_then_drop", 16),
        ("bass_phrase_swap", 32),
        ("cut_in_fade_out", 16),
        ("center_cut", 16),
        ("dissolve", 16),
    ),
    ENERGY_UP: (
        ("bass_swap_blend", 16),
        ("drop_swap", 1),
        ("filter_sweep", 8),
        ("cut", 1),
        ("rise", 16),
        ("wave", 16),
        ("crossfade", 8),
        ("melt", 8),
        ("lull_then_drop", 16),
        ("bass_phrase_swap", 16),
        ("cut_in_fade_out", 16),
        ("center_cut", 16),
        ("dissolve", 16),
    ),
    WIND_DOWN: (
        ("long_blend", 64),
        ("long_blend", 32),
        ("bass_swap_blend", 32),
        ("crossfade", 32),
        ("melt", 16),
        ("wave", 16),
        ("rise", 16),
        ("lull_then_drop", 16),
        ("bass_phrase_swap", 16),
        ("cut_in_fade_out", 16),
        ("center_cut", 16),
        ("dissolve", 16),
    ),
    SHOWY: (
        ("drop_swap", 1),
        ("cut", 1),
        ("filter_sweep", 8),
        ("bass_swap_blend", 16),
        ("rise", 16),
        ("wave", 16),
        ("melt", 8),
        ("crossfade", 8),
        ("lull_then_drop", 16),
        ("bass_phrase_swap", 16),
        ("cut_in_fade_out", 16),
        ("center_cut", 16),
        ("dissolve", 16),
    ),
    VOCALS_CLEAN: (
        ("bass_swap_blend", 16),
        ("filter_sweep", 8),
        ("cut", 1),
        ("long_blend", 32),
        ("melt", 16),
        ("crossfade", 16),
        ("wave", 16),
        ("rise", 16),
        ("lull_then_drop", 16),
        ("bass_phrase_swap", 16),
        ("cut_in_fade_out", 16),
        ("center_cut", 16),
        ("dissolve", 16),
    ),
}

#: Spec 09-transitions-fx 4.3: echo out is the escape for a pair no blend suits. It is offered for every intent, after
#: the intent's own styles and after the cut fallback, so it never takes a preference bonus and never suppresses the
#: fallback.
ESCAPE_STYLES: tuple[tuple[str, int], ...] = (("echo_out", 3),)
#: House rule: an escape on a pair that could blend (tempo in reach, key within 2, no vocal clash) ranks this far down.
ESCAPE_ON_A_GOOD_PAIR = 0.5
_ESCAPE_NAMES = frozenset(name for name, _ in ESCAPE_STYLES)


def _preference_bonus(intent: str, rank: int) -> float:
    """The older styles keep the bonus they had before the parameter styles were appended, counted against their own
    list (Sol P1 #7595: counting the whole list moved every one of them up by 0.24); the parameter styles, which come
    after, get none."""
    older = next(i for i, (name, _bars) in enumerate(_PREFERENCES[intent]) if name in PARAM_STYLES)
    return 0.06 * (older - rank) if rank < older else 0.0


def parse_intent(text: str | None) -> str:
    """One of :data:`INTENTS` from free text; ``smooth`` when nothing matches."""
    if not text:
        return SMOOTH
    lowered = text.strip().lower()
    if lowered in INTENTS:
        return lowered
    for intent, words in _KEYWORDS:
        if any(re.search(rf"\b{re.escape(word)}\b", lowered) for word in words):
            return intent
    return SMOOTH


@dataclass(frozen=True)
class Proposal:
    plan: TransitionPlan
    validation: Validation
    pair: PairScore
    score: float
    rationale: str
    fallback: bool = False
    #: #10152: the repair ladder steps that made this proposal valid, in order; empty when it validated first time.
    repairs: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            "score": round(self.score, 3),
            "style": self.plan.style,
            "bars": self.plan.bars,
            "rationale": self.rationale,
            "plan": self.plan.to_json(),
            # AGENT-5858: the same plan as a mix score, for people and for agents.
            "notation": print_score(self.plan),
            "validation": self.validation.to_json(),
            "pair": self.pair.summary(),
        }
        if self.fallback:
            row["fallback"] = True  # #10146: the unsynced short crossfade offered when a grid is untrusted
        if self.repairs:
            row["repairs"] = list(self.repairs)  # #10152: absent when empty, so an all-valid list stays byte-identical
        return row


#: #10146: an incoming bar this quiet (bar energy) is silence the fallback does not enter on.
_FALLBACK_SILENCE_ENERGY = 0.05


def _fallback_in_bar(profile: TrackProfile) -> int:
    """The incoming's first phrase start after any leading silence, else bar 1."""
    for section in profile.sections:
        if section.energy is None or section.energy > _FALLBACK_SILENCE_ENERGY:
            return section.start_bar
    return 1


def _fallback_out_bar(profile: TrackProfile, min_out_bar: float | None) -> int | None:
    """The latest outgoing phrase start the fallback fits after and that is not a vocal bar, else the last 32 bars."""
    last = profile.bars - FALLBACK_CROSSFADE_BARS
    floor = 0.0 if min_out_bar is None else min_out_bar
    vocals = profile.bar_vocals
    for section in sorted(profile.sections, key=lambda row: row.start_bar, reverse=True):
        bar = section.start_bar
        if not floor < bar <= last:
            continue
        if vocals is not None and 0 < bar <= len(vocals) and vocals[bar - 1] >= VOCAL_BAR_THRESHOLD:
            continue
        return bar
    if profile.sections:
        return None
    bar = max(1, profile.bars - FALLBACK_BARS + 1)
    bar -= (bar - 1) % 8
    return bar if floor < bar <= last else None


def _in_windows_for(intent: str, profile: TrackProfile, style: Style) -> list[MixWindow]:
    windows = mix_windows(profile, "in", limit=5)
    if style.name == "drop_swap" and profile.transition_in_bar is not None:
        # #9719: the DJ's transition-in cue wins; consider() refuses it when it does not start a peak.
        return windows
    if style.name == "drop_swap":
        # Enter ON a drop: the window starts at a peak section.
        peaks = [s for s in profile.sections if s.label in PEAK_LABELS]
        return [
            MixWindow(
                role="in",
                start_bar=section.start_bar,
                max_bars=section.bars,
                label=section.label,
                energy=section.energy,
                vocal_free_bars=None,
                peak_bar=section.start_bar,
                score=0.8,
                reason=f"{section.label} starts here: enter on it",
            )
            for section in peaks[:3]
        ]
    if intent == ENERGY_UP:
        windows.sort(key=lambda window: (window.peak_bar is None, -window.score))
    return windows


def in_window_starts(intent: str | None, profile: TrackProfile, style_name: str) -> frozenset[int]:
    """The incoming window starts offered by proposal generation for ``style_name``."""
    parsed = parse_intent(intent)
    style = resolve_style(style_name)
    return frozenset(window.start_bar for window in _in_windows_for(parsed, profile, style)[:3])


def _vocal_handoff_window(profile: TrackProfile, window: MixWindow, wanted_bars: int, style: Style) -> MixWindow:
    """Let a handoff reach the vocals without crossing the incoming peak or track boundary."""
    peak_capacity = (
        window.peak_bar - window.start_bar
        if window.peak_bar is not None and window.peak_bar > window.start_bar
        else profile.bars - window.start_bar + 1
    )
    capacity = min(style.max_bars, profile.bars - window.start_bar + 1, peak_capacity)
    bars = min(capacity, max(window.max_bars, wanted_bars))
    if bars == window.max_bars:
        return window
    return replace(
        window,
        max_bars=bars,
        reason=f"{window.reason}; vocal handoff keeps {bars} bars to measure the overlap",
    )


def drop_swap_cue_refusal(profile: TrackProfile) -> str | None:
    """Why drop_swap cannot enter on the incoming transition-in cue, or None when the cue starts a peak section."""
    bar = profile.transition_in_bar
    if bar is None:
        return None
    section = profile.section_at(bar)
    label = section.label if section is not None else UNKNOWN
    if section is not None and section.start_bar == bar and label in PEAK_LABELS:
        return None
    return (
        f"drop_swap enters on a peak, but the transition-in cue (bar {bar}) is in a {label} section, not a peak start"
    )


def _penalty(validation: Validation, intent: str) -> float:
    if not validation.ok:
        return 1.0
    metrics = validation.metrics
    penalty = 0.04 * len(validation.warnings)
    vocal = metrics.get("vocal_overlap_bars") or 0
    bass = metrics.get("bass_overlap_bars") or 0
    penalty += (0.05 if intent == VOCALS_CLEAN else 0.02) * vocal
    penalty += 0.01 * bass
    return penalty


def _style_fit(style: Style, pair: PairScore, intent: str) -> float:
    """Beatmatch, key, and escape-style steering for proposal ranking (not vocal clash)."""
    fit = 0.0
    if style.needs_beatmatch and pair.beatmatchable is False and style.max_bars > 1:
        fit -= 0.4
    if style.default_bars >= 16 and pair.key_out and pair.key_in:
        compat = key_compat(pair.key_out, pair.key_in)
        if compat.relation in LONG_BLEND_KEY_CLASH_RELATIONS:
            fit -= 0.2
        elif intent == ENERGY_UP and compat.move == LIFT:
            fit += 0.05
    if (
        style.name in _ESCAPE_NAMES
        and pair.beatmatchable is not False
        and (pair.key_distance is None or pair.key_distance <= 2)
        and not pair.vocal_clash_bars
    ):
        fit -= ESCAPE_ON_A_GOOD_PAIR
    return fit


#: #13341: a style defaulting to this many bars or more is a long blend; it is refused on any measured vocal clash.
LONG_BLEND_VOCAL_GATE_BARS = 8

#: #10152 CFG: validations a failing candidate may spend in the repair ladder (move exit, shorten, cut); DJustify mimicked.
REPAIR_ROUNDS = 3


def outgoing_vocal_run_end(profile: TrackProfile, start_bar: int, bars: int) -> int | None:
    """The last bar of the first outgoing vocal run that starts inside the overlap, or None when it has none."""
    vocals = profile.bar_vocals
    if vocals is None:
        return None
    for bar in range(max(1, start_bar), min(start_bar + bars, len(vocals) + 1)):
        if vocals[bar - 1] >= VOCAL_BAR_THRESHOLD:
            end = bar
            while end < len(vocals) and vocals[end] >= VOCAL_BAR_THRESHOLD:
                end += 1
            return end
    return None


def next_phrase_start(profile: TrackProfile, after_bar: int) -> int | None:
    """The first outgoing phrase (section) start after ``after_bar``, or None."""
    starts = sorted(section.start_bar for section in profile.sections if section.start_bar > after_bar)
    return starts[0] if starts else None


def vocal_clash_refusal(style: Style, pair: PairScore) -> str | None:
    """Why a long blend is refused for measured vocal overlap, or None (unmeasured maps never refuse)."""
    clash = pair.vocal_clash_bars
    if style.default_bars < LONG_BLEND_VOCAL_GATE_BARS or clash is None or clash <= 0:
        return None
    return (
        f"vocal clash: {clash} measured overlapping vocal bar(s), limit 0 for a {style.default_bars}-bar-default blend"
    )


def _vocal_handoff(style: Style) -> bool:
    """Whether ``style`` is the built vocal handoff, rather than an unavailable stem variant."""
    return style.name == "stem_swap" and style.params is not None and style.params.stems == "vocal_handoff"


def _vocal_handoff_eligibility(
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    out_deck: int,
    in_deck: int,
    out_start: int,
    in_start: int,
    bars: int,
) -> tuple[VocalCue, str | None]:
    """Return the cue and the reason a placed stem handoff cannot be offered."""
    cue = vocal_cue(out_profile, in_profile, out_start, in_start, bars)
    if cue.overlap_s <= VOCAL_OVERLAP_MAX_S:
        return cue, (f"vocal overlap is {cue.overlap_s:g}s, not over the {VOCAL_OVERLAP_MAX_S:g}s vocal handoff limit")
    if cue.in_first_vocal_bar is None:
        return cue, "the incoming vocal map has no vocal bar inside the handoff window"
    minimum_run_up = (DUCK_BEATS + 1) / 4
    if cue.in_first_vocal_bar < minimum_run_up:
        return cue, (
            f"vocal_handoff needs {DUCK_BEATS + 1} beats before the incoming's first vocal bar, "
            f"bar {cue.in_first_vocal_bar:g}"
        )
    unready = [
        f"deck {deck} stem-set is {status}"
        for deck, status in ((out_deck, stem_status(out_profile)), (in_deck, stem_status(in_profile)))
        if status != "ready"
    ]
    if unready:
        return cue, "stems not ready: " + ", ".join(unready)
    return cue, None


def _stem_readiness_note(
    style: Style,
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    out_deck: int,
    in_deck: int,
    out_start: int,
    in_start: int,
    bars: int,
) -> str:
    """Explain why an EQ vocal clash remains when a vocal handoff is blocked by stem readiness."""
    if style.name != "bass_swap_blend":
        return ""
    cue = vocal_cue(out_profile, in_profile, out_start, in_start, bars)
    if cue.overlap_s <= VOCAL_OVERLAP_MAX_S:
        return ""
    if cue.in_first_vocal_bar is None or cue.in_first_vocal_bar < (DUCK_BEATS + 1) / 4:
        return ""
    unready = [
        (deck, stem_status(profile))
        for deck, profile in ((out_deck, out_profile), (in_deck, in_profile))
        if stem_status(profile) != "ready"
    ]
    if not unready:
        return ""
    decks = ", ".join(f"deck {deck} ({status})" for deck, status in unready)
    return f"; stems not ready on {decks}: bass_swap_blend instead"


def _retarget_stem_readiness_note(note: str, style_name: str) -> str:
    """Keep a readiness fallback truthful when repair changes the returned style."""
    if note.startswith("; stems not ready on ") and note.endswith(": bass_swap_blend instead"):
        return note[: -len(": bass_swap_blend instead")] + f": {style_name} instead"
    return note


def _incoming_bars(style: Style, in_window: MixWindow) -> int:
    """The incoming bars a style may blend over: a gated blend runs on past the window's hit by its body fade (#11559)."""
    if style.hit == HIT_GATED and style.max_bars > 1:
        return in_window.max_bars + style.min_body_fade_bars
    return in_window.max_bars


def _incoming_skip_reason(style: Style, in_window: MixWindow) -> str | None:
    """Only cut, drop-swap and pinned cues bypass incoming forward mixability."""
    if style.name in {"cut", "drop_swap"}:
        return None
    return incoming_mixability_reason(in_window)


def _overlap_bars(
    style: Style, wanted_bars: int, out_window: MixWindow, in_window: MixWindow, grid_bars: int
) -> int | None:
    """The overlap a style gets in these windows, or None when the pair is not proposed: a window shorter than the style's
    minimum (clamping up to it would blend past the window the scoring and validation see), or a blend that runs past the
    last bar of the grid. Non-exempt incoming windows also need 16 bars of forward capacity; a gated blend's incoming
    capacity is the window plus its body fade past the hit (#11559)."""
    if out_window.max_bars < style.min_bars or (
        style.max_bars > 1 and _incoming_bars(style, in_window) < style.min_bars
    ):
        return None
    if _incoming_skip_reason(style, in_window) is not None:
        return None
    bars = style.clamp_bars(min(wanted_bars, out_window.max_bars))
    if style.max_bars > 1:
        bars = style.clamp_bars(min(bars, _incoming_bars(style, in_window)))
    if out_window.start_bar + bars > grid_bars:
        return None
    return bars


def _overlap_skip_reason(
    style: Style, wanted_bars: int, out_window: MixWindow, in_window: MixWindow, grid_bars: int
) -> str | None:
    """Why ``_overlap_bars`` would return None, or None when the pair overlaps."""
    if out_window.max_bars < style.min_bars:
        return f"out-window max_bars={out_window.max_bars} < {style.name} min_bars={style.min_bars}"
    if style.max_bars > 1 and _incoming_bars(style, in_window) < style.min_bars:
        return f"in-window max_bars={in_window.max_bars} < {style.name} min_bars={style.min_bars} ({in_window.reason})"
    refusal = _incoming_skip_reason(style, in_window)
    if refusal is not None:
        return refusal
    bars = style.clamp_bars(min(wanted_bars, out_window.max_bars))
    if style.max_bars > 1:
        bars = style.clamp_bars(min(bars, _incoming_bars(style, in_window)))
    if out_window.start_bar + bars > grid_bars:
        return (
            f"past the outgoing grid: {style.name} min_bars={style.min_bars} from out-window bar "
            f"{out_window.start_bar} (max_bars={out_window.max_bars}) exceeds grid_bars={grid_bars}"
        )
    return None


#: D11: the incoming bass has landed at the first bar from which its bar_bass holds at BASS_ENTRY_FRACTION of the
#: track's own p90 for BASS_ENTRY_HOLD_BARS bars (a steady bassline, not one loud bar). Lime Spritz's intro sits at 0.5
#: for 15 bars, then 0.95 on its drop.
BASS_ENTRY_FRACTION = 0.8
BASS_ENTRY_PERCENTILE = 0.9
BASS_ENTRY_HOLD_BARS = 4
#: D13: lull_then_drop is offered only when the incoming drop lies within this many bars of its in-window start.
LULL_REACH_BARS = 32
#: D13: an outgoing window is a lull when it is a breakdown or bridge in its own structure, or this quiet (section
#: energy is normalized within the track).
LULL_LABELS = frozenset({BREAKDOWN, BRIDGE})
LULL_ENERGY = 0.45


def incoming_bass_entry(profile: TrackProfile, from_bar: int) -> int | None:
    """The first incoming bar at or after ``from_bar`` where its steady bass starts (D11), or None when it never does
    (also when the profile has no bar_bass series: callers tell the two apart).

    A zero or non-positive p90 is not a threshold of zero: silence never counts. The reference then comes from the
    bars that actually carry bass, and a series that never does has no entry.
    """
    series = profile.bar_bass
    if not series:
        return None
    carrying = [value for value in series if value > 0]
    if not carrying:
        return None
    reference = sorted(series)[min(len(series) - 1, int(BASS_ENTRY_PERCENTILE * len(series)))]
    if reference <= 0:
        reference = sorted(carrying)[min(len(carrying) - 1, int(BASS_ENTRY_PERCENTILE * len(carrying)))]
    threshold = BASS_ENTRY_FRACTION * reference
    for bar in range(max(1, from_bar), len(series) - BASS_ENTRY_HOLD_BARS + 2):
        if all(value > 0 and value >= threshold for value in series[bar - 1 : bar - 1 + BASS_ENTRY_HOLD_BARS]):
            return bar
    return None


_ENTRY_RULE = f"first bar with bar_bass >= {BASS_ENTRY_FRACTION} x the track's p90 for {BASS_ENTRY_HOLD_BARS} bars"


def phrase_snap_bar(entry: int) -> int:
    """Next 4-bar boundary on the incoming track grid (bars 4, 8, 12, ...)."""
    return ((entry + 3) // 4) * 4


def _phrase_swap(style: Style) -> bool:
    return style.params is not None and style.params.swap_position == "phrase"


@dataclass(frozen=True)
class HitPlacement:
    """Where a style's outgoing deck may give way for this window pair (D11), or why the pair is not offered."""

    #: The incoming window's start bar: the scored one, or moved so its bass lands where the style needs it.
    in_start_bar: int
    #: The plan bar the incoming bass lands on, passed to ``Style.build``.
    hit_bar: float
    #: The plan's ``bass_entry`` document.
    entry: dict[str, Any] | None
    #: Rationale note, empty when the window is used as scored.
    note: str
    #: Why the pair is not offered, or None.
    refused: str | None = None


def _plan_bar(entry: int, in_start: int, fold: float) -> float:
    """Where the incoming bar ``entry`` starts on the plan clock (fold incoming bars per plan bar); fractional under a
    folded Beat Sync (Codex #7809: rounding up to a whole plan bar held the lows out through the drop's first bar)."""
    return max(0.0, (entry - in_start) / fold)


def is_lull(window: MixWindow) -> bool:
    return window.label in LULL_LABELS or (window.energy is not None and window.energy <= LULL_ENERGY)


def _lull_section(section: Section) -> bool:
    return section.label in LULL_LABELS or (section.energy is not None and section.energy <= LULL_ENERGY)


def lull_bars(profile: TrackProfile, start_bar: int) -> int:
    """How long the outgoing track stays in a lull from ``start_bar`` (D13): contiguous breakdown, bridge or quiet
    sections, so lull_then_drop never runs into the outgoing's own next drop (Codex #7818). 0 when not in one."""
    section = profile.section_at(start_bar)
    if section is None or not _lull_section(section):
        return 0
    end = section.end_bar
    while (following := profile.section_at(end)) is not None and _lull_section(following):
        end = following.end_bar
    return end - start_bar


_DOUBLE_DROP_BARS = 16
_DOUBLE_DROP_BPM_LO = 160.0
_DOUBLE_DROP_BPM_HI = 180.0


def _primary_peak(profile: TrackProfile) -> Section | None:
    peaks = sorted((section for section in profile.sections if section.label in PEAK_LABELS), key=lambda s: s.start_bar)
    return peaks[0] if peaks else None


def _aligned_drop_on_handover(
    in_profile: TrackProfile, entry: int, in_start: int, bars: int, fold: float
) -> tuple[int, float, int] | str:
    """Incoming drop on the handover without requiring an outgoing lull (double_drop)."""
    if not float(bars * fold).is_integer():
        return f"a {bars}-bar double_drop cannot land the incoming drop on the handover under a {fold:g} fold"
    start = entry - int(bars * fold)
    if start < 1 or incoming_bass_entry(in_profile, start) != entry:
        return f"no bass-free {bars}-bar run-up before the incoming drop at its bar {entry}"
    return start, float(bars), entry


def _drop_on_handover(
    in_profile: TrackProfile, entry: int, in_start: int, bars: int, fold: float
) -> tuple[int, float, int] | str:
    """D13: the in-window start that lands the incoming drop exactly on the handover, or why it cannot."""
    if entry - in_start > LULL_REACH_BARS:
        return f"the incoming drop (its bar {entry}) is not within {LULL_REACH_BARS} bars of bar {in_start}"
    if not float(bars * fold).is_integer():
        # Codex #7818: under a folded Beat Sync an overlap whose incoming span is fractional cannot put the drop
        # ON the handover; flooring it would start the drop a plan bar before the smash.
        return f"a {bars}-bar overlap cannot land the incoming drop on the handover under a {fold:g} fold"
    start = entry - int(bars * fold)
    if start < 1 or incoming_bass_entry(in_profile, start) != entry:
        return f"no bass-free {bars}-bar run-up before the incoming drop at its bar {entry}"
    return start, float(bars), entry


def _start_and_hit(
    style: Style, in_profile: TrackProfile, entry: int, in_start: int, bars: int, fold: float
) -> tuple[int, float, int] | str:
    """(in-window start, hit bar, entry used) for a known entry, or why this style cannot land it."""
    if style.hit == HIT_ON_START:
        return entry, 0.0, entry  # a cut enters ON the incoming bass
    if style.hit == HIT_ON_EXIT:
        return entry, exit_bar(bars), entry
    if style.hit == HIT_ON_HANDOVER:
        return _drop_on_handover(in_profile, entry, in_start, bars, fold)
    if style.hit == HIT_ON_ALIGNED_DROP:
        return _aligned_drop_on_handover(in_profile, entry, in_start, bars, fold)
    if style.hit == HIT_GATED:
        low, high = hit_bounds(bars, style.min_body_fade_bars)
        phrase = _phrase_swap(style)
        land = phrase_snap_bar(entry) if phrase else entry
        start = in_start if _plan_bar(land, in_start, fold) <= high else land - math.floor(high * fold)
        entry_hit = _plan_bar(entry, start, fold)
        hit = (
            _plan_bar(land, start, fold)
            if phrase
            else max(default_hit_bar(style.volume_lane, bars, style.min_body_fade_bars), entry_hit)
        )
        if not low <= hit <= high:
            return f"the incoming bass (its bar {entry}) cannot land between plan bars {low:g} and {high:g}"
        # A hit held past the entry must still find the bass playing there (Codex #7818: a short early run that has
        # ended would open the incoming lows into a bass-light stretch, the very hole the gate prevents).
        at_hit = start + math.floor(hit * fold)
        if hit > entry_hit and incoming_bass_entry(in_profile, at_hit) != at_hit:
            later = incoming_bass_entry(in_profile, at_hit)
            if later is None:
                return f"the incoming bass from its bar {entry} is gone by the hit (its bar {at_hit}) and never returns"
            return _start_and_hit(style, in_profile, later, start, bars, fold)
        return start, hit, entry
    raise ValueError(f"style {style.name!r} has an unknown hit kind {style.hit!r}")


def _bass_evidence_refusal(style: Style, profile: TrackProfile) -> str | None:
    """An unproven bass entry cannot authorize removing the outgoing bass."""
    if not profile.bar_bass:
        reason = "the incoming track has missing or empty bar_bass series"
        if _phrase_swap(style):
            reason += "; phrase swap cannot be placed"
        return reason
    if not any(value > 0 for value in profile.bar_bass):
        return "the incoming track has only nonpositive bass evidence"
    return None


def _fit_lull(style: Style, out_profile: TrackProfile, out_start: int, bars: int, fold: float) -> int | str:
    """D13: lull_then_drop's overlap inside the outgoing lull, at a fold-compatible length so the incoming drop lands
    exactly on the handover (Codex #7818), or why it cannot fit."""
    lull = lull_bars(out_profile, out_start)
    if lull < style.min_bars:
        return f"the outgoing lull at bar {out_start} lasts {lull} bars, under {style.min_bars}"
    fitted = min(bars, lull)
    while not float(fitted * fold).is_integer() and fitted > style.min_bars:
        fitted -= 1
    return fitted


def place_hit(
    style: Style,
    out_window: MixWindow,
    in_profile: TrackProfile,
    in_start: int,
    bars: int,
    fold: float = 1.0,
    out_profile: TrackProfile | None = None,
) -> HitPlacement:
    """D11 for every style: nothing on the outgoing deck before the incoming bass has landed.

    ``fold`` is the pair's Beat Sync fold (``pair_beat_sync_fold``, incoming grid bars per plan bar, as ``layout_of``
    renders it). A cut must start the incoming on its bass, a blend lands the hit between its intro and its body fade,
    and lull_then_drop lands the incoming drop on the handover. When the scored in-window cannot do that, the window is
    moved to the bass entry, or the pair is refused with the reason. Missing or nonpositive bass evidence refuses.
    With ``out_profile`` the lull test is the outgoing start's own section (``lull_bars``), not the window mean (#11565)."""
    in_lull = lull_bars(out_profile, out_window.start_bar) > 0 if out_profile is not None else is_lull(out_window)
    if style.needs_lull and not in_lull:
        reason = f"the outgoing window at bar {out_window.start_bar} ({out_window.label}) is not a lull"
        return HitPlacement(in_start, 0.0, None, "", reason)
    reason = _bass_evidence_refusal(style, in_profile)
    if reason is not None:
        return HitPlacement(in_start, 0.0, None, "", reason)
    entry = incoming_bass_entry(in_profile, in_start)
    if entry is None:
        return HitPlacement(in_start, 0.0, None, "", f"the incoming bass never lands after its bar {in_start}")
    placed = _start_and_hit(style, in_profile, entry, in_start, bars, fold)
    if isinstance(placed, str):
        return HitPlacement(in_start, 0.0, None, "", placed)
    start, hit, entry = placed
    entry_bar = _plan_bar(entry, start, fold)
    if style.hit == HIT_ON_EXIT:
        entry_bar += exit_bar(bars)  # The incoming transport starts at the exit, not plan bar zero.
    if not 0 <= entry_bar <= hit <= bars:
        reason = f"incoming bass entry at plan bar {entry_bar:g} misses the swap deadline {hit:g} within {bars} bars"
        return HitPlacement(in_start, 0.0, None, "", reason)
    if start + math.ceil(bars * fold) > in_profile.bars + 1:
        reason = f"moving the in-window to bar {start} for its bass runs past the incoming track's end"
        return HitPlacement(in_start, 0.0, None, "", reason)
    phrase_snapped = _phrase_swap(style) and phrase_snap_bar(entry) != entry
    if phrase_snapped:
        note = (
            f"; bass enters at incoming bar {entry}, phrase lands on the 4-bar boundary at incoming bar"
            f" {phrase_snap_bar(entry)} (plan bar {hit:g})"
        )
    elif start != in_start:
        note = f"; in-window moved from bar {in_start} to {start} so its bass (bar {entry}) lands on plan bar {hit:g}"
    elif entry_bar < hit:
        note = f"; incoming lows held out until plan bar {hit:g} (its bass runs from its bar {entry})"
    else:
        note = f"; incoming bass lands on plan bar {hit:g} (its bar {entry})"
    entry_doc = {
        "in_bar": entry,
        "entry_plan_bar": entry_bar,
        "hit_plan_bar": hit,
        "note": _ENTRY_RULE,
    }
    return HitPlacement(start, hit, entry_doc, note)


def _tempo_note(style: Style, out_profile: TrackProfile, in_profile: TrackProfile) -> str:
    """A tempo-none style across a gap Beat Sync cannot reach says so (the reason it is offered at all)."""
    if style.tempo_mode != "none":
        return ""
    gap = bpm_gap_pct(out_profile.judged_bpm, in_profile.judged_bpm)
    reach = beat_sync_reach_pct(in_profile)
    if gap is None or gap <= reach:
        return ""
    return (
        f"; tempo none: {out_profile.judged_bpm:g} to {in_profile.judged_bpm:g} BPM is a {gap:.1f}% tempo gap,"
        f" beyond Beat Sync's {reach:g}% reach, so the incoming deck keeps its own tempo"
    )


def _rationale(style_name: str, style: Style, bars: int, out_window: MixWindow, in_window: MixWindow) -> str:
    rationale = (
        f"{style_name} over {bars} bars: leave at bar {out_window.start_bar} "
        f"({out_window.label}), enter at bar {in_window.start_bar} ({in_window.label})"
    )
    if in_window.peak_bar is not None and style.max_bars > 1:
        rationale += f"; its peak lands at bar {in_window.peak_bar}"
    if in_window.source:
        rationale += f"; in-window from {in_window.source.replace('_', ' ')}"
    return rationale


_GRID_BAR_FACTOR = 1.0
_GRID_BEAT_FACTOR = 0.7
_GRID_NONE_FACTOR = 0.4
_VOCAL_NONE_FACTOR = 0.6


def _grid_factor(profile: TrackProfile) -> float:
    if profile.grid_trusted:
        return _GRID_BAR_FACTOR
    if profile.downbeats_s:
        return _GRID_BEAT_FACTOR
    return _GRID_NONE_FACTOR


def _structure_factor(profile: TrackProfile) -> float:
    source = profile.sections_source
    if source == "rekordbox":
        return 1.0
    if source == "own":
        if not profile.sections:
            return 0.4
        if all(section.label == UNKNOWN for section in profile.sections):
            return 0.7
        return 1.0
    return 0.4


def _vocal_factor(profile: TrackProfile) -> float:
    if profile.vocals_status and profile.vocals_status != "not_analyzed":
        return 1.0
    return _VOCAL_NONE_FACTOR


def _pair_confidence_base(out_profile: TrackProfile, in_profile: TrackProfile) -> dict[str, float]:
    return {
        "grid": min(_grid_factor(out_profile), _grid_factor(in_profile)),
        "structure": min(_structure_factor(out_profile), _structure_factor(in_profile)),
        "vocal": min(_vocal_factor(out_profile), _vocal_factor(in_profile)),
    }


def _gap_factor(score: float, runner_up: float | None) -> float:
    if runner_up is None:
        normalized = 1.0
    else:
        span = max(score, 1e-9)
        normalized = max(0.0, min(1.0, (score - runner_up) / span))
    return 0.7 + 0.3 * normalized


def _weakest_factor(factors: dict[str, float]) -> str:
    return min(factors, key=lambda name: (factors[name], name))


def _confidence_title(factors: dict[str, float]) -> str:
    return "; ".join(f"{name} {factors[name]:.2f}" for name in CONFIDENCE_FACTOR_NAMES)


def _propose_gate(reason: str, validation: Validation | None = None) -> str:
    blob = reason.lower()
    if validation is not None and not validation.ok:
        blob = f"{blob} {' '.join(validation.errors).lower()}".strip()
    if "vocal" in blob:
        return "vocal"
    if "grid" in blob or "past the outgoing grid" in blob:
        return "grid"
    if "tempo" in blob or "beat sync" in blob or "bpm" in blob:
        return "tempo"
    if "key" in blob:
        return "key"
    if (
        "min_bars" in blob
        or "max_bars" in blob
        or "no overlap" in blob
        or "past the" in blob
        or " overlap" in blob
        or blob.startswith("overlap")
    ):
        return "length"
    return "windows"


def _attach_confidence(
    summaries: list[dict[str, Any]],
    proposals: list[Proposal],
    ranked_valid: list[Proposal],
    out_profile: TrackProfile,
    in_profile: TrackProfile,
) -> None:
    """Write confidence fields on ``summaries`` aligned with ``proposals``."""
    base = _pair_confidence_base(out_profile, in_profile)
    index = {id(proposal): position for position, proposal in enumerate(ranked_valid)}
    for summary, proposal in zip(summaries, proposals, strict=True):
        position = index.get(id(proposal))
        runner_up = (
            ranked_valid[position + 1].score if position is not None and position + 1 < len(ranked_valid) else None
        )
        factors = {**base, "gap": _gap_factor(proposal.score, runner_up)}
        summary["confidence"] = round(
            factors["grid"] * factors["structure"] * factors["vocal"] * factors["gap"],
            2,
        )
        summary["weakest_factor"] = _weakest_factor(factors)
        summary["confidence_factors"] = {name: round(value, 3) for name, value in factors.items()}
        summary["confidence_title"] = _confidence_title(factors)


def refresh_proposal_confidence(
    result: dict[str, Any],
    out_profile: TrackProfile,
    in_profile: TrackProfile,
) -> None:
    """Recompute gap terms after a live recheck dropped some proposals."""
    result.pop("_valid_proposal_scores", None)
    rows = result.get("proposals") or []
    if not rows:
        return
    ranked_scores = sorted(float(row["score"]) for row in rows)
    ranked_scores.reverse()
    base = _pair_confidence_base(out_profile, in_profile)
    for index, row in enumerate(rows):
        score = float(row["score"])
        runner = ranked_scores[index + 1] if index + 1 < len(ranked_scores) else None
        factors = {**base, "gap": _gap_factor(score, runner)}
        row["confidence"] = round(
            factors["grid"] * factors["structure"] * factors["vocal"] * factors["gap"],
            2,
        )
        row["weakest_factor"] = _weakest_factor(factors)
        row["confidence_factors"] = {name: round(value, 3) for name, value in factors.items()}
        row["confidence_title"] = _confidence_title(factors)


def propose_parity_bytes(document: Mapping[str, Any]) -> bytes:
    """Stable JSON of confidence, weakest_factor and rejected for HTTP/CLI/MCP parity checks."""
    public = {
        "proposals": [
            {key: row[key] for key in ("confidence", "weakest_factor", "style", "bars", "score") if key in row}
            for row in document.get("proposals") or []
        ],
        "rejected": list(document.get("rejected") or []),
    }
    return json.dumps(public, sort_keys=True, separators=(",", ":")).encode()


def proposal_golden_body(row: dict[str, Any]) -> dict[str, Any]:
    """Proposal fields compared for golden ranking tests (everything except confidence metadata)."""
    skip = frozenset(
        {"confidence", "weakest_factor", "confidence_factors", "confidence_title"},
    )
    return {key: value for key, value in row.items() if key not in skip}


def _best_valid(proposals: list[Proposal], top: int | None) -> list[Proposal]:
    """The top proposals by score among those that validate: one that fails would be refused by schedule_plan. With
    ``top=None`` every valid one, ranked, so a caller that revalidates later can still fill its own top (Sol #7595)."""
    # AGENT-33: more measured pair terms first, then the score (scoring.rank_key).
    valid = sorted(
        (proposal for proposal in proposals if proposal.validation.ok),
        key=lambda proposal: rank_key(proposal.pair, proposal.score),
        reverse=True,
    )
    return valid if top is None else valid[: max(1, top)]


def suggested_key_shift(proposal: Proposal) -> dict[str, Any] | None:
    """#10142: the incoming key shift spec 07's search suggests for ``proposal``, or None; never applied to the plan."""
    pair, side = proposal.pair, proposal.plan.in_
    if not pair.key_out or not pair.key_in:
        return None
    try:
        shift, gain = best_key_shift(
            pair.key_out, pair.key_in, keylock_in=side.keylock, vocal_overlap=bool(pair.vocal_clash_bars)
        )
        landed = shift_camelot(pair.key_in, shift) if shift else None
    except ValueError:  # a key the Camelot reader does not know: no suggestion
        return None
    if landed is None:
        return None
    return {"semitones": shift, "from": pair.key_in, "to": landed, "net_gain": round(gain, 3)}


def _attach_key_shift(summary: dict[str, Any], proposal: Proposal) -> None:
    """Write ``suggested_key_shift`` on ``summary`` and say it in the rationale; the plan field stays 0."""
    suggestion = suggested_key_shift(proposal)
    summary["suggested_key_shift"] = suggestion
    if suggestion is not None:
        summary["rationale"] = (
            f"{summary['rationale']}; suggest key {suggestion['semitones']:+d}: {suggestion['from']} lands on {suggestion['to']}"
        )


def _outgoing_trim_db(live: Mapping[str, Any] | None, out_deck: int) -> tuple[float, str | None]:
    """The outgoing channel's live trim in dB, with why it is unity when the mirror carries none (Sol P1 #7594).

    No live mirror (an offline proposal) or no ``mixer`` in it: no live trim, 0 dB, and the reason says so. A mixer
    that IS there is read strictly through ``live_mapping``, the one mirror reader: its channels, the outgoing channel and its trim must all
    be present and well formed, or this raises. Nothing is defaulted to unity from a partial or malformed mirror."""
    if live is None:
        return DECK_LOAD_TRIM_DB, (
            f"offline proposal: no live outgoing trim, so the match assumes the deck loaded at {DECK_LOAD_TRIM_DB:+.0f} dB"
        )
    if "mixer" not in live:
        return DECK_LOAD_TRIM_DB, (
            f"the live mirror carries no mixer, so the match assumes the outgoing trim at {DECK_LOAD_TRIM_DB:+.0f} dB"
        )
    mixer = live_mapping(live["mixer"], "live mirror mixer")
    channels = live_mapping(_present(mixer, "channels", "live mirror mixer"), "live mirror channels")
    channel = live_mapping(_present(channels, str(out_deck), "live mirror channels"), "live mirror channel")
    knob = _present(channel, "trim", f"deck {out_deck}'s live channel")
    if (
        isinstance(knob, bool)
        or not isinstance(knob, (int, float))
        or not math.isfinite(knob)
        or not 0.0 <= knob <= 1.0
    ):
        raise ValueError(f"deck {out_deck} live trim {knob!r} is not a knob value")
    return trim_db_of_knob(float(knob)), None


_AUTO_GAIN_OFFSET_MIN_DB = -12.0
_AUTO_GAIN_OFFSET_MAX_DB = 12.0


def _deck_auto_gain_db(live: Mapping[str, Any] | None, deck: int, expected_stable_id: str) -> tuple[float, str | None]:
    """The deck's live auto-gain offset in dB for loudness match (AGENT-31, Codex #7594)."""
    if live is None:
        return 0.0, "offline proposal: no live auto gain, so the match assumes 0 dB"
    if "auto_gain" not in live:
        return 0.0, "the live mirror carries no auto_gain, so the match assumes 0 dB"
    auto_gain = live_mapping(live["auto_gain"], "live mirror auto_gain")
    entry = live_mapping(_present(auto_gain, str(deck), "live mirror auto_gain"), f"deck {deck} auto gain")
    state = _present(entry, "state", f"deck {deck} auto gain")
    if state == "empty":
        return 0.0, None
    if state == "error":
        return 0.0, f"deck {deck} auto gain error, so the match assumes 0 dB"
    if state != "ready":
        raise ValueError(f"deck {deck} auto gain state {state!r} is unknown")
    value = live_mapping(_present(entry, "value", f"deck {deck} auto gain"), f"deck {deck} auto gain value")
    raw_stable = value.get("stable_id")
    if not isinstance(raw_stable, str) or not raw_stable:
        raise ValueError(f"deck {deck} auto gain ready value has no stable_id: a partial mirror is refused")
    offset = value.get("effective_offset_db")
    if not _finite_number(offset) or not (_AUTO_GAIN_OFFSET_MIN_DB <= float(offset) <= _AUTO_GAIN_OFFSET_MAX_DB):
        raise ValueError(f"deck {deck} auto gain offset {offset!r} is not a finite offset in -12..12 dB")
    if raw_stable != expected_stable_id:
        return 0.0, (f"deck {deck} auto gain is for {raw_stable}, not {expected_stable_id}, so the match assumes 0 dB")
    decks = live.get("decks")
    if isinstance(decks, Mapping):
        deck_row = decks.get(str(deck))
        if isinstance(deck_row, Mapping):
            got = deck_row.get("stable_id")
            if isinstance(got, str) and got and got != expected_stable_id:
                return 0.0, (f"deck {deck} auto gain is for {got}, not {expected_stable_id}, so the match assumes 0 dB")
    return float(offset), None


def match_live_trim_db(
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    live: Mapping[str, Any] | None,
    out_deck: int,
    in_deck: int,
) -> tuple[float | None, str]:
    """AGENT-31 loudness match using live outgoing trim, both decks' auto-gain offsets, and the incoming TP ceiling."""
    out_trim_db, out_trim_note = _outgoing_trim_db(live, out_deck)
    out_ag, out_ag_note = _deck_auto_gain_db(live, out_deck, out_profile.stable_id)
    in_ag, in_ag_note = _deck_auto_gain_db(live, in_deck, in_profile.stable_id)
    trim_db, trim_reason = match_trim_db(
        out_profile, in_profile, out_trim_db, out_auto_gain_db=out_ag, in_auto_gain_db=in_ag
    )
    if trim_db is None:
        return trim_db, trim_reason
    notes: list[str] = []
    for note in (out_trim_note, out_ag_note, in_ag_note):
        if note is not None and note not in notes:
            notes.append(note)
    if notes:
        trim_reason = f"{trim_reason}; {'; '.join(notes)}" if trim_reason else "; ".join(notes)
    return trim_db, trim_reason


def _present(level: Mapping[str, Any], key: str, where: str) -> Any:
    if key not in level:
        raise ValueError(f"{where} has no {key!r}: a partial mirror is refused, never read as unity")
    return level[key]


#: AGENT-50: how many outgoing phrase starts nearest the chosen bar are tried, nearest first.
AROUND_WINDOWS = 2


def _nearest_phrase_start(profile: TrackProfile, around_bar: float) -> int | None:
    """The phrase start nearest ``around_bar``, or None when the profile has no sections."""
    if not profile.sections:
        return None
    return min((section.start_bar for section in profile.sections), key=lambda bar: (abs(bar - around_bar), bar))


def _windows_around(profile: TrackProfile, around_bar: float, min_out_bar: float | None) -> list[MixWindow]:
    """The outgoing windows at the phrase starts nearest ``around_bar``; the nearest start is chosen before the live
    lead filter. When it cannot clear ``min_out_bar`` nothing is returned, never a later phrase. Reachable starts
    nearest the click are then tried up to :data:`AROUND_WINDOWS`; a start the window reader refuses is skipped."""
    nearest = _nearest_phrase_start(profile, around_bar)
    if nearest is None:
        return []
    if min_out_bar is not None and nearest <= min_out_bar:
        return []
    ordered = sorted(
        (section.start_bar for section in profile.sections if min_out_bar is None or section.start_bar > min_out_bar),
        key=lambda bar: (abs(bar - around_bar), bar),
    )
    windows: list[MixWindow] = []
    for start in ordered:
        try:
            windows.append(window_at(profile, "out", start))
        except ValueError:
            continue
        if len(windows) == AROUND_WINDOWS:
            break
    return windows


def _with_live_reach(in_profile: TrackProfile, live: Mapping[str, Any] | None, in_deck: int) -> TrackProfile:
    """AUTOPLAY-8870b: the incoming profile with its deck's real pitch range from the live mirror, when the profile
    does not carry one already, so the proposal's Beat Sync fold is the engine's, not the 6% default's."""
    if in_profile.deck_pitch_range_pct is not None or live is None:
        return in_profile
    decks = live.get("decks")
    state = decks.get(str(in_deck)) if isinstance(decks, Mapping) else None
    pitch_range = state.get("pitch_range") if isinstance(state, Mapping) else None
    if not isinstance(pitch_range, (int, float)) or pitch_range <= 0:
        return in_profile
    return replace(in_profile, deck_pitch_range_pct=float(pitch_range))


def grid_tier_refusal(
    style: Style, bars: int, out_profile: TrackProfile, out_bar: int, in_profile: TrackProfile, in_bar: int
) -> str | None:
    """#10144: why a grid tier forbids ``bars`` of ``style`` on either span, or None; it never clamps the length."""
    for side, profile, start in (("outgoing", out_profile, out_bar), ("incoming", in_profile, in_bar)):
        tier = profile.grid_tier(start, bars)
        legal = style.legal_bars_by_tier[tier.tier]
        if bars > legal:
            return (
                f"{tier.tier} tier at bars {start}..{start + bars}: {tier.reason} "
                f"({side}; {style.name} allows {legal} bars on this tier)"
            )
    return None


def propose_transition(  # noqa: C901, PLR0912, PLR0913 - keyword-only options of one entry point; preference loop plus cut fallback
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    *,
    out_deck: int,
    in_deck: int,
    intent: str | None = None,
    min_out_bar: float | None = None,
    live: dict[str, Any] | None = None,
    top: int | None = 3,
    around_bar: float | None = None,
    want_style: str | None = None,
    want_bars: int | None = None,
) -> dict[str, Any]:
    """The ``top`` best complete plans, each validated, with one-line rationales.

    ``around_bar`` (AGENT-50, "transition out around here"): leave from the outgoing phrase starts nearest that bar,
    whatever their window score, instead of the best-scored windows anywhere in the track.

    ``want_style`` / ``want_bars`` (AUTOPLAY-16291, "16 bars, swap the bass"): a person's wish. Every blend is tried at
    that length, the wished style is tried even when the intent would not, and valid plans that match the wish rank
    first; ``wish`` in the answer says whether the top plan meets it and, if not, why."""
    _check_wish(want_style, want_bars)
    parsed = parse_intent(intent)
    in_profile = _with_live_reach(in_profile, live, in_deck)
    out_windows = (
        _windows_around(out_profile, around_bar, min_out_bar)
        if around_bar is not None
        else mix_windows(out_profile, "out", limit=6, min_start_bar=min_out_bar)
    )
    proposals: list[Proposal] = []
    not_offered: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int, int]] = set()
    trim_db, trim_reason = match_live_trim_db(out_profile, in_profile, live, out_deck, in_deck)
    # Synced proposals play ``fold`` incoming grid bars per plan bar; tempo-none styles start on their own bass and tempo.
    offline_fold = pair_beat_sync_fold(out_profile.judged_bpm, in_profile.judged_bpm, beat_sync_reach_pct(in_profile))
    # #11559: with a live mirror, place on the fold live Beat Sync will actually use; offline keeps the profile fold.
    live_fold = live_beat_sync_fold(live, out_deck, in_deck, in_profile)
    fold = offline_fold if live_fold is None else live_fold

    def consider(  # noqa: C901, PLR0911, PLR0912 - one gate per early return, then the repair ladder
        style: Style,
        wanted_bars: int,
        rank: int,
        out_window: MixWindow,
        in_window: MixWindow,
        *,
        fallback_note: str = "",
    ) -> None:
        style_name = style.name
        if _vocal_handoff(style):
            in_window = _vocal_handoff_window(in_profile, in_window, wanted_bars, style)
        cue_refusal = drop_swap_cue_refusal(in_profile) if style_name == "drop_swap" else None
        if cue_refusal is not None:
            not_offered.append(
                {
                    "style": style_name,
                    "bars": wanted_bars,
                    "out_bar": out_window.start_bar,
                    "in_bar": in_window.start_bar,
                    "reason": cue_refusal,
                }
            )
            return
        bars = _overlap_bars(style, wanted_bars, out_window, in_window, out_profile.bars)
        if bars is None:
            not_offered.append(
                {
                    "style": style_name,
                    "bars": wanted_bars,
                    "out_bar": out_window.start_bar,
                    "in_bar": in_window.start_bar,
                    "reason": _overlap_skip_reason(style, wanted_bars, out_window, in_window, out_profile.bars)
                    or "no overlap",
                }
            )
            return
        if style.needs_lull:
            fitted = _fit_lull(style, out_profile, out_window.start_bar, bars, fold)
            if isinstance(fitted, str):
                not_offered.append(
                    {
                        "style": style_name,
                        "bars": bars,
                        "out_bar": out_window.start_bar,
                        "in_bar": in_window.start_bar,
                        "reason": fitted,
                    }
                )
                return
            bars = fitted
        tier_refusal = grid_tier_refusal(
            style, bars, out_profile, out_window.start_bar, in_profile, in_window.start_bar
        )
        if tier_refusal is not None:
            row = {"style": style_name, "bars": bars, "out_bar": out_window.start_bar, "in_bar": in_window.start_bar}
            rejected.append({**row, "gate": "grid", "reason": tier_refusal})
            return
        style_fold = fold if style.tempo_mode == "sync_to_out" else 1.0
        hit = place_hit(style, out_window, in_profile, in_window.start_bar, bars, style_fold, out_profile)
        pinned_moved = in_window.pinned and hit.refused is None and hit.in_start_bar != in_window.start_bar
        # Sentry #7818: two scored windows can move to one bass entry; dedupe on the window actually entered.
        entered_bar = in_window.start_bar if (hit.refused is not None or pinned_moved) else hit.in_start_bar
        key = (style_name, bars, out_window.start_bar, entered_bar)
        if key in seen:
            return
        seen.add(key)
        if hit.refused is not None or pinned_moved:
            not_offered.append(
                {
                    "style": style_name,
                    "bars": bars,
                    "out_bar": out_window.start_bar,
                    "in_bar": in_window.start_bar,
                    "reason": hit.refused
                    if hit.refused is not None
                    else (
                        f"in-window pinned at the transition-in cue (bar {in_window.start_bar}); "
                        f"place_hit would move it to bar {hit.in_start_bar}"
                    ),
                }
            )
            return
        # The window the plan actually enters on: the scored one, or moved to the incoming bass (D11) and re-read
        # there (Codex #7818: never the scored window's label, energy and score on another section).
        entered = (
            in_window if hit.in_start_bar == in_window.start_bar else window_at(in_profile, "in", hit.in_start_bar)
        )
        refusal = _incoming_skip_reason(style, entered)
        if refusal is not None:
            not_offered.append(
                {
                    "style": style_name,
                    "bars": bars,
                    "out_bar": out_window.start_bar,
                    "in_bar": entered.start_bar,
                    "reason": refusal,
                }
            )
            return
        if _vocal_handoff(style):
            _cue, handoff_refusal = _vocal_handoff_eligibility(
                out_profile,
                in_profile,
                out_deck,
                in_deck,
                out_window.start_bar,
                entered.start_bar,
                bars,
            )
            if handoff_refusal is not None:
                not_offered.append(
                    {
                        "style": style_name,
                        "bars": bars,
                        "out_bar": out_window.start_bar,
                        "in_bar": entered.start_bar,
                        "reason": handoff_refusal,
                    }
                )
                return
        readiness_note = _stem_readiness_note(
            style,
            out_profile,
            in_profile,
            out_deck,
            in_deck,
            out_window.start_bar,
            entered.start_bar,
            bars,
        )
        if readiness_note and readiness_note not in fallback_note:
            fallback_note += readiness_note
        failure = attempt(style, bars, rank, out_window, entered, hit, fallback_note)
        if failure is None:
            return
        gate, reason, invalid = failure
        repaired = repair(style, bars, rank, out_window, entered, fallback_note, spent=0 if invalid is None else 1)
        if repaired is not None:
            proposals.append(repaired)
            if repaired.plan.style == style_name:
                return
            reason = f"{reason}; repaired as {repaired.plan.style}"  # the blend itself still failed its gate
        row = {"style": style_name, "bars": bars, "out_bar": out_window.start_bar, "in_bar": entered.start_bar}
        if invalid is None:
            not_offered.append({**row, "reason": reason})
            return
        rejected.append({**row, "gate": gate, "reason": reason})
        if repaired is None:
            proposals.append(invalid)

    glide_gap = bpm_gap_pct(out_profile.judged_bpm, in_profile.judged_bpm)

    def attempt(
        style: Style,
        bars: int,
        rank: int,
        out_window: MixWindow,
        entered: MixWindow,
        hit: HitPlacement,
        fallback_note: str,
        repairs: tuple[str, ...] = (),
    ) -> tuple[str, str, Proposal | None] | None:
        """Build and validate one candidate: None when it is kept (or skipped), else (gate, reason, invalid proposal)."""
        style_name = style.name
        vocals: VocalCue | None = None
        if _vocal_handoff(style):
            vocals, handoff_refusal = _vocal_handoff_eligibility(
                out_profile,
                in_profile,
                out_deck,
                in_deck,
                out_window.start_bar,
                entered.start_bar,
                bars,
            )
            if handoff_refusal is not None:
                return _propose_gate(handoff_refusal), handoff_refusal, None
        pair = score_windows(out_profile, in_profile, out_window, entered, overlap_bars=bars, intent=parsed)
        clash_refusal = vocal_clash_refusal(style, pair)
        if clash_refusal is not None and vocals is None:
            return _propose_gate(clash_refusal), clash_refusal, None
        fallback_note = _retarget_stem_readiness_note(fallback_note, style_name)
        rationale = (
            _rationale(style_name, style, bars, out_window, entered)
            + _tempo_note(style, out_profile, in_profile)
            + hit.note
            + fallback_note
        )
        if repairs:
            rationale = f"repaired: {'; '.join(repairs)}; {rationale}"
        plan = parse_plan(
            {
                "out": {
                    "deck": out_deck,
                    "track": out_profile.stable_id,
                    "window": {"start_bar": out_window.start_bar, "bars": bars},
                },
                "in": {
                    "deck": in_deck,
                    "track": in_profile.stable_id,
                    "window": {"start_bar": entered.start_bar, "bars": bars},
                    "trim_db": trim_db,
                    "trim_reason": trim_reason,
                },
                "style": style_name,
                "tempo": {"mode": plan_tempo_mode(style, bars, glide_gap, beat_sync_reach_pct(in_profile))},
                "events": (
                    style.build(bars, out_deck, in_deck, hit.hit_bar, vocals=vocals)
                    if vocals is not None
                    else style.build(bars, out_deck, in_deck, hit.hit_bar)
                ),
                "intent": intent or parsed,
                "rationale": rationale,
                "bass_entry": hit.entry,
                "shape": SHAPE_OF_STYLE.get(style_name),
            }
        )
        span = glide_span(plan)
        if span is not None:
            rationale += (
                f"; glide {out_profile.judged_bpm:g} to {in_profile.judged_bpm:g} BPM over {span[1] - span[0]:g} bars"
            )
            plan = replace(plan, rationale=rationale)
        # Codex #7595: the window filter above sees only the start bar; first_dispatch_bar can sit before it only
        # from a quantized play's launch_bar lead (D8: no style pre-rolls before the window), so the whole plan
        # must start after the live bar.
        if min_out_bar is not None and out_window.start_bar + first_dispatch_bar(plan) <= min_out_bar:
            return None if not repairs else ("windows", "repair starts before the live bar", None)
        validation = validate_plan(plan, out_profile, in_profile, live=live)
        preference = _preference_bonus(parsed, rank)
        score = pair.score + preference + _style_fit(style, pair, parsed) - _penalty(validation, parsed)
        proposal = Proposal(plan, validation, pair, score, rationale, repairs=repairs)
        if not validation.ok:
            return _propose_gate("", validation), "; ".join(validation.errors), proposal
        proposals.append(proposal)
        return None

    def repair(  # noqa: C901 - one ladder, three guarded steps
        style: Style,
        bars: int,
        rank: int,
        out_window: MixWindow,
        entered: MixWindow,
        fallback_note: str,
        *,
        spent: int,
    ) -> Proposal | None:
        """#10152: the repair ladder (move the exit past the vocal run, shorten, switch to cut), REPAIR_ROUNDS bounded."""
        start = len(proposals)
        run_end = outgoing_vocal_run_end(out_profile, out_window.start_bar, bars)
        after = next_phrase_start(out_profile, run_end) if run_end is not None else None
        steps: list[tuple[Style, int, MixWindow, str]] = []
        if after is not None and after != out_window.start_bar:
            moved = window_at(out_profile, "out", after)
            moved_bars = _overlap_bars(style, bars, moved, entered, out_profile.bars)
            if moved_bars is not None:
                steps.append((style, moved_bars, moved, f"exit moved {out_window.start_bar} -> {after} (vocal run)"))
        for shorter in range(bars - 1, style.min_bars - 1, -1):
            if shorter < 1 or style.clamp_bars(shorter) != shorter:
                continue
            pair = score_windows(out_profile, in_profile, out_window, entered, overlap_bars=shorter, intent=parsed)
            if not pair.vocal_clash_bars:
                steps.append((style, shorter, out_window, f"shortened {bars} -> {shorter} bars (length)"))
                break
        cut = STYLES["cut"]
        if style.name != "cut" and cut.available:
            cut_bar = after if after is not None else (run_end + 1 if run_end is not None else out_window.start_bar)
            # A vocal run that reaches the last downbeat leaves no bar to cut on: no cut step, never a raise (#13343).
            if cut_bar < out_profile.bars:
                cut_window = window_at(out_profile, "out", cut_bar)
                steps.append((cut, 1, cut_window, f"switched {style.name} -> cut at bar {cut_window.start_bar}"))
        for step_style, step_bars, step_out, note in steps:
            key = (step_style.name, step_bars, step_out.start_bar, entered.start_bar)
            if spent >= REPAIR_ROUNDS:
                break
            if key in seen:
                continue
            seen.add(key)
            spent += 1
            repairs = (note,)
            fold_ = fold if step_style.tempo_mode == "sync_to_out" else 1.0
            step_hit = place_hit(step_style, step_out, in_profile, entered.start_bar, step_bars, fold_, out_profile)
            if step_hit.refused is not None:
                continue
            cue_bar = in_profile.transition_in_bar
            if cue_bar is not None and step_hit.in_start_bar != cue_bar:
                not_offered.append(
                    {
                        "style": step_style.name,
                        "bars": step_bars,
                        "out_bar": step_out.start_bar,
                        "in_bar": cue_bar,
                        "reason": (
                            f"repair in-window pinned at the transition-in cue (bar {cue_bar}); "
                            f"place_hit would move it to bar {step_hit.in_start_bar}"
                        ),
                    }
                )
                continue
            step_in = (
                entered
                if step_hit.in_start_bar == entered.start_bar
                else window_at(in_profile, "in", step_hit.in_start_bar)
            )
            if attempt(step_style, step_bars, rank, step_out, step_in, step_hit, fallback_note, repairs) is None:
                if len(proposals) > start:
                    return proposals.pop()
                return None
        return None

    def _try_double_drop() -> None:
        if intent is not None:
            return
        style = STYLES["double_drop"]
        if not style.available:
            return
        out_bpm, in_bpm = out_profile.judged_bpm, in_profile.judged_bpm
        if out_bpm is None or in_bpm is None:
            return
        if not (
            _DOUBLE_DROP_BPM_LO <= out_bpm <= _DOUBLE_DROP_BPM_HI
            and _DOUBLE_DROP_BPM_LO <= in_bpm <= _DOUBLE_DROP_BPM_HI
        ):
            return
        out_peak, in_peak = _primary_peak(out_profile), _primary_peak(in_profile)
        if out_peak is None or in_peak is None:
            return
        wanted = _DOUBLE_DROP_BARS
        out_start = out_peak.start_bar - wanted
        in_start = in_peak.start_bar - wanted
        style_name = style.name
        if out_start < 1 or in_start < 1:
            not_offered.append(
                {
                    "style": style_name,
                    "bars": wanted,
                    "out_bar": max(1, out_start),
                    "in_bar": max(1, in_start),
                    "reason": (
                        f"no bass-free {wanted}-bar run-up before the incoming drop at its bar {in_peak.start_bar}"
                        if in_start < 1
                        else f"no {wanted}-bar run-up before the outgoing drop at its bar {out_peak.start_bar}"
                    ),
                }
            )
            return
        out_window = window_at(out_profile, "out", out_start)
        in_window = window_at(in_profile, "in", in_start)
        if out_window.max_bars < wanted:
            not_offered.append(
                {
                    "style": style_name,
                    "bars": wanted,
                    "out_bar": out_start,
                    "in_bar": in_start,
                    "reason": (
                        f"out-window max_bars={out_window.max_bars} < double_drop min_bars={wanted}"
                        " (short run-up before the drop)"
                    ),
                }
            )
            return
        if in_window.max_bars < wanted:
            not_offered.append(
                {
                    "style": style_name,
                    "bars": wanted,
                    "out_bar": out_start,
                    "in_bar": in_start,
                    "reason": (
                        f"in-window max_bars={in_window.max_bars} < double_drop min_bars={wanted}"
                        " (short run-up before the drop)"
                    ),
                }
            )
            return
        consider(style, wanted, len(_PREFERENCES[parsed]), out_window, in_window)

    def _try_vocal_handoff() -> None:
        """Offer the built stem handoff as an equal-rank extra candidate for each normal window pair."""
        style = STYLES["stem_swap"]
        if not style.available:
            return
        wanted = want_bars or style.default_bars
        rank = len(_PREFERENCES[parsed])
        for out_window in out_windows[:3]:
            for in_window in _in_windows_for(parsed, in_profile, style)[:3]:
                consider(style, wanted, rank, out_window, in_window)

    _try_double_drop()
    _try_vocal_handoff()

    for rank, (style_name, wanted_bars) in enumerate(_wished_preferences(parsed, want_style, want_bars)):
        style = STYLES[style_name]
        if not style.available:
            continue
        for out_window in out_windows[:3]:
            for in_window in _in_windows_for(parsed, in_profile, style)[:3]:
                consider(style, wanted_bars, rank, out_window, in_window)
    if not proposals and "cut" not in {name for name, _bars in _PREFERENCES[parsed]}:
        cut = STYLES["cut"]
        cut_rank = len(_PREFERENCES[parsed])
        for out_window in out_windows[:3]:
            for in_window in _in_windows_for(parsed, in_profile, cut)[:3]:
                consider(
                    cut,
                    1,
                    cut_rank,
                    out_window,
                    in_window,
                    fallback_note=(f"; cut fallback: no preferred blend was eligible (in-window: {in_window.reason})"),
                )
    escape_rank = len(_PREFERENCES[parsed]) + 1
    for style_name, wanted_bars in ESCAPE_STYLES:
        style = STYLES[style_name]
        if not style.available:
            continue
        for out_window in out_windows[:3]:
            for in_window in _in_windows_for(parsed, in_profile, style)[:3]:
                consider(style, wanted_bars, escape_rank, out_window, in_window)
    if not (out_profile.grid_trusted and in_profile.grid_trusted):
        proposals.extend(
            _short_crossfade_fallback(
                out_profile,
                in_profile,
                out_deck=out_deck,
                in_deck=in_deck,
                intent=intent or parsed,
                parsed=parsed,
                min_out_bar=min_out_bar,
                live=live,
                trim=(trim_db, trim_reason),
            )
        )
    ranked_valid = sorted(
        (proposal for proposal in proposals if proposal.validation.ok),
        key=lambda proposal: rank_key(proposal.pair, proposal.score),
        reverse=True,
    )
    wish = _wish_report(want_style, want_bars, ranked_valid, not_offered)
    if wish is not None:
        ranked_valid.sort(key=lambda proposal: not _meets_wish(proposal, want_style, want_bars))
    best = ranked_valid if top is None else ranked_valid[: max(1, top)]
    summaries = [proposal.summary() for proposal in best]
    _attach_confidence(summaries, best, ranked_valid, out_profile, in_profile)
    for summary, proposal in zip(summaries, best, strict=True):
        _attach_key_shift(summary, proposal)
    for row in not_offered:
        rejected.append({**row, "gate": _propose_gate(str(row.get("reason") or ""))})
    for gate in {row["gate"] for row in rejected}:
        if gate not in PROPOSE_GATES:
            raise ValueError(f"unknown propose gate {gate!r}")
    return {
        "intent": parsed,
        "intent_text": intent,
        "out_track": out_profile.stable_id,
        "in_track": in_profile.stable_id,
        "proposals": summaries,
        "considered": len(proposals),
        # D11: window pairs a style could not use, and why (never a silent skip).
        "not_offered": not_offered,
        "rejected": rejected,
        "_valid_proposal_scores": [proposal.score for proposal in ranked_valid],
        "wish": wish,
    }


# ----- a person's wish (AUTOPLAY-16291) -------------------------------------
def _check_wish(want_style: str | None, want_bars: int | None) -> None:
    if want_style is not None and want_style not in STYLES:
        raise ValueError(f"unknown style {want_style!r}; one of {', '.join(STYLES)}")
    if want_bars is not None and want_bars < 1:
        raise ValueError(f"want_bars must be at least 1, got {want_bars}")


def _wished_preferences(parsed: str, want_style: str | None, want_bars: int | None) -> tuple[tuple[str, int], ...]:
    """The intent's preference list, plus each of its styles at the wished length and the wished style when it lacks it."""
    rows = list(_PREFERENCES[parsed])
    if want_bars is not None:
        rows += [(name, want_bars) for name, _bars in _PREFERENCES[parsed]]
    if want_style is not None and want_style not in {name for name, _bars in rows}:
        rows.append((want_style, want_bars or STYLES[want_style].default_bars))
    return tuple(dict.fromkeys(rows))


def _meets_wish(proposal: Proposal, want_style: str | None, want_bars: int | None) -> bool:
    return (want_style is None or proposal.plan.style == want_style) and (
        want_bars is None or proposal.plan.bars == want_bars
    )


def _wish_report(
    want_style: str | None,
    want_bars: int | None,
    ranked_valid: list[Proposal],
    not_offered: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Whether any valid plan meets the wish, and when none does, the planner's own reason."""
    if want_style is None and want_bars is None:
        return None
    met = any(_meets_wish(proposal, want_style, want_bars) for proposal in ranked_valid)
    reason = None
    if not met:
        skipped = [row for row in not_offered if want_style is None or row.get("style") == want_style]
        reason = str(skipped[0].get("reason")) if skipped else "no valid plan with that style and length for this pair"
    return {"style": want_style, "bars": want_bars, "met": met, "reason": reason}


def _short_crossfade_fallback(  # noqa: PLR0913 - keyword-only context of one propose call
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    *,
    out_deck: int,
    in_deck: int,
    intent: str,
    parsed: str,
    min_out_bar: float | None,
    live: dict[str, Any] | None,
    trim: tuple[float, str | None],
) -> list[Proposal]:
    """#10146: the 2-bar unsynced equal-power crossfade at nominal BPM, offered when either grid is untrusted."""
    out_bar = _fallback_out_bar(out_profile, min_out_bar)
    if out_bar is None or in_profile.bars < FALLBACK_CROSSFADE_BARS:
        return []
    out_window = window_at(out_profile, "out", out_bar)
    in_bar = in_profile.transition_in_bar
    in_window = window_at(in_profile, "in", in_bar if in_bar is not None else _fallback_in_bar(in_profile))
    reason = "; ".join(
        f"{side} {profile.grid_note or 'grid not trusted'}"
        for side, profile in (("outgoing", out_profile), ("incoming", in_profile))
        if not profile.grid_trusted
    )
    bars = FALLBACK_CROSSFADE_BARS
    rationale = (
        f"fallback: grid untrusted ({reason}); crossfade over {bars} bars at nominal BPM: leave at bar {out_bar} "
        f"({out_window.label}), enter at bar {in_window.start_bar} ({in_window.label})"
    )
    plan = parse_plan(
        {
            "out": {"deck": out_deck, "track": out_profile.stable_id, "window": {"start_bar": out_bar, "bars": bars}},
            "in": {
                "deck": in_deck,
                "track": in_profile.stable_id,
                "window": {"start_bar": in_window.start_bar, "bars": bars},
                "trim_db": trim[0],
                "trim_reason": trim[1],
            },
            "style": "crossfade",
            "tempo": {"mode": "none"},
            "events": short_crossfade_events(out_deck, in_deck),
            "intent": intent,
            "rationale": rationale,
            "shape": SHAPE_OF_STYLE.get("crossfade"),
        }
    )
    validation = validate_plan(plan, out_profile, in_profile, live=live)
    pair = score_windows(out_profile, in_profile, out_window, in_window, overlap_bars=bars, intent=parsed)
    score = pair.score - _penalty(validation, parsed)
    return [Proposal(plan, validation, pair, score, rationale, fallback=True)]
