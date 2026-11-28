"""``stem_swap`` with the ``vocal_handoff`` variant: duck the outgoing vocals before the incoming's sing.

The crossfade lane is the gated crossfade every parametric style builds (D11, D12). On top of it, when the two
vocal maps overlap by more than ``VOCAL_OVERLAP_MAX_S`` inside the window, the outgoing deck's ``stem_vocals``
falls 1 to 0 equal-power over ``DUCK_BEATS``, ending one beat before the incoming's first vocal bar
(private-path-redacted, sections 3 and 5; decision 4: a
full mute, not a tuck). At or under the limit the plan is the crossfade alone: no stem event at all.
"""

from __future__ import annotations

from dataclasses import dataclass

from apps.autodj.profile import VOCAL_BAR_THRESHOLD, TrackProfile
from apps.autodj.styles import CURVE_SEGMENTS, DEFAULT_FADE_SHAPE, Builder, Event, _chain, _gain, _set

#: The duck: an equal-power fall over this many beats (spec 08 section 3, ``duck_beats``).
DUCK_BEATS = 4
#: Vocal overlap the crossfade alone may carry; above it the outgoing vocals are ducked (``vocal_overlap_max_s``).
VOCAL_OVERLAP_MAX_S = 2.0
#: One beat on the plan's bar clock (4/4, as ``TrackProfile.bar_s`` is).
_BEAT_BARS = 0.25


@dataclass(frozen=True)
class VocalCue:
    """What the duck needs from the pair, on the plan's bar clock (bar 0 = the outgoing window's first bar)."""

    #: Seconds both decks carry vocals inside the window.
    overlap_s: float
    #: The plan bar the incoming's first vocal bar starts on, None when it has none inside the window.
    in_first_vocal_bar: float | None


def vocal_cue(
    out_profile: TrackProfile, in_profile: TrackProfile, out_start: int, in_start: int, bars: int
) -> VocalCue:
    """The pair's vocal overlap over ``bars`` from the two window starts, counted as the scorer counts a clash."""
    # Imported here: scoring reaches styles through plan, and styles builds this module's builder at import.
    from apps.autodj.scoring import _clashes

    clash_bars, _bass = _clashes(out_profile, in_profile, out_start, in_start, bars)
    series = in_profile.bar_vocals or ()
    first = next(
        (
            float(offset)
            for offset in range(bars)
            if 1 <= in_start + offset <= len(series) and series[in_start + offset - 1] >= VOCAL_BAR_THRESHOLD
        ),
        None,
    )
    return VocalCue(overlap_s=(clash_bars or 0) * out_profile.bar_s, in_first_vocal_bar=first)


def _duck(out_deck: int, first_vocal_bar: float, bars: int) -> list[Event]:
    end = first_vocal_bar - _BEAT_BARS
    start = end - DUCK_BEATS * _BEAT_BARS
    if start < 0:
        raise ValueError(
            f"vocal_handoff needs {DUCK_BEATS + 1} beats before the incoming's first vocal bar, bar {first_vocal_bar:g}"
        )
    steps = [_gain(DEFAULT_FADE_SHAPE, k / CURVE_SEGMENTS, rising=False) for k in range(1, CURVE_SEGMENTS + 1)]
    return [
        _set(start, out_deck, "stem_vocals", 1.0),
        *_chain(out_deck, "stem_vocals", start, end - start, steps),
        # The next track loaded on the outgoing deck must not start with its vocals muted.
        _set(bars, out_deck, "stem_vocals", 1.0),
    ]


def vocal_handoff_builder(crossfade: Builder) -> Builder:
    """``crossfade``'s events, plus the outgoing vocal duck when ``vocals`` says the overlap needs one."""

    def build(
        bars: int, out_deck: int, in_deck: int, hit_bar: float | None = None, /, *, vocals: VocalCue | None = None
    ) -> list[Event]:
        events = crossfade(bars, out_deck, in_deck, hit_bar)
        if vocals is None or vocals.overlap_s <= VOCAL_OVERLAP_MAX_S or vocals.in_first_vocal_bar is None:
            return events
        return [*events, *_duck(out_deck, vocals.in_first_vocal_bar, bars)]

    return build
