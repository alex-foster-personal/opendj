"""Mixed In Key's BeatGrid as a cross-check and fallback for the served grid (GRID-MIK-01).

MIK writes an ID3 ``GEOB`` frame, description ``BeatGrid``, whose payload is
base64 JSON ``{"source": "mixedinkey", "tempo": 132.0006, "beats": [1.0076, ...]}``:
one constant tempo and every beat time in seconds. It carries no downbeats.

WHY (measured Wed 4 Nov 2026 on "Viva - The cut", 26 MIK-tagged files present):
folding the kick's 1-4 kHz click around every grid line, MIK's lines sit within
+-3 ms of the kick on every track with a clear kick, while ours land anywhere
from 13 ms late to 23 ms early (Aria by ASCO: kick 12 ms after our line, 1 ms
after MIK's). Our decode, the engine's decode and MIK's beat times share one
time base (the MP3 lead-in trimmed; checked by cross-correlation and by the
fold), so MIK's times are used as stored. Where our own confidence is low MIK
was right too: Capriccio D'inverno, ours 137.69 BPM (two misfit segments,
confidence 0.0), MIK 139.41. MIK is NOT always right: on two tracks it sits
120 to 160 ms off ours while ours is confident and on the kick, which is why
a large disagreement with a confident own grid keeps ours.

THE POLICY (`choose_grid`), for the beatgrid block `/anlz` is about to serve:
  * a rekordbox grid with beats is served as is (the chain is own, rekordbox, MIK);
  * no beats at all (own missing or failed, rekordbox empty): MIK's grid;
  * tempos an octave apart (MIK/ours about 0.5 or 2, within `OCTAVE_TOLERANCE`;
    GRID-OCTAVE-01): OUR tempo and beat density are kept. Half and double are the
    classic MIK and beat-tracker octave error, and ours sits in the genre range
    (D&B 170-180, MIK 87). When MIK's beats land on ours (a subset at the
    octave) our lines move onto MIK's phase, bar numbers kept;
  * tempos more than `MIK_TEMPO_SWAP_MAX` apart, not an octave: ours kept and
    served as ``own_disputed``, the reason naming both tempos (Grey: ours 129.59,
    MIK 93.75), whatever our confidence;
  * own confidence below `MIN_OWN_CONFIDENCE`, tempos within `MIK_TEMPO_SWAP_MAX`:
    MIK's grid, bar numbers anchored on our first downbeat;
  * own constant grid at MIK's tempo, phase within `PHASE_SNAP_MAX_MS`: our grid
    moved onto MIK's phase (bar numbers and everything else kept; the kick
    refinement in `phase_refine`, when it is clear, wins over this);
  * anything else: ours, with the reason stated.
Every outcome names itself in ``grid_source``, ``grid_phase`` + ``grid_source_reason``.

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 parse_mik_beatgrid(): MIK's tempo and beats from GEOB frames.
    [if] a mixedinkey BeatGrid frame is present [then] tempo and beats come back ⛔️ None
    [if] the frame's source is not mixedinkey, or its JSON is not a grid [then] None ⛔️ a guessed grid
    [if] beats do not strictly increase or are too few [then] None ⛔️ a broken grid served
  ✔︎ ✅ 🎯 choose_grid(): own, rekordbox, MIK fallback chain plus MIK phase snap.
    [if] a confident own grid is 11 ms early of MIK at the same tempo [then] own, phase mik, beats moved 11 ms ⛔️ unmoved
    [if] own confidence is 0.0 and its tempo is wrong [then] mik, MIK's tempo and beats ⛔️ own served
    [if] a confident own grid is 160 ms off MIK [then] own kept, reason says so ⛔️ MIK served
    [if] the grid is rekordbox's [then] unchanged ⛔️ MIK applied
    [if] own has no beats and MIK has a grid [then] mik ⛔️ empty grid
    [if] the file has no MIK grid [then] the block is unchanged ⛔️ any change
  ✔︎ ✅ 🎯 GRID-OCTAVE-01: octave and far disagreements never swap the tempo.
    [if] ours is 174.9 at low confidence and MIK 87.5 on every other line [then] 174.9, phase mik ⛔️ 87.5 served
    [if] ours is 129.59 and MIK 93.75 [then] ours, grid_source own_disputed ⛔️ MIK served silently
    [if] ours is 137.69 at confidence 0.0 and MIK 139.41 [then] mik ⛔️ ours kept

-Claude
"""

from __future__ import annotations

import bisect
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path
from typing import Any, Final, Literal

from apps.shared import id3v2
from apps.shared.mik_tags import GeobFrame, mik_geob_json
from apps.shared.state.tempo_pick import TempoPick

# ----------------------------------------------------------------- config

#: Below this own `bpm_confidence` MIK's grid replaces ours. On the 26 measured
#: tracks every own grid under 0.5 was matched or beaten by MIK at the kick.
MIN_OWN_CONFIDENCE: Final = 0.5
#: Same tempo when within this many BPM (MIK writes 132.0007 for a 132 track).
BPM_AGREE_TOLERANCE: Final = 0.05
#: Phase snap window. Measured own-vs-MIK disagreements on confident grids
#: were 2 to 16 ms (MIK right) or 120 to 160 ms (MIK wrong): 25 ms splits them.
PHASE_SNAP_MAX_MS: Final = 25.0
#: Below this the two grids already agree; moving ours would be noise.
PHASE_SNAP_MIN_MS: Final = 3.0
#: MIK's tempo stands in for a low-confidence own fit only within this
#: fraction of ours (Capriccio 1.25 %, A Fifth of Beethoven 1.2 %); further is
#: a disagreement to flag, not a correction (GRID-OCTAVE-01).
MIK_TEMPO_SWAP_MAX: Final = 0.06
#: MIK/ours within this fraction of 0.5 or 2 is an octave disagreement.
OCTAVE_TOLERANCE: Final = 0.03
#: Share of MIK's beats that must land on our lines to lend its phase at the octave.
OCTAVE_SUBSET_MIN_SHARE: Final = 0.8
#: Plausible DJ tempo, and the fewest beats that make a grid.
BPM_RANGE: Final = (40.0, 300.0)
MIN_BEATS: Final = 16
BEATS_PER_BAR: Final = 4

GridSource = Literal["own", "own_disputed", "rekordbox", "mik", "none"]
#: How MIK's tempo relates to ours: within the swap window, an octave apart, or neither.
TempoVerdict = Literal["near", "octave", "disputed"]
#: Where the served lines' phase came from: the fit as stored, MIK's, or the kick (phase_refine).
GridPhase = Literal["fitted", "mik", "kick"]


@dataclass(frozen=True)
class MikBeatGrid:
    tempo: float
    beats: tuple[float, ...]


@dataclass(frozen=True)
class GridChoice:
    source: GridSource
    reason: str
    #: The beats block to serve; the caller's own block when nothing changed.
    block: dict[str, Any]
    #: True when the served grid is MIK's constant line (tempo markers go).
    replaced_by_mik: bool = False
    phase: GridPhase = "fitted"
    #: How far the phase source moved the lines, ms (+ = later).
    phase_shift_ms: float = 0.0
    #: MIK and ours disagree (octave or over 6%) and the user has not picked (GRID-OCTAVE-02).
    disputed: bool = False
    #: Both tempos, ours first, whenever they disagree; empty when they agree.
    alternatives: tuple[tuple[TempoPick, float], ...] = ()


@dataclass(frozen=True)
class TempoRuling:
    """The tempo decision `choose_grid` and the library row both apply (GRID-OCTAVE-01/02)."""

    verdict: TempoVerdict
    #: MIK's tempo (and grid) is served: near and our fit weak, or the user picked it.
    serve_mik_tempo: bool
    disputed: bool
    alternatives: tuple[tuple[TempoPick, float], ...]


# ----------------------------------------------------------------- read


def parse_mik_beatgrid(frames: Sequence[GeobFrame]) -> MikBeatGrid | None:
    """MIK's grid from GEOB ``(mime, filename, description, payload)`` frames, read by `mik_geob_json`."""
    body = mik_geob_json(frames, "BeatGrid")
    if body is None:
        return None
    tempo, beats = body.get("tempo"), body.get("beats")
    if not isinstance(tempo, (int, float)) or not isinstance(beats, list):
        return None
    if not BPM_RANGE[0] <= float(tempo) <= BPM_RANGE[1] or len(beats) < MIN_BEATS:
        return None
    if not all(isinstance(t, (int, float)) for t in beats):
        return None
    times = tuple(float(t) for t in beats)
    if any(b <= a for a, b in pairwise(times)) or times[0] < 0:
        return None
    return MikBeatGrid(tempo=float(tempo), beats=times)


def read_mik_beatgrid(path: Path) -> MikBeatGrid | None:
    """MIK's grid from ``path``'s ID3 tag; None when the file carries none.

    Raises `apps.shared.id3v2.Id3Error` for a tag that cannot be read; the
    caller states that as the outcome rather than serving a guess.
    """
    tag = id3v2.read_tag(path)
    return None if tag is None else parse_mik_beatgrid(tag.geob())


# ----------------------------------------------------------------- policy


def _own_bpms(beats: Sequence[Mapping[str, Any]]) -> set[float]:
    return {float(b["bpm"]) for b in beats if b.get("bpm") is not None}


def phase_offset_ms(ours: Sequence[float], mik: Sequence[float], tempo: float) -> float | None:
    """Median of (MIK beat - our nearest beat), each within half a beat; ms."""
    half = 30.0 / tempo
    deltas: list[float] = []
    j = 0
    for t in ours:
        while j + 1 < len(mik) and abs(mik[j + 1] - t) <= abs(mik[j] - t):
            j += 1
        d = mik[j] - t
        if abs(d) < half:
            deltas.append(d)
    return statistics.median(deltas) * 1000.0 if len(deltas) >= MIN_BEATS else None


def _first_downbeat(beats: Sequence[Mapping[str, Any]]) -> float | None:
    return next((float(b["t"]) for b in beats if int(b["n"]) == 1), None)


def _mik_beats(mik: MikBeatGrid, anchor_s: float | None, *, untrusted: bool) -> list[dict[str, Any]]:
    """MIK's beats with bar numbers counted from the beat at ``anchor_s`` on MIK's line."""
    # Extrapolated on MIK's own line, so an anchor before MIK's first beat
    # still lands on the right beat of the bar (k0 may be negative).
    k0 = 0 if anchor_s is None else round((anchor_s - mik.beats[0]) * mik.tempo / 60.0)
    bpm = round(mik.tempo, 3)
    flag = {"bar_phase_untrusted": True} if untrusted else {}
    return [{"n": (i - k0) % BEATS_PER_BAR + 1, "bpm": bpm, "t": round(t, 5), **flag} for i, t in enumerate(mik.beats)]


def _mik_block(block: Mapping[str, Any], mik: MikBeatGrid, anchor_s: float | None) -> dict[str, Any]:
    """MIK carries no downbeats: with no own downbeat to anchor on, bar 1 is a guess and says so."""
    untrusted = anchor_s is None or bool(block.get("bar_phase_untrusted"))
    beats = _mik_beats(mik, anchor_s, untrusted=untrusted)
    out = {
        k: v
        for k, v in block.items()
        if k not in ("beats", "beat_count", "bpm", "static_grid_untrusted", "bar_phase_untrusted")
    }
    out.update({"status": "ok", "reason": None, "beats": beats, "beat_count": len(beats), "bpm": round(mik.tempo, 2)})
    if untrusted:
        out["bar_phase_untrusted"] = True
    return out


def shifted_block(block: Mapping[str, Any], shift_ms: float) -> dict[str, Any]:
    """``block`` with every beat moved by ``shift_ms``; beats pushed before 0 s go."""
    shift = shift_ms / 1000.0
    beats = [{**b, "t": round(float(b["t"]) + shift, 5)} for b in block["beats"]]
    return {**block, "beats": [b for b in beats if b["t"] >= 0.0], "beat_count": sum(1 for b in beats if b["t"] >= 0.0)}


def own_confidence_is_low(own_confidence: float | None) -> bool:
    """True when MIK's grid stands in for a fitted own grid; unknown counts as low.

    The one rule `/anlz` (`choose_grid`) and the library row's BPM
    (BPM-RESOLVED-01, `track_rows.deck_resolved_bpm`) both read, so they cannot drift.
    """
    return own_confidence is None or own_confidence < MIN_OWN_CONFIDENCE


def compare_tempo(own_bpm: float | None, mik_tempo: float) -> TempoVerdict:
    """MIK's tempo against ours; an unknown own tempo counts as near (GRID-OCTAVE-01)."""
    if own_bpm is None or own_bpm <= 0:
        return "near"
    ratio = mik_tempo / own_bpm
    if abs(ratio - 1.0) <= MIK_TEMPO_SWAP_MAX:
        return "near"
    if any(abs(ratio / octave - 1.0) <= OCTAVE_TOLERANCE for octave in (0.5, 2.0)):
        return "octave"
    return "disputed"


def rule_tempo(
    own_bpm: float | None, mik_tempo: float, *, own_confidence: float | None, pick: TempoPick | None
) -> TempoRuling:
    """One rule for the deck and the library: which tempo serves, and is it disputed."""
    verdict = compare_tempo(own_bpm, mik_tempo)
    if verdict == "near" or own_bpm is None:
        return TempoRuling(verdict, own_confidence_is_low(own_confidence), False, ())
    alternatives: tuple[tuple[TempoPick, float], ...] = (("own", round(own_bpm, 2)), ("mik", round(mik_tempo, 2)))
    return TempoRuling(verdict, pick == "mik", pick is None, alternatives)


def dispute_reason(own_bpm: float, mik_tempo: float) -> str:
    return f"Mixed In Key says {mik_tempo:.2f} BPM, our analysis {own_bpm:.2f} BPM; check the grid"


def own_headline_bpm(block: Mapping[str, Any]) -> float | None:
    """The single tempo our block states (rekordbox-style AverageBpm), else its one beat tempo."""
    if block.get("bpm") is not None:
        return float(block["bpm"])
    bpms = _own_bpms(block.get("beats") or [])
    return next(iter(bpms)) if len(bpms) == 1 else None


def _nearest(sorted_times: Sequence[float], t: float) -> float:
    i = bisect.bisect_left(sorted_times, t)
    return min(sorted_times[max(i - 1, 0) : i + 1], key=lambda c: abs(c - t))


def _octave_choice(block: Mapping[str, Any], mik: MikBeatGrid, own_bpm: float) -> GridChoice:
    """Ours kept at the octave; MIK's phase only when its beats land on our lines."""
    word = "half" if mik.tempo < own_bpm else "double"
    kept = f"Mixed In Key {mik.tempo:.2f} BPM is {word} our {own_bpm:.2f} BPM; our tempo kept"
    ours = [float(b["t"]) for b in block["beats"]]
    if word == "double":
        return GridChoice("own", kept, dict(block))
    half = 30.0 / own_bpm
    inside = [m for m in mik.beats if ours[0] - half <= m <= ours[-1] + half]
    deltas = [m - _nearest(ours, m) for m in inside]
    landed = [d for d in deltas if abs(d) * 1000.0 <= PHASE_SNAP_MAX_MS]
    if len(landed) < MIN_BEATS or len(landed) < OCTAVE_SUBSET_MIN_SHARE * len(deltas):
        return GridChoice("own", f"{kept}; its beats do not land on ours, phase not used", dict(block))
    offset = statistics.median(landed) * 1000.0
    if abs(offset) < PHASE_SNAP_MIN_MS:
        return GridChoice("own", f"{kept}; phases agree ({offset:+.1f} ms)", dict(block))
    return GridChoice(
        "own",
        f"{kept}; moved {offset:+.1f} ms onto its phase",
        shifted_block(block, offset),
        phase="mik",
        phase_shift_ms=round(offset, 1),
    )


def _disagreement_choice(
    block: Mapping[str, Any], mik: MikBeatGrid, own_tempo: float, ruling: TempoRuling, pick: TempoPick | None
) -> GridChoice:
    if ruling.serve_mik_tempo:
        reason = f"you chose Mixed In Key's {mik.tempo:.2f} BPM over our {own_tempo:.2f} BPM"
        return GridChoice("mik", reason, _mik_block(block, mik, _first_downbeat(block["beats"])), True)
    if ruling.verdict == "octave":
        return _octave_choice(block, mik, own_tempo)
    if pick == "own":
        return GridChoice(
            "own", f"you chose our {own_tempo:.2f} BPM over Mixed In Key's {mik.tempo:.2f} BPM", dict(block)
        )
    return GridChoice("own_disputed", dispute_reason(own_tempo, mik.tempo), dict(block))


def choose_grid(  # noqa: PLR0911 -- one return per policy row, read top to bottom
    block: Mapping[str, Any],
    mik: MikBeatGrid | None,
    *,
    own_confidence: float | None,
    has_tempo_changes: bool,
    tempo_pick: TempoPick | None = None,
) -> GridChoice:
    """Which grid to serve for one track. Pure; see the module docstring.

    ``tempo_pick`` is the user's stored choice (`apps.shared.state.tempo_pick`);
    it only matters where the tempos disagree.
    """
    source = str(block.get("source") or "none")
    beats = list(block.get("beats") or [])
    given = dict(block)
    if mik is None:
        return GridChoice(source if beats else "none", "no Mixed In Key BeatGrid in the file", given)  # type: ignore[arg-type]
    if not beats:
        return GridChoice("mik", f"no {source} grid; Mixed In Key's grid served", _mik_block(block, mik, None), True)
    if source == "rekordbox":
        return GridChoice("rekordbox", "rekordbox grid served; Mixed In Key is the fallback after it", given)
    if source != "own":
        raise ValueError(f"beatgrid block names source {source!r}, not own or rekordbox")
    own_tempo = own_headline_bpm(block)
    ruling = rule_tempo(own_tempo, mik.tempo, own_confidence=own_confidence, pick=tempo_pick)
    if ruling.verdict != "near":
        assert own_tempo is not None
        return replace(
            _disagreement_choice(block, mik, own_tempo, ruling, tempo_pick),
            disputed=ruling.disputed,
            alternatives=ruling.alternatives,
        )
    if ruling.serve_mik_tempo:
        stated = "unknown" if own_confidence is None else f"{own_confidence:.2f}"
        return GridChoice(
            "mik",
            f"own grid confidence {stated} is below {MIN_OWN_CONFIDENCE}; Mixed In Key's grid served",
            _mik_block(block, mik, _first_downbeat(beats)),
            True,
        )
    bpms = _own_bpms(beats)
    if has_tempo_changes or len(bpms) != 1:
        return GridChoice("own", "own grid has tempo changes; Mixed In Key's constant grid not applied", given)
    own_bpm = next(iter(bpms))
    if abs(own_bpm - mik.tempo) > BPM_AGREE_TOLERANCE:
        return GridChoice(
            "own", f"own {own_bpm} BPM vs Mixed In Key {mik.tempo:.2f} BPM; confident own grid kept", given
        )
    offset = phase_offset_ms([float(b["t"]) for b in beats], mik.beats, mik.tempo)
    if offset is None:
        return GridChoice("own", "too few beats overlap Mixed In Key's grid to compare phase", given)
    if abs(offset) > PHASE_SNAP_MAX_MS:
        return GridChoice(
            "own",
            f"Mixed In Key's grid is {offset:+.1f} ms off ours, beyond {PHASE_SNAP_MAX_MS:.0f} ms; own kept",
            given,
        )
    if abs(offset) < PHASE_SNAP_MIN_MS:
        return GridChoice("own", f"own grid agrees with Mixed In Key ({offset:+.1f} ms)", given)
    return GridChoice(
        "own",
        f"own grid moved {offset:+.1f} ms onto Mixed In Key's phase",
        shifted_block(block, offset),
        phase="mik",
        phase_shift_ms=round(offset, 1),
    )


__all__ = [
    "BPM_AGREE_TOLERANCE",
    "MIK_TEMPO_SWAP_MAX",
    "MIN_OWN_CONFIDENCE",
    "OCTAVE_TOLERANCE",
    "PHASE_SNAP_MAX_MS",
    "PHASE_SNAP_MIN_MS",
    "GridChoice",
    "GridPhase",
    "MikBeatGrid",
    "TempoRuling",
    "TempoVerdict",
    "choose_grid",
    "compare_tempo",
    "dispute_reason",
    "own_confidence_is_low",
    "own_headline_bpm",
    "parse_mik_beatgrid",
    "phase_offset_ms",
    "read_mik_beatgrid",
    "rule_tempo",
    "shifted_block",
]
