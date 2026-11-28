"""B2BBOOTH-60, 62..64: what the booth instruments find in a captured signal (pure): level and
pitch onsets, heard track positions, and the pilot track they read best.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from tests.b2b_e2e.booth_clock import Heard, Unknown

# ----------------------------------------------------------------------------- detector knobs

#: Level envelope: centered sliding MEAN SQUARE over this window. 1 ms holds whole periods of the
#: rig's 1 kHz pilot tone (no ripple). Mean square, not RMS: for a step from A to B its halfway
#: value (A^2 + B^2) / 2 falls exactly on the step whatever A and B are, so the onset is unbiased.
LEVEL_WINDOW_MS = 1.0
#: A level change smaller than this ratio (dB) between before and after is "no audible change".
MIN_LEVEL_CHANGE_DB = 6.0
#: Pitch: instantaneous frequency of the band around the pilot, smoothed over this window.
PITCH_BAND_HZ = (600.0, 2400.0)
PITCH_WINDOW_MS = 1.0
#: A pitch change smaller than this (Hz) is "no audible change" (the pilot's own pitch noise
#: peaks near 40 Hz at a 1 ms window).
MIN_PITCH_CHANGE_HZ = 80.0
#: Baseline window before an input, and how long after it a change is searched for.
PRE_MS = 60.0
SEARCH_MS = 600.0
#: Position location: capture windows this long, located against the reference within +-search.
LOCATE_WINDOW_MS = 100.0
LOCATE_SEARCH_MS = 400.0


# ----------------------------------------------------------------------------- features + onsets


def level_envelope(pcm: np.ndarray, sample_rate: float, window_ms: float = LEVEL_WINDOW_MS) -> np.ndarray:
    """Centered sliding mean square (no group delay)."""
    w = max(1, round(window_ms * sample_rate / 1000.0))
    return np.convolve(pcm * pcm, np.ones(w) / w, mode="same")


def _analytic(x: np.ndarray, sample_rate: float, band: tuple[float, float]) -> np.ndarray:
    n = len(x)
    spec = np.fft.fft(x - x.mean())
    freqs = np.fft.fftfreq(n, 1.0 / sample_rate)
    keep = (freqs >= band[0]) & (freqs <= band[1])
    return np.fft.ifft(np.where(keep, 2.0 * spec, 0.0))


def pitch_track(pcm: np.ndarray, sample_rate: float, window_ms: float = PITCH_WINDOW_MS) -> np.ndarray:
    """Instantaneous frequency (Hz) of the pilot band, centered smoothing."""
    phase = np.unwrap(np.angle(_analytic(pcm, sample_rate, PITCH_BAND_HZ)))
    inst = np.diff(phase, prepend=phase[0]) * sample_rate / (2 * np.pi)
    w = max(1, round(window_ms * sample_rate / 1000.0))
    return np.convolve(inst, np.ones(w) / w, mode="same")


def change_onset_us(
    track: Heard, feature: np.ndarray, after_us: float, *, kind: str, window_ms: float = LEVEL_WINDOW_MS
) -> float:
    """Link time of the first audible change after ``after_us``: where the feature first crosses
    halfway from its pre-input baseline to its largest SUSTAINED departure (5 ms average, so one
    noisy sample cannot be the change) in the search window, linearly interpolated between samples.
    ``kind`` is "level" (mean square, floor in dB) or "pitch" (Hz). The search starts one feature
    window before the input, because a centered window starts moving half a window early: a
    zero-latency change must read 0, not UNKNOWN."""
    sr = track.sample_rate
    i0 = int(np.floor(track.index_at(after_us)))
    pre = int(PRE_MS * sr / 1000.0)
    span = int(SEARCH_MS * sr / 1000.0)
    lead = max(2, round(window_ms * sr / 1000.0))
    edge = int(5 * sr / 1000.0)  # the envelope's own edge effects at the capture ends
    if i0 - pre < edge or i0 + span > len(feature) - edge:
        raise Unknown(
            f"input at {after_us:.0f} us is not inside the capture with {PRE_MS:.0f}/{SEARCH_MS:.0f} ms margins"
        )
    if not track.all_valid(i0 - pre - edge, i0 + span + edge):
        raise Unknown("the audio thread skipped render quanta around this input (capture gap)")
    base = float(np.median(feature[i0 - pre : i0 - lead]))
    after = feature[i0 - lead : i0 + span]
    sustained = np.convolve(after - base, np.ones(int(5 * sr / 1000.0)) / int(5 * sr / 1000.0), mode="same")
    peak = float(sustained[np.argmax(np.abs(sustained))])
    if kind == "level":
        size = abs(10 * np.log10(max(base + peak, 1e-12) / max(base, 1e-12)))
        floor = MIN_LEVEL_CHANGE_DB
    elif kind == "pitch":
        size, floor = abs(peak), MIN_PITCH_CHANGE_HZ
    else:
        raise ValueError(f"unknown feature kind {kind!r}")
    if size < floor:
        raise Unknown(f"no audible {kind} change within {SEARCH_MS:.0f} ms (largest {size:.1f}, floor {floor})")
    half = base + peak / 2
    beyond = (after - half) * np.sign(peak) >= 0
    k = int(np.argmax(beyond))
    if k == 0:
        raise Unknown(
            f"{kind} already changed before the input instant: the input stamp is late or the change was early"
        )
    y0, y1 = after[k - 1], after[k]
    frac = (half - y0) / (y1 - y0) if y1 != y0 else 0.0
    return track.time_at(i0 - lead + k - 1 + frac)


# ----------------------------------------------------------------------------- position


#: Position fixes use the NORMALIZED cross-correlation of the 2..12 kHz band: the pilot tone (and
#: a track's bass and kick) are filtered out, so its periodicity cannot win; what is left is the
#: noise bed / the track's broadband top end, which matches at exactly one lag. A clean capture
#: reads ~1.0, an unrelated signal ~4 / sqrt(window samples) (0.06 for 100 ms).
#: Narrowed to 2..4 kHz for the REAL engine (B2BBOOTH-104, Thu 15 Oct 2026): every deck plays
#: through the Signalsmith stretch, whose sub-millisecond phase dispersion across 2..12 kHz drags
#: the wide band's match to ~0.53 (at the 0.5 floor, half the windows lost) while each octave
#: alone still reads 0.77..0.91, 2..4 kHz the best, with band-to-band position offsets under 0.6 ms.
LOCATE_BAND_HZ = (2000.0, 4000.0)
LOCATE_MIN_NCC = 0.5
LOCATE_MIN_RATIO = 1.5


def _band(x: np.ndarray, n: int, sample_rate: float) -> np.ndarray:
    spec = np.fft.rfft(x - x.mean(), n)
    freqs = np.fft.rfftfreq(n, 1.0 / sample_rate)
    return np.where((freqs >= LOCATE_BAND_HZ[0]) & (freqs <= LOCATE_BAND_HZ[1]), spec, 0.0)


def locate_position_frames(
    reference: np.ndarray, window: np.ndarray, guess_frames: float | None, sample_rate: float
) -> tuple[float, float] | None:
    """Where in ``reference`` the captured ``window`` starts (frames, sub-sample) and its match
    (NCC); None when it does not match (UNKNOWN). Searches +-LOCATE_SEARCH_MS around ``guess``, or
    the whole reference when there is no guess."""
    if guess_frames is None:
        lo, hi = 0, len(reference)
    else:
        search = int(LOCATE_SEARCH_MS * sample_rate / 1000.0)
        g = round(guess_frames)
        lo, hi = max(0, g - search), min(len(reference), g + len(window) + search)
    m = len(window)
    if hi - lo < m + 2 or m < 1024:
        return None
    seg = reference[lo:hi]
    n = 1 << int(np.ceil(np.log2(len(seg) + m)))
    seg_f, win_f = _band(seg, n, sample_rate), _band(window, n, sample_rate)
    seg_b = np.fft.irfft(seg_f, n)[: len(seg)]
    win_b = np.fft.irfft(win_f, n)[:m]
    # c[d] = sum_j seg_b[j + d] * win_b[j], d in 0 .. len(seg) - m; normalized by both energies.
    corr = np.fft.irfft(seg_f * np.conj(win_f), n)[: len(seg) - m + 1]
    energy = np.concatenate([[0.0], np.cumsum(seg_b * seg_b)])
    local = energy[m:] - energy[:-m]
    ncc = corr / np.sqrt(np.maximum(local[: len(corr)], 1e-18) * max(float(np.dot(win_b, win_b)), 1e-18))
    best = int(np.argmax(ncc))
    peak = float(ncc[best])
    exclude = int(3 * sample_rate / 1000.0)
    others = np.concatenate([ncc[: max(0, best - exclude)], ncc[best + exclude + 1 :]])
    ratio = peak / max(float(others.max()), 1e-12) if len(others) else float("inf")
    if peak < LOCATE_MIN_NCC or ratio < LOCATE_MIN_RATIO:
        return None
    frac = 0.0
    if 0 < best < len(ncc) - 1:
        y0, y1, y2 = ncc[best - 1], ncc[best], ncc[best + 1]
        denom = y0 - 2 * y1 + y2
        frac = 0.5 * (y0 - y2) / denom if denom != 0 else 0.0
    return lo + best + frac, peak


@dataclass(frozen=True)
class PositionFix:
    t_us: float
    pos_frames: float


def heard_positions(
    track: Heard,
    reference: np.ndarray,
    *,
    step_ms: float = LOCATE_WINDOW_MS,
    hint: Callable[[float], float | None] | None = None,
) -> list[PositionFix]:
    """The track position actually HEARD at a series of Link instants, located in the signal
    itself (no claim from the page or engine is used): the first window is searched over the whole
    reference, every later one around the last fix carried forward at rate 1. Windows that do not
    match (silence, a scratch, another track) give no fix.

    ``hint`` (B2BBOOTH-104): until the first fix, search +-LOCATE_SEARCH_MS around ``hint(t_us)``
    instead of the whole reference, and skip a window it has no guess for. The second render's
    hint is the FIRST render's located position at the same instant (signal-derived too): a render
    that does not match then costs one local search per window, not one whole-track search (a
    240 s pilot took about 15 s per miss on the loaded rig host, and a trimming render misses)."""
    sr = track.sample_rate
    n = int(step_ms * sr / 1000.0)
    fixes: list[PositionFix] = []
    for start in range(0, len(track.pcm) - n, n):
        if not track.all_valid(start, start + n):
            continue
        t = track.time_at(start)
        if fixes:
            guess: float | None = fixes[-1].pos_frames + (t - fixes[-1].t_us) / track.dt_us
        elif hint is not None:
            guess = hint(t)
            if guess is None:
                continue
        else:
            guess = None
        found = locate_position_frames(reference, track.pcm[start : start + n], guess, sr)
        if found is not None:
            fixes.append(PositionFix(t, found[0]))
    return fixes


def actual_pos_at(fixes: Sequence[PositionFix], t_us: float, max_gap_us: float = 250_000.0) -> float | None:
    """Heard position at ``t_us`` by linear interpolation between the two nearest fixes."""
    times = np.array([f.t_us for f in fixes])
    k = int(np.searchsorted(times, t_us))
    if k == 0 or k >= len(fixes):
        return None
    a, b = fixes[k - 1], fixes[k]
    if b.t_us - a.t_us > max_gap_us:
        return None
    return a.pos_frames + (b.pos_frames - a.pos_frames) * (t_us - a.t_us) / (b.t_us - a.t_us)


# ----------------------------------------------------------------------------- the pilot track

#: The pilot track the instruments read best: a steady 1 kHz tone (level and pitch changes are
#: unambiguous in it) over a seeded white-noise bed 16 dB down (broadband, so a 100 ms window of it
#: locates its own position in the track to a fraction of a sample). The rig's stand-in pages play
#: it; for a real-booth run, import it as a track (``scripts/booth_alignment_report.py pilot``).
PILOT_HZ = 1000.0
PILOT_AMP = 0.3
PILOT_NOISE = 0.05
PILOT_SEED = 6060


def pilot_track(seconds: float, sample_rate: float = 48_000.0, seed: int = PILOT_SEED) -> np.ndarray:
    n = int(seconds * sample_rate)
    t = np.arange(n) / sample_rate
    return PILOT_AMP * np.sin(2 * np.pi * PILOT_HZ * t) + PILOT_NOISE * np.random.default_rng(seed).standard_normal(n)
