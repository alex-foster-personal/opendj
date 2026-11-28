"""B2BBOOTH-60..66: the shared booth's measuring instruments (pure math, captures in, numbers out).

What they measure (private-path-redacted has the bars and how to run them):

- CONTROL LATENCY (primary): a control-laptop input to the AUDIBLE change in the audio laptop's
  output, found in the output signal itself (level step or pitch change), both on one Link clock.
- DISPLAY DRIFT (primary): the control laptop's shown playhead minus the audio laptop's actual
  HEARD position at the same Link instant; "actual" is located in the output signal against the
  track's reference audio, never taken from the engine's own claim.
- CUE / TWO-OUTPUT ALIGNMENT: how much later one render plays a given track frame than the other.
- SCRATCH LAG: a jog burst on the control laptop to the pitch change it causes on the audio laptop.

Inputs are the raw records of the page hook (``booth_tap.js``). The clocks and captures are in
``booth_clock``, what is found in the signal in ``booth_signal``; this module holds the bars, the
instruments and the scoring of one bundle.

Every instrument returns UNKNOWN with the reason when a term it needs is missing (no pings, no
output timestamps, a suspended context, no reference audio, no detectable change), never 0.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from tests.b2b_e2e import booth_clock as bc
from tests.b2b_e2e.booth_clock import (
    Capture,
    Heard,
    LinkBeatRead,
    PageClock,
    Ping,
    Stamp,
    Trip,
    Unknown,
    capture_from_tap,
    clock_stalls,
    cross_offset_us,
    heard,
    link_beat_offset_us,
    link_offset_us,
    output_origin_ms,
    output_origin_track,
    render_origin_ms,
    render_origin_track,
    rtt_ms,
)
from tests.b2b_e2e.booth_signal import (
    LEVEL_WINDOW_MS,
    PITCH_WINDOW_MS,
    PositionFix,
    actual_pos_at,
    change_onset_us,
    heard_positions,
    level_envelope,
    locate_position_frames,
    pilot_track,
    pitch_track,
)

#: Re-exported for the tests and the report: one import gives every instrument piece.
__all__ = [
    "LEVEL_WINDOW_MS",
    "PITCH_WINDOW_MS",
    "Capture",
    "Heard",
    "LinkBeatRead",
    "PageClock",
    "Ping",
    "PositionFix",
    "Stamp",
    "Trip",
    "Unknown",
    "actual_pos_at",
    "capture_from_tap",
    "change_onset_us",
    "clock_stalls",
    "cross_offset_us",
    "heard",
    "heard_positions",
    "level_envelope",
    "link_beat_offset_us",
    "link_offset_us",
    "locate_position_frames",
    "output_origin_ms",
    "output_origin_track",
    "pilot_track",
    "pitch_track",
    "render_origin_ms",
    "render_origin_track",
    "rtt_ms",
]

# ----------------------------------------------------------------------------- bars (contract v2)

#: Control latency p95 must be <= one RTT + this (BOOTH-CONTRACT.md "Control latency").
CONTROL_LATENCY_MARGIN_MS = 50.0
#: Display drift p95: <= target passes, above target warns, above fail fails.
DISPLAY_DRIFT_TARGET_MS = 10.0
DISPLAY_DRIFT_FAIL_MS = 20.0
#: Cue / two-output alignment p95: soft target and fail line (the maintainer: "can stretch a bit").
ALIGNMENT_TARGET_MS = 5.0
ALIGNMENT_FAIL_MS = 20.0
#: Scratch lag must be <= one network delay (RTT / 2) + this (accepted debt, the maintainer Wed 14 Oct).
SCRATCH_MARGIN_MS = 10.0
#: The rate heard positions are located at: the pilot's and the wire's ``pos_frames`` timeline
#: (BOOTH-CONTRACT.md frames are 48 kHz). A capture at another rate is resampled to it first.
REFERENCE_RATE = 48_000
#: More than this share of events/windows UNKNOWN makes the whole instrument UNKNOWN.
MAX_UNKNOWN_SHARE = 0.1

# ----------------------------------------------------------------------------- summaries


@dataclass
class Summary:
    """p50/p95/max over one instrument's readings, its bar and verdict."""

    name: str
    unit: str
    values: list[float]
    unknown: list[str]
    bar: str
    verdict: str
    p50: float | None = None
    p95: float | None = None
    max: float | None = None
    signed_median: float | None = None
    context: dict[str, Any] = field(default_factory=dict)
    #: Link us (audio laptop's clock) of each value, in order: for segmenting a run.
    stamps_us: list[float] = field(default_factory=list)
    #: For per-event instruments, the index of each value's event in the input sequence.
    indices: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "unit": self.unit,
            "n": len(self.values),
            "unknown": len(self.unknown),
            "unknown_reasons": sorted(set(self.unknown))[:10],
            "p50": self.p50,
            "p95": self.p95,
            "max": self.max,
            "signed_median": self.signed_median,
            "bar": self.bar,
            "verdict": self.verdict,
            **self.context,
        }


def summarize(
    name: str,
    values: list[float],
    unknown: list[str],
    *,
    pass_max: float | None,
    fail_max: float | None,
    bar: str,
    context: dict[str, Any] | None = None,
    stamps_us: list[float] | None = None,
    indices: list[int] | None = None,
) -> Summary:
    """Verdict on |value| p95: PASS <= pass_max, WARN up to fail_max, FAIL above. UNKNOWN when
    nothing was measured, too much was not, or the bar itself is unknown (pass_max None)."""
    s = Summary(
        name,
        "ms",
        values,
        unknown,
        bar,
        "UNKNOWN",
        context=dict(context or {}),
        stamps_us=list(stamps_us or []),
        indices=list(indices or []),
    )
    total = len(values) + len(unknown)
    if not values or total == 0 or len(unknown) / total > MAX_UNKNOWN_SHARE or pass_max is None:
        return s
    mags = np.abs(np.array(values))
    s.p50, s.p95, s.max = float(np.percentile(mags, 50)), float(np.percentile(mags, 95)), float(mags.max())
    s.signed_median = float(np.median(values))
    limit = fail_max if fail_max is not None else pass_max
    s.verdict = "PASS" if s.p95 <= pass_max else ("WARN" if s.p95 <= limit else "FAIL")
    return s


# ----------------------------------------------------------------------------- instruments


@dataclass(frozen=True)
class InputEvent:
    """A control-laptop input stamped on its page clock; ``feature`` is what it audibly changes."""

    kind: str
    page_ms: float
    feature: str  # "level" | "pitch"


def control_latency(
    inputs: Sequence[InputEvent],
    control: PageClock,
    audio: Heard,
    rtt: float | None,
    output_latency_ms: float | None = None,
) -> Summary:
    """Input (control page clock -> audio Link clock) to the audible change in the audio output.
    Judged on the TOTAL (what the room hears, BOOTH-CONTRACT.md); ``remote_cost_p95_ms`` also
    reports it less the audio laptop's own output latency (what a local input pays too)."""
    level = level_envelope(audio.pcm, audio.sample_rate)
    pitch = pitch_track(audio.pcm, audio.sample_rate) if any(e.feature == "pitch" for e in inputs) else None
    values, unknown, stamps, indices = [], [], [], []
    for n, e in enumerate(inputs):
        at = float(control.link_us(e.page_ms))
        try:
            onset = change_onset_us(
                audio,
                level if e.feature == "level" else pitch,
                at,
                kind=e.feature,
                window_ms=LEVEL_WINDOW_MS if e.feature == "level" else PITCH_WINDOW_MS,
            )
            values.append((onset - at) / 1000.0)
            stamps.append(at)
            indices.append(n)
        except Unknown as exc:
            unknown.append(str(exc))
    bar_ms = None if rtt is None else rtt + CONTROL_LATENCY_MARGIN_MS
    remote = (
        None
        if output_latency_ms is None or not values
        else float(np.percentile(np.array(values) - output_latency_ms, 95))
    )
    return summarize(
        "control_latency",
        values,
        unknown,
        pass_max=bar_ms,
        fail_max=None,
        bar=f"p95 <= RTT + {CONTROL_LATENCY_MARGIN_MS:.0f} ms" + ("" if bar_ms is None else f" = {bar_ms:.1f} ms"),
        context={"rtt_ms": rtt, "bar_ms": bar_ms, "output_latency_ms": output_latency_ms, "remote_cost_p95_ms": remote},
        stamps_us=stamps,
        indices=indices,
    )


def scratch_lag(
    bursts: Sequence[InputEvent], control: PageClock, audio: Heard, rtt: float | None, output_latency_ms: float = 0.0
) -> Summary:
    """First jog of each burst to the pitch change on the audio laptop, LESS the audio laptop's own
    output latency: the accepted debt is the lag a remote scratch adds over a local one (one network
    delay), and a local scratch pays the output latency too. ``total_p95_ms`` keeps the whole."""
    pitch = pitch_track(audio.pcm, audio.sample_rate)
    values, unknown, stamps, indices = [], [], [], []
    for n, e in enumerate(bursts):
        at = float(control.link_us(e.page_ms))
        try:
            values.append(
                (change_onset_us(audio, pitch, at, kind="pitch", window_ms=PITCH_WINDOW_MS) - at) / 1000.0
                - output_latency_ms
            )
            stamps.append(at)
            indices.append(n)
        except Unknown as exc:
            unknown.append(str(exc))
    bar_ms = None if rtt is None else rtt / 2 + SCRATCH_MARGIN_MS
    total = None if not values else float(np.percentile(np.array(values) + output_latency_ms, 95))
    return summarize(
        "scratch_lag",
        values,
        unknown,
        pass_max=bar_ms,
        fail_max=None,
        bar=f"p95 (less output latency) <= RTT/2 + {SCRATCH_MARGIN_MS:.0f} ms"
        + ("" if bar_ms is None else f" = {bar_ms:.1f} ms"),
        context={"rtt_ms": rtt, "bar_ms": bar_ms, "output_latency_ms": output_latency_ms, "total_p95_ms": total},
        stamps_us=stamps,
        indices=indices,
    )


@dataclass(frozen=True)
class ShownSample:
    page_ms: float
    pos_frames: float


def display_drift(
    shown: Sequence[ShownSample], control: PageClock, fixes: Sequence[PositionFix], sample_rate: float
) -> Summary:
    """Shown playhead minus the HEARD position at the same Link instant (ms of track time)."""
    values, unknown, stamps = [], [], []
    if not shown:
        unknown.append("no shown-playhead samples (window.__odjBoothQuality.shown missing)")
    if not fixes:
        unknown.append("no heard-position fixes (no reference audio, or it never matched)")
    if fixes:
        for s in shown:
            at = float(control.link_us(s.page_ms))
            actual = actual_pos_at(fixes, at)
            if actual is None:
                unknown.append("shown sample outside the located span")
                continue
            values.append((s.pos_frames - actual) / sample_rate * 1000.0)
            stamps.append(at)
    return summarize(
        "display_drift",
        values,
        unknown,
        pass_max=DISPLAY_DRIFT_TARGET_MS,
        fail_max=DISPLAY_DRIFT_FAIL_MS,
        bar=f"p95 <= {DISPLAY_DRIFT_TARGET_MS:.0f} ms target, fail > {DISPLAY_DRIFT_FAIL_MS:.0f} ms",
        stamps_us=stamps,
    )


def alignment(
    main: Sequence[PositionFix], other: Sequence[PositionFix], sample_rate: float, name: str = "cue_alignment"
) -> Summary:
    """How much LATER the other render plays a track frame than the main one (ms), per fix of the
    other render: at one instant, main is at pm and other at po, so other hears frame po when main
    heard it (pm - po) / sr earlier."""
    values, unknown, stamps = [], [], []
    if not main or not other:
        unknown.append("one render has no heard-position fixes")
    for fix in other if main else []:
        pm = actual_pos_at(main, fix.t_us)
        if pm is None:
            unknown.append("fix outside the other render's located span")
            continue
        values.append((pm - fix.pos_frames) / sample_rate * 1000.0)
        stamps.append(fix.t_us)
    return summarize(
        name,
        values,
        unknown,
        pass_max=ALIGNMENT_TARGET_MS,
        fail_max=ALIGNMENT_FAIL_MS,
        bar=f"p95 <= {ALIGNMENT_TARGET_MS:.0f} ms soft target, warn above, fail > {ALIGNMENT_FAIL_MS:.0f} ms",
        stamps_us=stamps,
    )


def unknown_summary(name: str, reason: str, bar: str) -> Summary:
    return Summary(name, "ms", [], [reason], bar, "UNKNOWN")


def report_table(summaries: Sequence[Summary]) -> str:
    """The human table (p50/p95/max per instrument and the RTT it ran under)."""

    def f(v: float | None) -> str:
        return "-" if v is None else f"{v:7.2f}"

    lines = [
        "| instrument      | verdict | n    | unk | p50 ms  | p95 ms  | max ms  | rtt ms  | bar",
        "|-----------------|---------|------|-----|---------|---------|---------|---------|----",
    ]
    for s in summaries:
        rtt = s.context.get("rtt_ms")
        lines.append(
            f"| {s.name:<15} | {s.verdict:<7} | {len(s.values):<4} | {len(s.unknown):<3} | {f(s.p50)} | {f(s.p95)} | "
            f"{f(s.max)} | {f(rtt)} | {s.bar}"
        )
    return "\n".join(lines)


# ----------------------------------------------------------------------------- one bundle -> report

#: What each control input audibly changes. Discrete ops (play/cue/grab) and continuous controls
#: that move a level (fader, EQ kill, filter, xfader, master) read on the level envelope; a jog
#: reads on pitch. A kind not listed is UNKNOWN, never guessed.
FEATURE_OF_INPUT = {
    "fader": "level",
    "eq_kill": "level",
    "eq": "level",
    "filter": "level",
    "xfader": "level",
    "master_gain": "level",
    "play": "level",
    "pause": "level",
    "cue": "level",
    "grab": "level",
    "jog": "pitch",
}


@dataclass
class Bundle:
    """What one instrument run collected, from either source (rig stand-in or real booth pages).

    ``control`` / ``audio``: each page's ``__odjBoothTap.drain()``. ``cross``: how the control
    laptop's Link clock maps to the audio laptop's: ``{"method": "trips", "trips": [...]}`` (ping/pong
    over the booth channel), ``{"method": "link_beats", "a": [...], "b": [...]}`` (two engines' GETs),
    or ``{"method": "same_host"}`` (one host clock: the rig only, asserted by the caller).
    ``cue_tap``: the control page's tap label carrying a headphone cue / second render, if any."""

    control: dict[str, Any]
    audio: dict[str, Any]
    cross: dict[str, Any]
    audio_tap: str | None = None
    cue_tap: str | None = None
    rtt_ms: float | None = None


def _pings_of(drain: dict[str, Any]) -> list[Ping]:
    return [Ping(p["sent_ms"], p["recv_ms"], p["link_us"]) for p in drain.get("pings", [])]


def _tap_named(drain: dict[str, Any], label: str | None, role: str) -> dict[str, Any]:
    taps = [t for t in drain.get("taps", []) if (label is None or t["label"] == label)]
    with_audio = [t for t in taps if t["chunks"]]
    if label is None and len(with_audio) > 1:
        raise Unknown(f"{role}: {len(with_audio)} taps recorded audio; name one ({[t['label'] for t in with_audio]})")
    if not taps:
        raise Unknown(
            f"{role}: no tapped output {'named ' + label if label else ''} (did the page create an AudioContext?)"
        )
    return (with_audio or taps)[0]


def _cross(bundle: Bundle) -> tuple[float, float | None]:
    method = bundle.cross.get("method")
    if method == "trips":
        trips = [Trip(**t) for t in bundle.cross.get("trips", [])]
        return bc.cross_offset_us(trips), bc.rtt_ms(trips)
    if method == "link_beats":
        reads = {k: [LinkBeatRead(**r) for r in bundle.cross.get(k, [])] for k in ("a", "b")}
        return bc.link_beat_offset_us(reads["a"], reads["b"]), bundle.rtt_ms
    if method == "same_host":
        # One host clock under both pages (the rig only; the caller asserts it). RTT still comes
        # from the channel's trips when the bundle carries them.
        trips = [Trip(**t) for t in bundle.cross.get("trips", [])]
        return 0.0, (bc.rtt_ms(trips) if trips else bundle.rtt_ms)
    raise Unknown(f"no cross-laptop clock method (got {method!r})")


BARS = {
    "control_latency": f"p95 <= RTT + {CONTROL_LATENCY_MARGIN_MS:.0f} ms",
    "display_drift": f"p95 <= {DISPLAY_DRIFT_TARGET_MS:.0f} ms target, fail > {DISPLAY_DRIFT_FAIL_MS:.0f} ms",
    "cue_alignment": f"p95 <= {ALIGNMENT_TARGET_MS:.0f} ms soft target, fail > {ALIGNMENT_FAIL_MS:.0f} ms",
    "scratch_lag": f"p95 (less output latency) <= RTT/2 + {SCRATCH_MARGIN_MS:.0f} ms",
}


@dataclass
class _Placed:
    """One bundle's clocks and the audio laptop's heard output, ready for the instruments."""

    control_clock: PageClock
    main: Heard
    rtt: float | None
    output_latency_ms: float


def _place(bundle: Bundle, context: dict[str, Any]) -> _Placed:
    """The clock chain and the main capture; raises Unknown naming the first missing term."""
    cross_us, rtt = _cross(bundle)
    context.update(cross_offset_ms=cross_us / 1000.0, rtt_ms=rtt)
    audio_clock = PageClock(bc.link_offset_us(_pings_of(bundle.audio)))
    control_clock = PageClock(bc.link_offset_us(_pings_of(bundle.control)), cross_us)
    context["control_link_offset_us"] = control_clock.link_offset_us
    capture = capture_from_tap(_tap_named(bundle.audio, bundle.audio_tap, "audio laptop"))
    main = heard(capture, audio_clock)
    out_lat = output_origin_ms(capture.stamps) - render_origin_ms(capture.stamps)
    context["audio_output_latency_ms"] = out_lat
    stalls = clock_stalls(capture.stamps)
    context["audio_clock"] = {k: v for k, v in stalls.items() if k != "at_page_ms"} | {
        "capture_gaps": capture.gaps,
        "rerendered_quanta": capture.rerendered,
    }
    context["audio_stalls_us"] = [float(audio_clock.link_us(ms)) for ms in stalls["at_page_ms"]]
    return _Placed(control_clock, main, rtt, out_lat)


def _event_instruments(bundle: Bundle, placed: _Placed, context: dict[str, Any]) -> dict[str, Summary]:
    """Control latency and scratch lag: per stamped input, found in the audio laptop's output."""
    inputs = bundle.control.get("inputs", [])
    unmapped = sorted({i["kind"] for i in inputs if i["kind"] not in FEATURE_OF_INPUT})
    if unmapped:
        context["unmapped_input_kinds"] = unmapped
    levels = [InputEvent(i["kind"], i["now_ms"], "level") for i in inputs if FEATURE_OF_INPUT.get(i["kind"]) == "level"]
    jogs = [
        InputEvent("jog", i["now_ms"], "pitch")
        for i in inputs
        if i["kind"] == "jog" and (i.get("meta") or {}).get("first")
    ]
    args = (placed.control_clock, placed.main, placed.rtt, placed.output_latency_ms)
    latency = (
        control_latency(levels, *args)
        if levels
        else unknown_summary("control_latency", "no level-changing control inputs stamped", BARS["control_latency"])
    )
    scratch = (
        scratch_lag(jogs, *args)
        if jogs
        else unknown_summary("scratch_lag", "no jog bursts stamped", BARS["scratch_lag"])
    )
    return {"control_latency": latency, "scratch_lag": scratch}


def _cue_alignment(
    bundle: Bundle, placed: _Placed, fixes: list[PositionFix], reference: np.ndarray, context: dict[str, Any]
) -> Summary:
    if bundle.cue_tap is None:
        return unknown_summary("cue_alignment", "no second render (cue tap) in this run", BARS["cue_alignment"])
    try:
        capture = capture_from_tap(_tap_named(bundle.control, bundle.cue_tap, "control laptop cue"))
        stalls = clock_stalls(capture.stamps)["at_page_ms"]
        context["cue_stalls_us"] = [float(placed.control_clock.link_us(ms)) for ms in stalls]
        cue = bc.at_rate(heard(capture, placed.control_clock), REFERENCE_RATE)
        other = heard_positions(cue, reference, hint=lambda t_us: actual_pos_at(fixes, t_us))
        return alignment(fixes, other, REFERENCE_RATE)
    except Unknown as exc:
        return unknown_summary("cue_alignment", str(exc), BARS["cue_alignment"])


def _position_instruments(
    bundle: Bundle, placed: _Placed, reference: np.ndarray | None, context: dict[str, Any]
) -> dict[str, Summary]:
    """Display drift and cue alignment: heard positions located against the reference audio."""
    if reference is None:
        reason = "no reference audio for the playing track: heard position cannot be located"
        return {name: unknown_summary(name, reason, BARS[name]) for name in ("display_drift", "cue_alignment")}
    fixes = heard_positions(bc.at_rate(placed.main, REFERENCE_RATE), reference)
    context["main_position_fixes"] = len(fixes)
    context["capture_rate_hz"] = placed.main.sample_rate
    shown = [ShownSample(s["now_ms"], s["pos_frames"]) for s in bundle.control.get("shown", []) if s["deck"] == 1]
    return {
        "display_drift": display_drift(shown, placed.control_clock, fixes, REFERENCE_RATE),
        "cue_alignment": _cue_alignment(bundle, placed, fixes, reference, context),
    }


def score(bundle: Bundle, reference: np.ndarray | None) -> tuple[list[Summary], dict[str, Any]]:
    """Every instrument over one bundle. A term that cannot be measured makes the instruments
    that need it UNKNOWN with the reason; the others still report."""
    context: dict[str, Any] = {}
    try:
        placed = _place(bundle, context)
    except Unknown as exc:
        return [unknown_summary(name, str(exc), bar) for name, bar in BARS.items()], context
    out = _event_instruments(bundle, placed, context) | _position_instruments(bundle, placed, reference, context)
    for s in out.values():
        s.context.setdefault("rtt_ms", placed.rtt)
    return [out[name] for name in BARS], context
