"""Build the Denon DJ SC LIVE 4 practice-replica layout pair (ADR-0137, epic #9366).

Writes tools/deck-diagrams/devices/sc-live-4/panel.reference.json (the measurement of record,
raw trace) and panel.json (the same trace normalised for the renderer). The pixel tables `_PX_*`
below are the single source of position truth.

Sources (public and official, nothing else):
- Panel size 719 x 404 mm (W x D): "User Guide - PRIME 4, PRIME 4+, PRIME 2, PRIME GO, PRIME GO+,
  SC LIVE 4, SC LIVE 2" v4.2.0 RevB, page 104, SC LIVE 4 Technical Specifications, Dimensions
  (width x depth x height) 71.9 x 40.4 x 9.9 cm. sha256 of the PDF in
  docs/controller/research/SC-LIVE-4-User-Guide.md.
- Control names and callout numbers (`fig`): the same guide, pages 23 to 26, "SC LIVE 4 > Top Panel".
- Positions: page 23 of that guide is a vector drawing. It was rendered once at 300 dpi
  (2481 x 3509 px, PyMuPDF 2.1 / MuPDF 1.28.6, `page.get_pixmap(dpi=300, alpha=False)`); every
  `_PX_*` row is the inclusive pixel box of a control on that render. Boxes were read from the
  drawing's own vector primitives wherever the control is a closed path (knobs and round buttons:
  the largest polygon circle of the knob body; buttons and pads: the closed rounded rectangle, or
  the box between its nearest hairline sides where the outline is drawn as separate strokes;
  faders: the travel-slot hairlines for the y extent and the cap grips for the x extent;
  crossfader: slot x extent with cap height). Thirteen controls drawn as arcs or switch glyphs
  with no closed path (BACK, FWD, LOAD x2, the four crossfader-assign switches, SPEAKER, SPLIT CUE
  and three PITCH BEND halves) were read off a 25 px/pt ruled zoom of the same render
  (`_MANUAL_IDS`); ch1's assign switch is half hidden by callout 14, so its x is the ch1 knob
  column centre with the width of the three visible switches. The jog is its outer platter ring.
- Calibration: the footprint hairlines of the drawing span 44.28..554.94 pt in x and
  106.50..393.54 pt in y (the raised screen housing included). Against the published 719 x 404 mm
  the two axes agree to 0.04 percent (1.4080 and 1.4075 mm/pt), recorded as separate x and y
  scales over the same box in render pixels. The guide, the render and every crop stay out of
  the repo (manufacturer copyright): only numbers are committed.
- Wires: Denon DJ publishes no MIDI message list for the SC LIVE 4 (the Engine DJ community
  thread "Midi specification sc live 4" confirms none exists), so every `midi` wire here is a
  PLACEHOLDER on channel 16 that exists only to join a control to its hint in
  apps/webui/frontend/src/lib/rb/midi/maps/sc-live-4.ts. SC_LIVE_4_MAP binds nothing and is not
  in DEVICE_MAP_REGISTRY; the replica is inert end to end. No wire is a claim about the hardware.

Normalisation (panel.json only): centres snapped to 0.5 mm, sizes to whole mm, and row or
column mates (same control type, centres within 1.5 mm) placed on one line.

Run: uv run --locked python tools/deck-diagrams/scripts/build_sc_live_4_panel.py
     uv run --locked python tools/deck-diagrams/scripts/build_sc_live_4_panel.py --print-ts-hints
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from sc_live_4_model import (  # noqa: E402, F401  # re-exported: the model stays importable from the builder
    _MANUAL_IDS,
    _PX,
    _PX_DECK_1,
    _PX_DECK_2,
    _PX_GLOBAL,
    _PX_MIXER,
    _PX_REPEAT,
    ALIGN_TOL_MM,
    DEVICE_DIR,
    IMAGE_PX,
    MM_PER_PX,
    PANEL_D_MM,
    PANEL_OUT,
    PANEL_PX,
    PANEL_W_MM,
    PLACEHOLDER_CH,
    REFERENCE_OUT,
    REPEAT_SPREAD_MM,
    SOURCE_IMAGE_SHA256,
    SOURCE_PDF_SHA256,
    TRACE,
    Control,
    Wire,
    _mm_box,
)

# ----------------------------------------------------------------- controls

_CONTINUOUS = {"knob", "fader", "crossfader", "encoder", "jog"}


class _Wires:
    """Placeholder wires: channel 16, notes for buttons and pads, CCs for continuous controls,
    numbered in build order. They exist only so a panel control can be joined to its hint."""

    def __init__(self) -> None:
        self.note = 0
        self.cc = 0

    def next(self, typ: str) -> Wire:
        if typ in _CONTINUOUS:
            self.cc += 1
            return Wire(PLACEHOLDER_CH, "cc", self.cc - 1)
        self.note += 1
        return Wire(PLACEHOLDER_CH, "note", self.note - 1)


Row = tuple[str, str, str, str, str]  # suffix, fig, type, label, does


def _deck_rows(deck: int) -> list[Row]:
    alt = deck + 2
    return [
        (
            "auto-loop",
            "54",
            "encoder",
            "AUTO LOOP",
            f"Turn for the auto loop size, press to toggle the loop; with SHIFT, move it (deck {deck})",
        ),
        ("loop-in", "55", "button", "IN", f"Set the loop in point; with SHIFT, adjust it (deck {deck})"),
        ("loop-out", "55", "button", "OUT", f"Set the loop out point; with SHIFT, adjust it (deck {deck})"),
        ("censor", "46", "button", "CENSOR", f"Censor while held; with SHIFT, reverse playback (deck {deck})"),
        ("deck", "34", "button", "DECK", f"Switch this hardware deck between deck {deck} and deck {alt}"),
        (
            "track-skip-back",
            "35",
            "button",
            "TRACK SKIP <",
            f"Previous track or back to the start; with SHIFT, search backward (deck {deck})",
        ),
        ("track-skip-fwd", "36", "button", "TRACK SKIP >", f"Next track; with SHIFT, search forward (deck {deck})"),
        (
            "beat-jump-back",
            "37",
            "button",
            "BEAT JUMP <",
            f"Jump back by the beat jump size; with SHIFT, smaller size (deck {deck})",
        ),
        (
            "beat-jump-fwd",
            "37",
            "button",
            "BEAT JUMP >",
            f"Jump forward by the beat jump size; with SHIFT, larger size (deck {deck})",
        ),
        (
            "cue",
            "38",
            "button",
            "CUE",
            f"Return to the cue point and stop; with SHIFT, set the cue point (deck {deck})",
        ),
        (
            "play-pause",
            "39",
            "button",
            "PLAY/PAUSE",
            f"Play or pause; with SHIFT, stutter-play from the cue point (deck {deck})",
        ),
        ("vinyl", "40", "button", "VINYL", f"Toggle vinyl mode on the platter (deck {deck})"),
        ("sync", "41", "button", "SYNC", f"Toggle sync (deck {deck})"),
        (
            "key-sync",
            "42",
            "button",
            "KEY SYNC",
            f"Hold to key sync to the playing track; with SHIFT, reset the key (deck {deck})",
        ),
        ("jog", "32", "jog", "PLATTER", f"Touch-sensitive platter: scratch in vinyl mode, else nudge (deck {deck})"),
        ("tempo", "43", "fader", "PITCH", f"Pitch fader (deck {deck})"),
        ("slip", "45", "button", "SLIP", f"Toggle slip mode; with SHIFT, beat grid edit (deck {deck})"),
        ("shift", "47", "button", "SHIFT", f"Hold for the secondary function of other controls (deck {deck})"),
        ("hot-cue", "49", "button", "HOT CUE", f"Pad mode: hot cue, press again for stems (deck {deck})"),
        ("loop", "50", "button", "LOOP", f"Pad mode: manual loop, press again for auto loop (deck {deck})"),
        ("roll", "51", "button", "ROLL", f"Pad mode: roll; with SHIFT, sampler (deck {deck})"),
        ("slicer", "52", "button", "SLICER", f"Pad mode: slicer, press again for slicer loop (deck {deck})"),
        ("param-prev", "53", "button", "PARAMETER <", f"Pad mode parameter down (deck {deck})"),
        ("param-next", "53", "button", "PARAMETER >", f"Pad mode parameter up (deck {deck})"),
        *[
            (f"pad-{i}", "48", "pad", f"PAD {i}", f"Performance pad {i} in the active pad mode (deck {deck})")
            for i in range(1, 9)
        ],
        (
            "pitch-bend-minus",
            "44",
            "button",
            "PITCH BEND -",
            f"Hold to slow the track momentarily; with SHIFT, pitch range (deck {deck})",
        ),
        (
            "pitch-bend-plus",
            "44",
            "button",
            "PITCH BEND +",
            f"Hold to speed the track momentarily; with SHIFT, pitch range (deck {deck})",
        ),
    ]


def _channel_rows(ch: int) -> list[Row]:
    return [
        ("level", "9", "knob", "LEVEL", f"Channel gain (channel {ch})"),
        ("eq-high", "11", "knob", "HIGH", f"EQ high band (channel {ch})"),
        ("eq-mid", "11", "knob", "MID", f"EQ mid band (channel {ch})"),
        ("eq-low", "11", "knob", "LOW", f"EQ low band (channel {ch})"),
        ("sweep-fx", "26", "knob", "SWEEP FX", f"Amount of the selected sweep effect (channel {ch})"),
        ("cue", "12", "button", "CUE", f"Headphone cue for this channel (channel {ch})"),
        ("fader", "13", "fader", "CH FADER", f"Channel volume (channel {ch})"),
        (
            "xf-assign",
            "14",
            "button",
            "XF ASSIGN",
            f"Slide switch: route the channel to crossfader side A, thru, or B (channel {ch})",
        ),
    ]


_GLOBAL_ROWS: list[tuple[str, str, str, str, str, str]] = [  # id, fig, type, label, does, section
    ("crossfader", "15", "crossfader", "CROSSFADER", "Mix between crossfader sides A and B", "mixer"),
    ("main-vol", "16", "knob", "MAIN VOL", "Main output level", "mixer"),
    ("speaker", "18", "button", "SPEAKER", "Slide switch: mute or unmute the internal speakers", "mixer"),
    ("speaker-booth-level", "19", "knob", "SPEAKER/BOOTH LEVEL", "Internal speaker and booth output level", "mixer"),
    ("mic1-level", "21", "knob", "MIC 1 LEVEL", "Microphone 1 input level", "mixer"),
    ("talkover-1", "20", "button", "TALKOVER 1", "Talkover on or off for microphone 1", "mixer"),
    ("mic2-level", "21", "knob", "AUX/MIC 2 LEVEL", "Aux and microphone 2 input level", "mixer"),
    ("talkover-2", "20", "button", "TALKOVER 2", "Talkover on or off for microphone 2", "mixer"),
    ("cue-mix", "22", "knob", "CUE MIX", "Headphone blend between cue and main mix", "mixer"),
    ("headphones-level", "23", "knob", "HEADPHONES LEVEL", "Headphone level", "mixer"),
    ("split-cue", "24", "button", "SPLIT CUE", "Slide switch: split cue on or off", "mixer"),
    ("sweep-filter", "25", "button", "FILTER", "Select the filter sweep effect", "effect"),
    ("sweep-noise", "25", "button", "NOISE", "Select the noise sweep effect", "effect"),
    ("sweep-echo", "25", "button", "ECHO", "Select the echo sweep effect", "effect"),
    ("sweep-wash", "25", "button", "WASH OUT", "Select the wash out sweep effect", "effect"),
    ("fx-select", "27", "knob", "FX SELECT", "Select the active BPM effect", "effect"),
    (
        "fx-channel-assign",
        "28",
        "knob",
        "FX CHANNEL ASSIGN",
        "Rotary switch: route the BPM effect to deck 1 to 4 or the main output",
        "effect",
    ),
    ("fx-time", "29", "knob", "TIME/PARAMETER", "BPM effect time; press to switch to the parameter", "effect"),
    ("fx-amount", "30", "knob", "AMOUNT", "BPM effect wet/dry amount", "effect"),
    ("fx-on-off", "31", "button", "FX ON/OFF", "BPM effect on or off", "effect"),
    ("view", "6", "button", "VIEW", "Cycle library and performance views; with SHIFT, cycle layouts", "browse"),
    ("menu", "7", "button", "MENU", "Hold to show the control center", "browse"),
    ("lighting", "8", "button", "LIGHTING", "Enter the lighting view", "browse"),
    ("back", "3", "button", "BACK", "Previous window in the library view", "browse"),
    ("fwd", "4", "button", "FWD", "Next window in the library view; with SHIFT, quantize on or off", "browse"),
    (
        "browse",
        "2",
        "encoder",
        "BROWSE",
        "Turn to scroll lists, press to select or load; with SHIFT, add to the prepare list",
        "browse",
    ),
    ("load-1", "5", "button", "LOAD <", "Load the selected track to deck 1 or 3; with SHIFT, unload", "browse"),
    ("load-2", "5", "button", "LOAD >", "Load the selected track to deck 2 or 4; with SHIFT, unload", "browse"),
]


def _controls() -> list[Control]:
    wires = _Wires()
    out: list[Control] = []

    def add(cid: str, fig: str, typ: str, label: str, does: str, section: str) -> None:
        out.append(Control(cid, fig, typ, label, does, 0, 0, 0, 0, section, wires.next(typ), None))

    for deck in (1, 2):
        for suffix, fig, typ, label, does in _deck_rows(deck):
            add(f"d{deck}-{suffix}", fig, typ, label, does, "performance" if typ == "pad" else "deck")
    for ch in (3, 1, 2, 4):
        for suffix, fig, typ, label, does in _channel_rows(ch):
            add(f"ch{ch}-{suffix}", fig, typ, label, does, "mixer")
    for cid, fig, typ, label, does, section in _GLOBAL_ROWS:
        add(cid, fig, typ, label, does, section)

    ids = [c.id for c in out]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise SystemExit(f"[ERROR] duplicate control ids: {dupes}")
    known = set(ids)
    missing_pos, extra_pos = sorted(known - set(_PX)), sorted(set(_PX) - known)
    if missing_pos or extra_pos:
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing_pos} extra={extra_pos}")
    for cid in [*_PX_REPEAT, *_MANUAL_IDS]:
        if cid not in known:
            raise SystemExit(f"[ERROR] trace names an unknown control: {cid}")
    wires_seen = {(c.midi.ch, c.midi.kind, c.midi.id) for c in out}
    if len(wires_seen) != len(out):
        raise SystemExit("[ERROR] placeholder wires collide")
    return out


# ----------------------------------------------------------------- normalisation


def _aligned_centres(controls: list[Control], axis: int) -> dict[str, float]:
    """Row/column mates (same type, centres within ALIGN_TOL_MM) share one snapped centre."""
    centres: dict[str, float] = {}
    for c in controls:
        x, y, w, h = _mm_box(_PX[c.id])
        centres[c.id] = (x + w / 2) if axis == 0 else (y + h / 2)
    by_type: dict[str, list[Control]] = {}
    for c in controls:
        by_type.setdefault(c.type, []).append(c)
    out: dict[str, float] = {}
    for mates in by_type.values():
        ordered = sorted(mates, key=lambda c: centres[c.id])
        group: list[Control] = []
        for c in ordered:
            if group and centres[c.id] - centres[group[-1].id] > ALIGN_TOL_MM:
                _snap_group(group, centres, out)
                group = []
            group.append(c)
        if group:
            _snap_group(group, centres, out)
    return out


def _snap_group(group: list[Control], centres: dict[str, float], out: dict[str, float]) -> None:
    mean = sum(centres[c.id] for c in group) / len(group)
    snapped = round(mean * 2) / 2
    for c in group:
        out[c.id] = snapped


def _normalised(controls: list[Control]) -> list[Control]:
    cx = _aligned_centres(controls, 0)
    cy = _aligned_centres(controls, 1)
    out: list[Control] = []
    for c in controls:
        _, _, w_raw, h_raw = _mm_box(_PX[c.id])
        w, h = float(round(w_raw)), float(round(h_raw))
        out.append(replace(c, x=round(cx[c.id] - w / 2, 1), y=round(cy[c.id] - h / 2, 1), w=w, h=h))
    return out


# ----------------------------------------------------------------- build


def build_reference() -> dict[str, object]:
    controls = _controls()
    rows: list[dict[str, object]] = []
    for c in controls:
        x, y, w, h = _mm_box(_PX[c.id])
        rows.append({"id": c.id, "px": list(_PX[c.id]), "x": x, "y": y, "w": w, "h": h})
    return {
        "format": "opendj-panel-layout/1",
        "device": "sc-live-4",
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": TRACE,
        "controls": rows,
    }


def build() -> dict[str, object]:
    controls = _normalised(_controls())
    for c in controls:
        if c.x < 0 or c.y < 0 or c.x + c.w > PANEL_W_MM or c.y + c.h > PANEL_D_MM:
            raise SystemExit(f"[ERROR] {c.id} lies outside the panel: {c.x},{c.y},{c.w},{c.h}")
    return {
        "format": "opendj-panel-layout/1",
        "device": "sc-live-4",
        "display_name": "4-channel standalone system",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": "SC_LIVE_4_MAP",
        "sources": {
            "panel_size": "SC LIVE 4 user guide v4.2.0 RevB, page 104, Technical Specifications (71.9 x 40.4 cm)",
            "wire": (
                "PLACEHOLDER wires on channel 16 (no MIDI message list is published for the SC LIVE 4); "
                "apps/webui/frontend/src/lib/rb/midi/maps/sc-live-4.ts hints every one, binds none"
            ),
            "positions": (
                "measured trace of the official top-panel figure (user guide page 23), normalised for the "
                "renderer; reference: devices/sc-live-4/panel.reference.json (ADR-0137)"
            ),
        },
        "out_of_scope": [
            "every control is inert: no official MIDI message list exists, so nothing is bound",
            "touchscreen, jog displays, channel and main level meters, peak LEDs: no performance input",
            "decks 3 and 4: each hardware deck carries its deck 1 or deck 2 id; DECK is a hinted button",
            "front-panel headphone sockets and rear-panel connections: not on the top panel",
            "SHIFT layers: the guide names them but publishes no wires, so shift_midi is null throughout",
        ],
        "controls": [asdict(c) for c in controls],
    }


def ts_hints() -> str:
    """The hint table for sc-live-4.ts, one row per control, in build order."""
    return "\n".join(f"\t['{c.id}', '{c.midi.kind}', {c.midi.id}, '{c.label}']," for c in _controls())


if __name__ == "__main__":
    if "--print-ts-hints" in sys.argv[1:]:
        print(ts_hints())
        raise SystemExit(0)
    ref = build_reference()
    doc = build()
    DEVICE_DIR.mkdir(parents=True, exist_ok=True)
    REFERENCE_OUT.write_text(json.dumps(ref, indent=1) + "\n", encoding="utf-8")
    PANEL_OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(f"[OK] wrote {REFERENCE_OUT} and {PANEL_OUT} ({len(doc['controls'])} controls)")  # type: ignore[arg-type]
