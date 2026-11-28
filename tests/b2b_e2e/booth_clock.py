"""B2BBOOTH-60, 66: the booth instruments' clocks and captures (pure).

The clock chain for a captured frame ``f`` on a page (private-path-redacted):

    heard page ms = f / sample_rate * 1000 + origin(f)     getOutputTimestamp's origin TRACK
    heard Link us = heard page ms * 1000 + page offset       least-RTT ping to the engine
    audio Link us = control Link us + laptop offset          ping/pong or the Link beat timeline

A missing term raises ``Unknown`` naming it; nothing here returns a stand-in 0.
"""

from __future__ import annotations

import base64
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np


class Unknown(Exception):
    """A term an instrument needs is missing or unmeasurable; the message names it."""


# ----------------------------------------------------------------------------- clocks


@dataclass(frozen=True)
class Ping:
    """One bracket of the engine's Link host time with the page clock."""

    sent_ms: float
    recv_ms: float
    link_us: float


def link_offset_us(pings: Sequence[Ping]) -> float:
    """Page ms -> Link us offset from the least-delayed ping (link-session-math.ts's method):
    link_us = page_ms * 1000 + offset."""
    if not pings:
        raise Unknown("no Link-clock pings from this page")
    best = min(pings, key=lambda p: p.recv_ms - p.sent_ms)
    return best.link_us - (best.sent_ms + best.recv_ms) / 2 * 1000.0


@dataclass(frozen=True)
class Trip:
    """One ping/pong between the two laptops, every stamp on its own laptop's Link clock (us):
    A sends at ``a_send``, B receives at ``b_recv`` and answers at ``b_send``, A receives at ``a_recv``."""

    a_send: float
    b_recv: float
    b_send: float
    a_recv: float


def cross_offset_us(trips: Sequence[Trip]) -> float:
    """B's Link clock minus A's, midway between the fastest trip seen EACH way (the partner audio
    ADR's method: the fastest round trip alone wandered 5 ms on a jittery link)."""
    if not trips:
        raise Unknown("no ping/pong trips between the laptops (unpaired?)")
    fastest_ab = min(t.b_recv - t.a_send for t in trips)
    fastest_ba = min(t.a_recv - t.b_send for t in trips)
    return (fastest_ab - fastest_ba) / 2.0


def rtt_ms(trips: Sequence[Trip]) -> float:
    """The median round trip (ms), what "one RTT" in the bars means."""
    if not trips:
        raise Unknown("no ping/pong trips between the laptops: RTT unknown")
    return statistics.median((t.a_recv - t.a_send - (t.b_send - t.b_recv)) / 1000.0 for t in trips)


@dataclass(frozen=True)
class LinkBeatRead:
    """One read-only GET of ``/api/v1/link/clock`` on one engine, bracketed by the caller's clock."""

    sent_s: float
    recv_s: float
    link_now_us: float
    beat: float
    bpm: float


def link_beat_offset_us(a: Sequence[LinkBeatRead], b: Sequence[LinkBeatRead]) -> float:
    """B's Link host clock minus A's from the shared Link beat timeline (real-Mac mode: both
    engines' read-only GETs from a third host). Link keeps every peer's beat at one real instant
    equal, so beat ``bB`` on A's host clock is ``tA + (bB - bA) * 60e6 / bpm``; the offset needs
    no caller timing. The caller's brackets only pick the pair read closest together in time."""
    if not a or not b:
        raise Unknown("no Link clock reads from one of the engines")
    best: tuple[float, float] | None = None
    for ra in a:
        for rb in b:
            if abs(ra.bpm - rb.bpm) > 1e-6:
                continue
            apart = abs((rb.sent_s + rb.recv_s) - (ra.sent_s + ra.recv_s)) / 2
            offset = (rb.link_now_us - ra.link_now_us) - (rb.beat - ra.beat) * 60e6 / ra.bpm
            if best is None or apart < best[0]:
                best = (apart, offset)
    if best is None:
        raise Unknown("the two engines disagree on bpm: not one Link session")
    return best[1]


# ----------------------------------------------------------------------------- captures


@dataclass(frozen=True)
class Stamp:
    ctx_s: float | None
    perf_ms: float | None
    cur_s: float
    now_ms: float
    state: str


@dataclass
class Capture:
    """One tapped sink's recording: contiguous PCM from ``first_frame``, and its clock stamps."""

    label: str
    sample_rate: float
    state: str
    first_frame: int
    pcm: np.ndarray
    stamps: list[Stamp] = field(default_factory=list)
    #: False where the tap recorded nothing (the page's audio thread skipped render quanta).
    valid: np.ndarray | None = None
    gaps: int = 0
    rerendered: int = 0


def capture_from_tap(tap: dict[str, Any]) -> Capture:
    """The tap's drained record -> one Capture on the context's own frame line. Chunks carry their
    absolute audio-clock frame, so a skipped render (the audio thread missed quanta) leaves the
    frame -> time line intact: the missing frames are marked invalid and counted, and nothing that
    touches them is measured."""
    chunks = sorted(tap["chunks"], key=lambda c: c["frame"])
    stamps = [Stamp(s["ctx_s"], s["perf_ms"], s["cur_s"], s["now_ms"], s["state"]) for s in tap["stamps"]]
    if not chunks:
        raise Unknown(f"tap {tap['label']}: no audio recorded (context {tap['state']})")
    decoded = [
        (int(c["frame"]), np.frombuffer(base64.b64decode(c["pcm"]), dtype="<i2").astype(np.float64) / 32767.0)
        for c in chunks
    ]
    first = decoded[0][0]
    total = decoded[-1][0] + len(decoded[-1][1]) - first
    pcm, valid, gaps, expect = np.zeros(total), np.zeros(total, dtype=bool), 0, first
    rerendered = 0
    for frame, part in decoded:
        if frame < expect:
            # Seen on nucbox under load: after a stall the worklet is called again for the last
            # quantum (same currentFrame). The first rendering is the one that played; drop the repeat.
            if frame + len(part) <= expect:
                rerendered += 1
                continue
            raise Unknown(f"tap {tap['label']}: chunks overlap at frame {frame} by more than they hold")
        gaps += frame > expect
        pcm[frame - first : frame - first + len(part)] = part
        valid[frame - first : frame - first + len(part)] = True
        expect = frame + len(part)
    return Capture(tap["label"], float(tap["sample_rate"]), tap["state"], first, pcm, stamps, valid, gaps, rerendered)


#: getOutputTimestamp's origin is not one number for a capture: on a loaded host (nucbox, load 25
#: to 37 on 32 cores, Wed 14 Oct 2026) the audio clock pauses and the origin STEPS by 1 to 11 ms
#: several times a minute (everything after a stall is heard later), and single samples jitter
#: 1 to 3 ms and come straight back. So the origin is a track: a running median of this many
#: stamps (50 ms apart: kills the single-sample spikes, follows a step within ~100 ms),
#: interpolated by context time.
ORIGIN_MEDIAN_STAMPS = 5


def _running_median(values: np.ndarray, k: int) -> np.ndarray:
    half = k // 2
    padded = np.pad(values, half, mode="edge")
    return np.array([np.median(padded[i : i + k]) for i in range(len(values))])


def output_origin_track(stamps: Sequence[Stamp]) -> tuple[np.ndarray, np.ndarray]:
    """(context seconds, page ms at which that context instant is HEARD minus ctx * 1000): from
    getOutputTimestamp, so the output latency is inside it."""
    good = [(s.ctx_s, s.perf_ms - s.ctx_s * 1000.0) for s in stamps if s.ctx_s and s.perf_ms and s.state == "running"]
    if len(good) < ORIGIN_MEDIAN_STAMPS:
        raise Unknown(f"{len(good)} getOutputTimestamp samples from a running context (need {ORIGIN_MEDIAN_STAMPS})")
    ctx, origin = np.array(good).T
    return ctx, _running_median(origin, ORIGIN_MEDIAN_STAMPS)


def render_origin_track(stamps: Sequence[Stamp]) -> tuple[np.ndarray, np.ndarray]:
    """The same track for when a context instant is RENDERED (currentTime against performance.now).
    Only for reports and the mutation check: its difference to the output track is the output latency."""
    good = [(s.cur_s, s.now_ms - s.cur_s * 1000.0) for s in stamps if s.state == "running"]
    if len(good) < ORIGIN_MEDIAN_STAMPS:
        raise Unknown("too few clock stamps from a running context")
    ctx, origin = np.array(good).T
    return ctx, _running_median(origin, ORIGIN_MEDIAN_STAMPS)


def output_origin_ms(stamps: Sequence[Stamp]) -> float:
    return float(np.median(output_origin_track(stamps)[1]))


def render_origin_ms(stamps: Sequence[Stamp]) -> float:
    return float(np.median(render_origin_track(stamps)[1]))


def clock_stalls(stamps: Sequence[Stamp], step_ms: float = 2.0) -> dict[str, Any]:
    """How often and how much the audio clock paused while recording (origin steps up): on the
    audio laptop every stall is heard as a gap and delays everything after it. ``at_page_ms``:
    when each was heard, on the page clock (for flagging readings taken across one)."""
    try:
        ctx_s, origin = output_origin_track(stamps)
    except Unknown as exc:
        return {"stalls": None, "stall_ms": None, "at_page_ms": [], "unknown": str(exc)}
    steps = np.diff(origin)
    big = np.flatnonzero(steps > step_ms)
    return {
        "stalls": len(big),
        "stall_ms": float(steps[big].sum()),
        "at_page_ms": [float(ctx_s[i + 1] * 1000.0 + origin[i + 1]) for i in big],
    }


@dataclass(frozen=True)
class PageClock:
    """One page's clock chain: page ms -> Link us on the AUDIO laptop's Link clock."""

    link_offset_us: float
    cross_offset_us: float = 0.0

    def link_us(self, page_ms: np.ndarray | float) -> np.ndarray | float:
        return np.asarray(page_ms) * 1000.0 + self.link_offset_us + self.cross_offset_us


@dataclass
class Heard:
    """A capture placed on the audio laptop's Link clock. ``knots`` (capture index, Link us) carry
    the origin track; between and beyond them time runs at one sample per sample period."""

    pcm: np.ndarray
    sample_rate: float
    t0_us: float
    valid: np.ndarray | None = None
    knot_index: np.ndarray | None = None
    knot_us: np.ndarray | None = None

    @property
    def dt_us(self) -> float:
        return 1e6 / self.sample_rate

    def _knots(self) -> tuple[np.ndarray, np.ndarray]:
        if self.knot_index is None or self.knot_us is None:
            return np.array([0.0, 1.0]), np.array([self.t0_us, self.t0_us + self.dt_us])
        return self.knot_index, self.knot_us

    def time_at(self, index: float) -> float:
        ki, kt = self._knots()
        if index <= ki[0]:
            return float(kt[0] + (index - ki[0]) * self.dt_us)
        if index >= ki[-1]:
            return float(kt[-1] + (index - ki[-1]) * self.dt_us)
        return float(np.interp(index, ki, kt))

    def index_at(self, t_us: float) -> float:
        ki, kt = self._knots()
        if t_us <= kt[0]:
            return float(ki[0] + (t_us - kt[0]) / self.dt_us)
        if t_us >= kt[-1]:
            return float(ki[-1] + (t_us - kt[-1]) / self.dt_us)
        return float(np.interp(t_us, kt, ki))

    def all_valid(self, lo: int, hi: int) -> bool:
        return self.valid is None or bool(self.valid[max(0, lo) : hi].all())


def heard(capture: Capture, clock: PageClock) -> Heard:
    """Place a capture on the audio laptop's Link clock through the output-timestamp origin track."""
    if capture.state != "running":
        raise Unknown(f"tap {capture.label}: context {capture.state}, not running")
    ctx_s, origin = output_origin_track(capture.stamps)
    index = ctx_s * capture.sample_rate - capture.first_frame
    keep = np.concatenate([[True], np.diff(index) > 0])  # strictly increasing knots
    index, origin = index[keep], origin[keep]
    page_ms = (capture.first_frame + index) / capture.sample_rate * 1000.0 + origin
    knot_us = np.maximum.accumulate(np.asarray(clock.link_us(page_ms), dtype=float))
    t0 = float(clock.link_us(capture.first_frame / capture.sample_rate * 1000.0 + float(np.interp(0.0, index, origin))))
    return Heard(capture.pcm, capture.sample_rate, t0, capture.valid, index, knot_us)


def at_rate(track: Heard, rate: float) -> Heard:
    """The same heard capture at ``rate`` samples per second (B2BBOOTH-104). A page's AudioContext
    runs at its output device's rate (44.1 kHz on the rig's sound server, either rate on a Mac),
    while positions are located in a reference at the wire's rate; resampled here by FFT (band
    limited, so the 2-12 kHz locator band is untouched), with the knots and the valid mask carried
    over. The same object when the rate already matches."""
    if track.sample_rate == rate:
        return track
    ratio = rate / track.sample_rate
    n = len(track.pcm)
    m = round(n * ratio)
    spectrum = np.fft.rfft(track.pcm)
    out = np.zeros(m // 2 + 1, dtype=complex)
    keep = min(len(spectrum), len(out))
    out[:keep] = spectrum[:keep]
    pcm = np.fft.irfft(out, m) * (m / n)
    valid = None
    if track.valid is not None:
        valid = track.valid[np.minimum((np.arange(m) / ratio).astype(int), n - 1)]
    knot_index = None if track.knot_index is None else track.knot_index * ratio
    return Heard(pcm, rate, track.t0_us, valid, knot_index, track.knot_us)
