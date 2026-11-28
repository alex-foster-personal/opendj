"""Build the DJ-Tech i-Mix Reload practice-replica layout pair (ADR-0137, issue #10904).

Writes tools/deck-diagrams/devices/dj-tech-i-mix-reload/panel.reference.json (measurement of record)
and panel.json (normalised for the renderer). The pixel table `_PX` is the single source of position
truth; nothing is copied from the legacy layout.json grid or the Mixxx ingest.

Sources:
- Panel size 360 x 255 mm (W x D): user manual, English SPECIFICATION (DIMENSION 360 (W) x 255 (D)
  x 64.5 (H) mm).
- Positions: the MIDI MAP top-panel line drawing (PDF page 10), which is vector art printed sideways.
  The page is rendered at 400 dpi with pdftoppm (2867 x 4032 px) and turned 90 degrees clockwise
  (4032 x 2867 px) so the rear edge is at the top. Each box is the bounding box of the control's own
  outline path, read in PDF points, scaled by 400 / 72 and turned with the page: button = outer body
  outline, knob = cap circle, encoder = outer knob circle, jog = outer platter ring, fader = cap width
  over the slot travel, crossfader = slot length over the cap height. The image never enters the repo.
- Labels and figure callouts: the KEY / VR / ENC callouts and printed legends on the same plate.
- Wire identities: apps/webui/frontend/src/lib/rb/midi/maps/dj-tech-i-mix-reload.ts (the manual's
  MIDI MAP hex table, #10819). Never from tools/deck-diagrams/devices/dj-tech-i-mix-reload/midi.json.

Run: uv run --locked python tools/deck-diagrams/scripts/build_dj_tech_i_mix_reload_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 360.0
PANEL_D_MM = 255.0
DEVICE_ID = "dj-tech-i-mix-reload"
MAP_CONST = "DJ_TECH_I_MIX_RELOAD_MAP"
NAME_MATCH = "(?:DJ-Tech\\s+)?i-Mix\\s+Reload(?:$|\\s+MIDI|\\s+\\d)"
DEVICE_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE_ID
PANEL_OUT = DEVICE_DIR / "panel.json"
REFERENCE_OUT = DEVICE_DIR / "panel.reference.json"

SOURCE_URL = "https://cdn4.guidessimo.com/view/1866/1866167-imix_reload.pdf"
SOURCE_PDF_SHA256 = "62b05cc0df0c37c4cd7bcbf1f23f4c6e64f5282280fa0a301577452282bda5b0"
SOURCE_IMAGE_SHA256 = "5b847cc7d4b2dff87ad63de9c7b02f7abd8609074b1d855621d0f29c84da4bea"
IMAGE_PX = (4032, 2867)
# Plate outline path on the turned 400 dpi render (inclusive pixel box).
PANEL_PX = {"x0": 447, "x1": 3582, "y0": 463, "y1": 2667}
_PLATE_W_PX = PANEL_PX["x1"] - PANEL_PX["x0"] + 1
_PLATE_H_PX = PANEL_PX["y1"] - PANEL_PX["y0"] + 1
MM_PER_PX_X = round(PANEL_W_MM / _PLATE_W_PX, 5)
MM_PER_PX_Y = round(PANEL_D_MM / _PLATE_H_PX, 5)
ALIGN_TOL_MM = 1.5
TRACE_DATE = "Thu 19 Nov 2026"
CH = 1


@dataclass(frozen=True)
class Wire:
    ch: int
    kind: str  # note | cc
    id: int


@dataclass(frozen=True)
class Control:
    id: str
    fig: str
    type: str
    label: str
    does: str
    x: float
    y: float
    w: float
    h: float
    section: str
    midi: Wire | None
    shift_midi: Wire | None = None


# Inclusive (x0, y0, x1, y1) boxes on the turned 400 dpi MIDI MAP render, one per drawn control,
# with the plate callout. Both decks are read on their own outlines (no mirroring).
_PX: dict[str, tuple[int, int, int, int]] = {
    "d1-key-lock": (554, 579, 671, 679),  # KEY37
    "d1-fx-x": (773, 581, 869, 678),  # VR1
    "d1-fx-y": (991, 581, 1087, 678),  # VR2
    "d2-fx-x": (1208, 581, 1305, 678),  # VR3
    "d2-fx-y": (1426, 581, 1523, 678),  # VR4
    "d1-fx-down": (741, 763, 901, 863),  # KEY1
    "d1-fx-up": (959, 763, 1119, 863),  # KEY2
    "d2-fx-down": (1177, 763, 1337, 863),  # KEY3
    "d2-fx-up": (1394, 763, 1555, 863),  # KEY4
    "d1-set": (763, 938, 880, 1038),  # KEY38
    "d1-point-1": (959, 938, 1119, 1038),  # KEY5
    "d1-point-2": (1177, 938, 1337, 1038),  # KEY6
    "d1-point-3": (1394, 938, 1555, 1038),  # KEY7
    "d1-loop": (741, 1113, 901, 1213),  # KEY8
    "d1-loop-size-down": (959, 1113, 1119, 1213),  # KEY9
    "d1-loop-size-up": (1177, 1113, 1337, 1213),  # KEY10
    "d1-reloop": (1394, 1113, 1555, 1213),  # KEY11
    "d1-search": (1394, 1288, 1555, 1388),  # KEY12
    "d1-downbeat": (1455, 2342, 1572, 2442),  # KEY16
    "d1-sync": (685, 2447, 888, 2590),  # KEY13
    "d1-cue": (937, 2447, 1141, 2590),  # KEY14
    "d1-play": (1190, 2447, 1393, 2590),  # KEY15
    "d1-pitch": (543, 756, 682, 1342),  # VR5
    "d1-jog": (497, 1322, 1581, 2411),  # JOG1
    "ch1-gain": (1722, 581, 1819, 678),  # VR6
    "ch2-gain": (2210, 581, 2306, 678),  # VR7
    "ch1-pfl": (1865, 571, 1999, 688),  # KEY17
    "ch2-pfl": (2030, 571, 2164, 688),  # KEY18
    "ch1-high": (1722, 800, 1819, 896),  # VR8
    "ch2-high": (2210, 800, 2306, 896),  # VR9
    "ch1-high-kill": (1865, 789, 1999, 907),  # KEY19
    "ch2-high-kill": (2030, 789, 2164, 907),  # KEY20
    "ch1-mid": (1722, 1018, 1819, 1115),  # VR10
    "ch2-mid": (2210, 1018, 2306, 1115),  # VR11
    "ch1-mid-kill": (1865, 1008, 1999, 1125),  # KEY21
    "ch2-mid-kill": (2030, 1008, 2164, 1125),  # KEY22
    "ch1-low": (1722, 1237, 1819, 1334),  # VR12
    "ch2-low": (2210, 1237, 2306, 1334),  # VR13
    "ch1-low-kill": (1865, 1227, 1999, 1344),  # KEY23
    "ch2-low-kill": (2030, 1227, 2164, 1344),  # KEY24
    "ch1-fader": (1725, 1548, 1912, 2186),  # VR14
    "ch2-fader": (2117, 1548, 2304, 2186),  # VR15
    "crossfader": (1762, 2398, 2267, 2587),  # VR16
    "phones-mix": (2506, 581, 2603, 678),  # VR17
    "phones-level": (2506, 765, 2603, 861),  # VR18
    "browser": (2714, 579, 2830, 679),  # KEY40
    "song-select": (2916, 555, 3064, 704),  # ENC1
    "load-a": (2844, 763, 2961, 863),  # KEY42
    "load-b": (3018, 763, 3135, 863),  # KEY43
    "d2-key-lock": (3358, 579, 3475, 679),  # KEY41
    "d2-set": (2496, 938, 2613, 1038),  # KEY44
    "d2-point-1": (2692, 938, 2852, 1038),  # KEY25
    "d2-point-2": (2910, 938, 3070, 1038),  # KEY26
    "d2-point-3": (3127, 938, 3288, 1038),  # KEY27
    "d2-loop": (2474, 1113, 2634, 1213),  # KEY28
    "d2-loop-size-down": (2692, 1113, 2852, 1213),  # KEY29
    "d2-loop-size-up": (2910, 1113, 3070, 1213),  # KEY30
    "d2-reloop": (3127, 1113, 3288, 1213),  # KEY31
    "d2-search": (2474, 1288, 2634, 1388),  # KEY32
    "d2-downbeat": (2457, 2342, 2573, 2442),  # KEY33
    "d2-sync": (2635, 2447, 2839, 2590),  # KEY34
    "d2-cue": (2888, 2447, 3092, 2590),  # KEY35
    "d2-play": (3140, 2447, 3344, 2590),  # KEY36
    "d2-pitch": (3347, 756, 3486, 1342),  # VR19
    "d2-jog": (2448, 1322, 3532, 2411),  # JOG2
}

_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-fx-down": (740, 762, 902, 864),
    "d1-loop": (740, 1112, 902, 1214),
    "d1-sync": (684, 2446, 889, 2591),
    "d1-play": (1189, 2446, 1394, 2591),
    "ch1-pfl": (1864, 570, 2000, 689),
    "ch2-low-kill": (2029, 1226, 2165, 1345),
    "d2-loop": (2473, 1112, 2635, 1214),
    "d2-play": (3140, 2446, 3345, 2591),
    "d2-key-lock": (3357, 579, 3476, 680),
    "d2-set": (2495, 937, 2613, 1039),
}


def _repeat_spread_mm() -> float:
    worst = 0.0
    for cid, px2 in _PX_REPEAT.items():
        x0, y0, x1, y1 = _PX[cid]
        ax, ay = (x0 + x1 + 1) / 2, (y0 + y1 + 1) / 2
        bx, by = (px2[0] + px2[2] + 1) / 2, (px2[1] + px2[3] + 1) / 2
        dx, dy = (ax - bx) * MM_PER_PX_X, (ay - by) * MM_PER_PX_Y
        worst = max(worst, (dx**2 + dy**2) ** 0.5)
    return round(worst + 0.1, 1)


TRACE: dict[str, object] = {
    "source": (
        "DJ-Tech i-Mix Reload user manual (EN / FR / DE / ES booklet), PDF page 10 MIDI MAP top-panel "
        "line drawing, rendered at 400 dpi with pdftoppm and turned 90 degrees clockwise"
    ),
    "source_url": SOURCE_URL,
    "source_pdf_sha256": SOURCE_PDF_SHA256,
    "source_image_sha256": SOURCE_IMAGE_SHA256,
    "image_px": list(IMAGE_PX),
    "panel_px": dict(PANEL_PX),
    "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
    "calibration": (
        "anisotropic: published 360 mm width maps to the plate outline width (3136 px) and published "
        "255 mm depth to the plate outline height (2205 px). The drawing is 1.422:1 against 1.412:1 "
        "published, so x and y scales differ by 0.7 percent."
    ),
    "method": (
        "Vector outline bounding boxes read from the page 10 PDF paths (points x 400 / 72, turned with the "
        "page, floor and ceil to inclusive pixels), checked as an overlay on the raster. Each deck is read "
        "on its own outlines. Repeat pass: an independent raster pass on the turned render (flood fill of "
        "the button interior from beside the callout text, then the end of the second ink run outward)."
    ),
    "occluded": {
        "d1-jog": "outer platter ring; the KEY39 touch callout and ENC2 centre sit on the same platter",
        "d2-jog": "outer platter ring; the KEY45 touch callout and ENC3 centre sit on the same platter",
        "d1-pitch": "cap hides the middle of the slot; travel is read from both visible slot ends",
        "d2-pitch": "cap hides the middle of the slot; travel is read from both visible slot ends",
    },
    "repeat_pass": {k: list(v) for k, v in _PX_REPEAT.items()},
    "repeat_controls": sorted(_PX_REPEAT),
    "repeat_spread_mm": _repeat_spread_mm(),
    "issue": "#10904",
    "date": TRACE_DATE,
}


def _mm_box(px: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = px
    return (
        round((x0 - PANEL_PX["x0"]) * MM_PER_PX_X, 1),
        round((y0 - PANEL_PX["y0"]) * MM_PER_PX_Y, 1),
        round((x1 - x0 + 1) * MM_PER_PX_X, 1),
        round((y1 - y0 + 1) * MM_PER_PX_Y, 1),
    )


def _note(n: int) -> Wire:
    return Wire(CH, "note", n)


def _cc(n: int) -> Wire:
    return Wire(CH, "cc", n)


def _c(cid: str, fig: str, typ: str, label: str, does: str, section: str, midi: Wire | None) -> Control:
    return Control(cid, fig, typ, label, does, 0, 0, 0, 0, section, midi, None)


# Per deck: (callouts, wires) from the MIDI MAP. None = the chart prints no usable hex for that key.
_DECK = {
    1: {
        "key_lock": ("KEY37", 0x03),
        "set": ("KEY38", 0x02),
        "points": (("KEY5", 0x08), ("KEY6", 0x0E), ("KEY7", 0x14)),
        "loop": (("KEY8", 0x01), ("KEY9", 0x07), ("KEY10", 0x0D), ("KEY11", 0x13)),
        "search": ("KEY12", 0x0C),
        "downbeat": ("KEY16", 0x17),
        "transport": (("KEY13", 0x05), ("KEY14", 0x0B), ("KEY15", 0x11)),
        "pitch": ("VR5", 0x45),
        "jog": ("ENC2 / KEY39", 0x60),
    },
    2: {
        "key_lock": ("KEY41", 0x28),
        "set": ("KEY44", None),
        "points": (("KEY25", 0x20), ("KEY26", 0x26), ("KEY27", None)),
        "loop": (("KEY28", 0x19), ("KEY29", 0x1F), ("KEY30", 0x25), ("KEY31", 0x2B)),
        "search": ("KEY32", 0x2A),
        "downbeat": ("KEY33", 0x1D),
        "transport": (("KEY34", 0x23), ("KEY35", 0x29), ("KEY36", 0x2F)),
        "pitch": ("VR19", 0x4B),
        "jog": ("ENC3 / KEY45", 0x62),
    },
}

_LOOP = (
    ("loop", "LOOP", "Loop key"),
    ("loop-size-down", "LOOP SIZE -", "Shorter loop size"),
    ("loop-size-up", "LOOP SIZE +", "Longer loop size"),
    ("reloop", "RELOOPER", "Reloop key"),
)
_TRANSPORT = (
    ("sync", "SYNC", "Beat sync on or off"),
    ("cue", "CUE", "Cue: set and return to the cue point"),
    ("play", "PLAY / PAUSE", "Play or pause"),
)


def _wire(n: int | None) -> Wire | None:
    return None if n is None else _note(n)


def _deck(deck: int) -> list[Control]:
    d = _DECK[deck]
    p, tail = f"d{deck}-", f" (deck {deck})"
    out = [
        _c(
            p + "key-lock",
            d["key_lock"][0],
            "button",
            "KEY LOCK",
            "Key lock on or off" + tail,
            "deck",
            _wire(d["key_lock"][1]),
        ),
        _c(p + "set", d["set"][0], "button", "SET", "SET key" + tail, "performance", _wire(d["set"][1])),
    ]
    out.extend(
        _c(p + f"point-{i + 1}", fig, "button", str(i + 1), f"Numbered key {i + 1}{tail}", "performance", _wire(n))
        for i, (fig, n) in enumerate(d["points"])
    )
    out.extend(
        _c(p + slug, fig, "button", label, does + tail, "performance", _wire(n))
        for (slug, label, does), (fig, n) in zip(_LOOP, d["loop"], strict=True)
    )
    out.extend(
        [
            _c(
                p + "search",
                d["search"][0],
                "button",
                "SEARCH",
                "Search mode for the jog" + tail,
                "deck",
                _wire(d["search"][1]),
            ),
            _c(
                p + "downbeat",
                d["downbeat"][0],
                "button",
                "DOWNBEAT",
                "Downbeat key" + tail,
                "deck",
                _wire(d["downbeat"][1]),
            ),
        ]
    )
    out.extend(
        _c(p + slug, fig, "button", label, does + tail, "deck", _wire(n))
        for (slug, label, does), (fig, n) in zip(_TRANSPORT, d["transport"], strict=True)
    )
    out.extend(
        [
            _c(p + "pitch", d["pitch"][0], "fader", "PITCH", "Tempo fader" + tail, "deck", _cc(d["pitch"][1])),
            _c(
                p + "jog",
                d["jog"][0],
                "jog",
                "JOG",
                "Platter: nudge the tempo while playing" + tail,
                "deck",
                _note(d["jog"][1]),
            ),
        ]
    )
    return out


def _fx() -> list[Control]:
    rows = (
        ("d1-fx-x", "VR1", "knob", "FX X", "Deck A effect X (drives the channel filter)", _cc(0x44)),
        ("d1-fx-y", "VR2", "knob", "FX Y", "Deck A effect Y", _cc(0x40)),
        ("d2-fx-x", "VR3", "knob", "FX X", "Deck B effect X (drives the channel filter)", _cc(0x46)),
        ("d2-fx-y", "VR4", "knob", "FX Y", "Deck B effect Y", _cc(0x4C)),
        ("d1-fx-down", "KEY1", "button", "FX DOWN", "Previous deck A effect", _note(0x04)),
        ("d1-fx-up", "KEY2", "button", "FX UP", "Next deck A effect", _note(0x0A)),
        ("d2-fx-down", "KEY3", "button", "FX DOWN", "Previous deck B effect", _note(0x10)),
        ("d2-fx-up", "KEY4", "button", "FX UP", "Next deck B effect", _note(0x16)),
    )
    return [_c(cid, fig, typ, label, does, "effect", w) for cid, fig, typ, label, does, w in rows]


# Per channel: GAIN, PFL, HIGH, HIGH KILL, MID, MID KILL, LOW, LOW KILL, fader (callout, wire).
_CHANNEL = {
    1: (
        ("VR6", 0x47),
        ("KEY17", 0x15),
        ("VR8", 0x4E),
        ("KEY19", 0x1C),
        ("VR10", 0x4F),
        ("KEY21", 0x18),
        ("VR12", 0x4D),
        ("KEY23", None),
        ("VR14", 0x43),
    ),
    2: (
        ("VR7", 0x51),
        ("KEY18", 0x1B),
        ("VR9", 0x50),
        ("KEY20", 0x22),
        ("VR11", 0x48),
        ("KEY22", 0x1E),
        ("VR13", 0x52),
        ("KEY24", 0x24),
        ("VR15", 0x42),
    ),
}
_CHANNEL_ROWS = (
    ("gain", "knob", "GAIN", "Channel gain", "cc"),
    ("pfl", "button", "PFL", "Headphone cue for this channel", "note"),
    ("high", "knob", "HIGH", "High EQ", "cc"),
    ("high-kill", "button", "HIGH KILL", "Kill the high band", "note"),
    ("mid", "knob", "MID", "Mid EQ", "cc"),
    ("mid-kill", "button", "MID KILL", "Kill the mid band", "note"),
    ("low", "knob", "LOW", "Low EQ", "cc"),
    ("low-kill", "button", "LOW KILL", "Kill the low band", "note"),
    ("fader", "fader", "VOLUME", "Channel volume", "cc"),
)


def _channel(ch: int) -> list[Control]:
    out: list[Control] = []
    for (slug, typ, label, does, kind), (fig, n) in zip(_CHANNEL_ROWS, _CHANNEL[ch], strict=True):
        wire = None if n is None else Wire(CH, kind, n)
        out.append(_c(f"ch{ch}-{slug}", fig, typ, label, f"{does} (channel {ch})", "mixer", wire))
    return out


def _globals() -> list[Control]:
    return [
        _c("crossfader", "VR16", "crossfader", "CROSSFADER", "Blend between the two decks", "mixer", _cc(0x41)),
        _c("phones-mix", "VR17", "knob", "PH MIX", "Blend cue and master in the headphones", "mixer", _cc(0x4A)),
        _c("phones-level", "VR18", "knob", "PH VOL", "Headphone level", "mixer", _cc(0x49)),
        _c("browser", "KEY40", "button", "BROWSER", "Browser key", "browse", _note(0x2D)),
        _c("song-select", "ENC1", "encoder", "SONG SELECT", "Turn to move through the library", "browse", _note(0x64)),
        _c("load-a", "KEY42", "button", "LOAD A", "Load the selected track on deck 1", "browse", _note(0x2E)),
        _c("load-b", "KEY43", "button", "LOAD B", "Load the selected track on deck 2", "browse", _note(0x1A)),
    ]


def _controls() -> list[Control]:
    base = [*_deck(1), *_deck(2), *_fx(), *_channel(1), *_channel(2), *_globals()]
    ids = [c.id for c in base]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise SystemExit(f"[ERROR] duplicate control ids: {dupes}")
    known = set(ids)
    missing_pos = sorted(known - set(_PX))
    extra_pos = sorted(set(_PX) - known)
    if missing_pos or extra_pos:
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing_pos} extra={extra_pos}")
    for cid in _PX_REPEAT:
        if cid not in known:
            raise SystemExit(f"[ERROR] repeat pass names an unknown control: {cid}")
    return base


def _aligned_centres(controls: list[Control], axis: int) -> dict[str, float]:
    centres: dict[str, float] = {}
    for c in controls:
        x, y, w, h = _mm_box(_PX[c.id])
        centres[c.id] = (x + w / 2) if axis == 0 else (y + h / 2)
    by_type: dict[str, list[Control]] = {}
    for c in controls:
        by_type.setdefault(c.type, []).append(c)
    out: dict[str, float] = {}
    for members in by_type.values():
        ordered = sorted(members, key=lambda c: centres[c.id])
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
        w, h = float(max(1, round(w_raw))), float(max(1, round(h_raw)))
        out.append(replace(c, x=round(cx[c.id] - w / 2, 1), y=round(cy[c.id] - h / 2, 1), w=w, h=h))
    return out


def _serialise_controls(controls: list[Control]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for c in controls:
        row = asdict(c)
        row["midi"] = None if c.midi is None else asdict(c.midi)
        row["shift_midi"] = None if c.shift_midi is None else asdict(c.shift_midi)
        rows.append(row)
    return rows


def build_reference() -> dict[str, object]:
    rows: list[dict[str, object]] = []
    for c in _controls():
        x, y, w, h = _mm_box(_PX[c.id])
        rows.append({"id": c.id, "px": list(_PX[c.id]), "x": x, "y": y, "w": w, "h": h})
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE_ID,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": TRACE,
        "controls": rows,
    }


#: Map wires the panel does not draw, each with the reason (pinned by the panel test).
UNDRAWN_WIRES: dict[tuple[int, str, int], str] = {
    (CH, "note", 0x61): "deck 1 jog CCW pulse: the platter carries its CW pulse",
    (CH, "note", 0x63): "deck 2 jog CCW pulse: the platter carries its CW pulse",
    (CH, "note", 0x21): "deck 1 jog touch (KEY39): the platter carries its CW pulse",
    **{(CH, "note", 0x70 + i): "jog touch-off pulse: same platter, one wire per control" for i in range(8)},
    (CH, "note", 0x65): "SONG SELECT CCW: the encoder carries its CW note",
    (CH, "note", 0x27): "SONG SELECT push: the encoder carries its CW note",
    (CH, "note", 0x12): "chart prints 0x12 for LOW KILL deck 1 (KEY23) and 3 deck 2 (KEY27), so neither carries it",
    **{(CH, "cc", n): "CENTER detent CC of a drawn fader or EQ knob" for n in range(0x66, 0x6E)},
}


def build() -> dict[str, object]:
    controls = _normalised(_controls())
    for c in controls:
        if c.x < 0 or c.y < 0 or c.x + c.w > PANEL_W_MM or c.y + c.h > PANEL_D_MM:
            raise SystemExit(f"[ERROR] {c.id} lies outside the panel: {c.x},{c.y},{c.w},{c.h}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE_ID,
        "display_name": "2-deck USB MIDI controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": "DJ-Tech i-Mix Reload user manual, English SPECIFICATION, page 2: DIMENSION 360 (W) x 255 (D) x 64.5 (H) mm",
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/dj-tech-i-mix-reload.ts (user manual MIDI MAP hex table)",
            "positions": (
                "measured trace of the manual MIDI MAP top-panel drawing, normalised for the renderer; "
                f"reference: devices/{DEVICE_ID}/panel.reference.json (ADR-0137)"
            ),
        },
        "out_of_scope": [
            "SHIFT layer: the MIDI MAP prints no shifted rows, so every shift_midi is null",
            "jog CCW, touch and touch-off pulses: each platter carries its CW pulse note",
            "CENTER detent CCs: each fader and EQ knob carries its main CC",
            "KEY23 and KEY27: the chart prints 0x12 for both, so both are drawn unwired",
            "KEY44 (deck 2 SET) and KEY45 (deck 2 platter touch): no hex row on the chart",
            "POWER LED and the rear connector panel: no performance input",
        ],
        "controls": _serialise_controls(controls),
    }


def _export_wires() -> tuple[set[tuple[int, str, int]], set[tuple[int, str, int]]]:
    root = Path(__file__).resolve().parents[3]
    doc = json.loads((root / "apps" / "audio-engine" / "maps" / "device-maps.json").read_text(encoding="utf-8"))
    export = next(m for m in doc["maps"] if m["nameMatch"] == NAME_MATCH)
    bound = {(s["ch"], s["kind"], s["id"]) for s in (b["source"] for b in export["bindings"])}
    hinted = {(s["ch"], s["kind"], s["id"]) for s in (h["source"] for h in export.get("hints", []))}
    return bound, hinted


def _verify_map_export() -> None:
    bound, hinted = _export_wires()
    drawn = [(w.ch, w.kind, w.id) for c in _controls() for w in (c.midi, c.shift_midi) if w is not None]
    extra = set(drawn) - bound - hinted
    if extra:
        raise SystemExit(f"[ERROR] panel wires not in the map: {sorted(extra)}")
    if len(drawn) != len(set(drawn)):
        raise SystemExit("[ERROR] a wire is drawn on two controls")
    missing = (bound | hinted) - set(drawn) - set(UNDRAWN_WIRES)
    if missing:
        raise SystemExit(f"[ERROR] map wires neither drawn nor listed in UNDRAWN_WIRES: {sorted(missing)}")


if __name__ == "__main__":
    _verify_map_export()
    ref = build_reference()
    doc = build()
    REFERENCE_OUT.write_text(json.dumps(ref, indent=1) + "\n", encoding="utf-8")
    PANEL_OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(f"[OK] wrote {REFERENCE_OUT} and {PANEL_OUT} ({len(doc['controls'])} controls)")  # type: ignore[arg-type]
