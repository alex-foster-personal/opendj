"""Build the Hercules DJ Control MP3 practice-replica panel pair (ADR-0137, issue #10927).

Traces the top-face figure in the DJ Control MP3 User Manual (English) section 4.2
(page 5/18, rendered at 200 dpi). Wire identities follow
apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-control-mp3.ts (43 CC rows on channel 1,
no SHIFT layer, so every shift_midi is null).

Run: uv run --locked python tools/deck-diagrams/scripts/build_hercules_dj_control_mp3_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 235.0
PANEL_D_MM = 200.0
DEVICE = "hercules-dj-control-mp3"
MAP_CONST = "HERCULES_DJ_CONTROL_MP3_MAP"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "b51c390066cc3b54b697047320fcbcfc2049c39f4e383f2f655ee00454bd1e10"
SOURCE_IMAGE_SHA256 = "3d65c885382bdeccceaaf286db97a7dfa3a46d05268395744a924c505f3bbc8f"
IMAGE_PX = (1182, 1654)
PLATE_PX = {"x0": 219, "x1": 969, "y0": 421, "y1": 1007}
PLATE_W_PX = PLATE_PX["x1"] - PLATE_PX["x0"] + 1
PLATE_H_PX = PLATE_PX["y1"] - PLATE_PX["y0"] + 1
# The drawing's plate box (751 x 587 px, ratio 1.279) is wider than the cited 235 x 200 mm
# (ratio 1.175), so each axis is scaled to the cited size on its own.
MM_PER_PX_X = round(PANEL_W_MM / PLATE_W_PX, 5)
MM_PER_PX_Y = round(PANEL_D_MM / PLATE_H_PX, 5)
REPEAT_SPREAD_MM = 0.4
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10927"
CH = 1


@dataclass(frozen=True)
class Wire:
    ch: int
    kind: str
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


# Inclusive page-pixel boxes (x0, y0, x1, y1) on the 1182 x 1654 render. Knob: visible cap.
# Button: outer body. Jog: outer ring. Fader: travel slot with both end caps. Ministick: ring.
_PX: dict[str, tuple[int, int, int, int]] = {
    "ch1-eq-high": (251, 463, 300, 514),
    "ch1-eq-mid": (251, 563, 300, 614),
    "ch1-eq-low": (251, 663, 300, 712),
    "d1-pitch": (331, 463, 381, 514),
    "d1-pfl": (338, 554, 374, 589),
    "d1-pitch-bend-down": (325, 658, 354, 719),
    "d1-pitch-bend-up": (358, 658, 387, 719),
    "ch1-fader": (427, 504, 445, 708),
    "d1-fx-3": (426, 456, 461, 490),
    "d1-fx-2": (468, 456, 503, 490),
    "d1-fx-1": (511, 469, 546, 504),
    "d1-fx-select": (549, 496, 581, 530),
    "d1-master-tempo": (481, 589, 513, 623),
    "d1-mouse": (502, 648, 579, 712),
    "d1-prev-track": (237, 746, 275, 779),
    "d1-next-track": (277, 746, 315, 779),
    "d1-sync": (526, 738, 568, 779),
    "d1-jog": (330, 739, 535, 945),
    "d1-cue": (252, 810, 308, 905),
    "d1-play-toggle": (265, 892, 350, 981),
    "ch2-eq-high": (882, 464, 932, 515),
    "ch2-eq-mid": (882, 564, 932, 615),
    "ch2-eq-low": (882, 662, 932, 714),
    "d2-pitch": (802, 464, 852, 515),
    "d2-pfl": (810, 555, 845, 590),
    "d2-pitch-bend-down": (797, 657, 826, 720),
    "d2-pitch-bend-up": (829, 657, 859, 720),
    "ch2-fader": (739, 504, 756, 707),
    "d2-fx-1": (638, 467, 671, 502),
    "d2-fx-2": (680, 460, 715, 495),
    "d2-fx-3": (722, 457, 757, 491),
    "d2-fx-select": (602, 495, 636, 529),
    "d2-master-tempo": (670, 589, 702, 624),
    "d2-mouse": (605, 650, 681, 712),
    "d2-prev-track": (868, 746, 907, 779),
    "d2-next-track": (909, 746, 946, 779),
    "d2-sync": (615, 738, 658, 779),
    "d2-jog": (649, 739, 854, 945),
    "d2-cue": (877, 810, 932, 905),
    "d2-play-toggle": (834, 892, 920, 981),
    "crossfader": (490, 954, 694, 976),
    "ministick": (540, 554, 644, 658),
}

# Second independent pass: an edge scan along each box's centre lines plus a 3x/4x re-crop.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-jog": (329, 739, 535, 944),
    "d2-jog": (649, 739, 853, 944),
    "crossfader": (490, 954, 693, 976),
    "d1-play-toggle": (266, 891, 350, 982),
    "ch1-eq-high": (251, 464, 300, 514),
    "ministick": (539, 553, 645, 658),
    "ch1-fader": (426, 503, 444, 710),
    "d1-fx-1": (511, 468, 546, 503),
    "d1-sync": (524, 738, 569, 780),
    "d2-mouse": (605, 648, 682, 713),
}


def _mm_box(px: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = px
    return (
        round((x0 - PLATE_PX["x0"]) * MM_PER_PX_X, 1),
        round((y0 - PLATE_PX["y0"]) * MM_PER_PX_Y, 1),
        round((x1 - x0 + 1) * MM_PER_PX_X, 1),
        round((y1 - y0 + 1) * MM_PER_PX_Y, 1),
    )


def _centre(px: tuple[int, int, int, int]) -> tuple[float, float]:
    x0, y0, x1, y1 = px
    return ((x0 + x1 + 1) / 2 * MM_PER_PX_X, (y0 + y1 + 1) / 2 * MM_PER_PX_Y)


def repeat_spread_mm() -> float:
    worst = 0.0
    for cid, px2 in _PX_REPEAT.items():
        (ax, ay), (bx, by) = _centre(_PX[cid]), _centre(px2)
        worst = max(worst, ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
    return round(worst, 1)


def _at(cid: str) -> tuple[float, float, float, float]:
    try:
        return _mm_box(_PX[cid])
    except KeyError as e:
        raise SystemExit(f"[ERROR] missing _PX entry for {cid!r}") from e


# Per deck: (deck 1 wire, deck 2 wire) from the app map's DECK_WIRES.
_DECK_ROWS: list[tuple[str, str, str, str, str, str, tuple[int, int]]] = [
    ("play-toggle", "12", "button", "PLAY/PAUSE", "Start or pause deck {d}", "deck", (0x08, 0x02)),
    ("cue", "12", "button", "CUE", "Set or jump to the cue point on deck {d}", "deck", (0x09, 0x03)),
    (
        "sync",
        "11",
        "button",
        "AUTO BEAT",
        "Beat-sync deck {d} to the other deck (Auto Beat Select)",
        "deck",
        (0x0A, 0x04),
    ),
    ("pfl", "6", "button", "HEADPHONE", "Headphone cue for deck {d}", "mixer", (0x15, 0x19)),
    ("jog", "9", "jog", "JOG", "Scratch or nudge deck {d}", "deck", (0x36, 0x37)),
    (
        "prev-track",
        "8",
        "button",
        "TRACK PREV",
        "Previous track on deck {d} (inspect only, map hint)",
        "browse",
        (0x0B, 0x05),
    ),
    (
        "next-track",
        "8",
        "button",
        "TRACK NEXT",
        "Next track on deck {d} (inspect only, map hint)",
        "browse",
        (0x0C, 0x06),
    ),
    (
        "pitch-bend-down",
        "7",
        "button",
        "PITCH BEND -",
        "Hold to slow deck {d} for beat matching (inspect only, map hint)",
        "deck",
        (0x14, 0x18),
    ),
    (
        "pitch-bend-up",
        "7",
        "button",
        "PITCH BEND +",
        "Hold to speed up deck {d} for beat matching (inspect only, map hint)",
        "deck",
        (0x13, 0x17),
    ),
    (
        "master-tempo",
        "2",
        "button",
        "MASTER TEMPO",
        "Key lock on deck {d} (inspect only, map hint)",
        "deck",
        (0x16, 0x1A),
    ),
    (
        "pitch",
        "2",
        "knob",
        "PITCH",
        "Incremental pitch knob on deck {d} (inspect only, map hint)",
        "deck",
        (0x34, 0x35),
    ),
    (
        "mouse",
        "4",
        "button",
        "MOUSE BUTTON",
        "Mouse button under the ministick for deck {d} (inspect only, map hint)",
        "browse",
        (0x1B, 0x1C),
    ),
    (
        "fx-select",
        "3",
        "button",
        "FX / CUE / LOOP",
        "Cycle the Fx, Cue and Loop modes on deck {d} (inspect only, map hint)",
        "effect",
        (0x07, 0x01),
    ),
    ("fx-1", "3", "button", "1", "Mode button 1 on deck {d} (inspect only, map hint)", "effect", (0x0F, 0x10)),
    ("fx-2", "3", "button", "2", "Mode button 2 on deck {d} (inspect only, map hint)", "effect", (0x0E, 0x11)),
    ("fx-3", "3", "button", "3", "Mode button 3 on deck {d} (inspect only, map hint)", "effect", (0x0D, 0x12)),
]

_CHANNEL_ROWS: list[tuple[str, str, str, str, str, tuple[int, int]]] = [
    ("fader", "2", "fader", "VOLUME", "Channel volume for deck {d}", (0x32, 0x33)),
    ("eq-low", "1", "knob", "BASS", "Low EQ for deck {d}", (0x2E, 0x2B)),
    ("eq-mid", "1", "knob", "MEDIUM", "Mid EQ for deck {d}", (0x2F, 0x2C)),
    ("eq-high", "1", "knob", "TREBLE", "High EQ for deck {d}", (0x30, 0x2D)),
]


def _control(cid: str, fig: str, typ: str, label: str, does: str, section: str, wire: int) -> Control:
    x, y, w, h = _at(cid)
    return Control(cid, fig, typ, label, does, x, y, w, h, section, Wire(CH, "cc", wire), None)


def _deck(deck: int) -> list[Control]:
    side = deck - 1
    out = [
        _control(f"d{deck}-{stem}", fig, typ, label, does.format(d=deck), section, wires[side])
        for stem, fig, typ, label, does, section, wires in _DECK_ROWS
    ]
    out += [
        _control(f"ch{deck}-{stem}", fig, typ, label, does.format(d=deck), "mixer", wires[side])
        for stem, fig, typ, label, does, wires in _CHANNEL_ROWS
    ]
    return out


def _global() -> list[Control]:
    return [
        _control("crossfader", "10", "crossfader", "CROSSFADER", "Blend deck 1 and deck 2", "mixer", 0x31),
        _control(
            "ministick",
            "4",
            "knob",
            "MINISTICK",
            "Mouse emulation stick: X axis on this wire, Y axis on CC 0x39 (inspect only, map hints)",
            "browse",
            0x38,
        ),
    ]


def _snap_half(v: float) -> float:
    return round(v * 2) / 2


def _aligned_groups(values: dict[str, float], tol_mm: float = 1.5) -> dict[str, float]:
    order = sorted(values, key=values.__getitem__)
    out: dict[str, float] = {}
    group: list[str] = []
    for cid in order:
        if group and values[cid] - values[group[-1]] > tol_mm:
            mean = sum(values[g] for g in group) / len(group)
            out.update({g: mean for g in group})
            group = []
        group.append(cid)
    if group:
        mean = sum(values[g] for g in group) / len(group)
        out.update({g: mean for g in group})
    return out


def normalise(controls: list[Control]) -> list[Control]:
    cx = _aligned_groups({c.id: c.x + c.w / 2 for c in controls})
    cy = _aligned_groups({c.id: c.y + c.h / 2 for c in controls})
    out: list[Control] = []
    for c in controls:
        w, h = float(max(1, round(c.w))), float(max(1, round(c.h)))
        x = round(_snap_half(cx[c.id]) - w / 2, 1)
        y = round(_snap_half(cy[c.id]) - h / 2, 1)
        out.append(replace(c, x=x, y=y, w=w, h=h))
    return out


def _controls() -> list[Control]:
    controls = [*_deck(1), *_deck(2), *_global()]
    known = {c.id for c in controls}
    missing = sorted(known - set(_PX))
    extra = sorted(set(_PX) - known)
    if missing or extra:
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing} extra={extra}")
    ids = [c.id for c in controls]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise SystemExit(f"[ERROR] duplicate ids: {dupes}")
    return controls


def build_reference() -> dict[str, object]:
    spread = repeat_spread_mm()
    if spread != REPEAT_SPREAD_MM:
        raise SystemExit(f"[ERROR] REPEAT_SPREAD_MM {REPEAT_SPREAD_MM} but traces give {spread}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": "Hercules DJ Control MP3 User Manual (English) section 4.2 The top face, page 5/18",
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "provenance": "Hercules DJ Control MP3 User Manual (English), ts.hercules.com",
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Manual trace on 200 dpi page render with a 10 px grid at 2x to 4x zoom. Knob: visible cap. "
                "Button: outer body. Jog: outer ring. Fader slot: travel with both end caps. "
                "Drawing plate ratio 1.279 vs cited 235 x 200 mm (1.175): axes scaled separately."
            ),
            "repeat_spread_mm": spread,
            "repeat_controls": sorted(_PX_REPEAT),
            "repeat_pass": ["primary trace", "second independent crop trace and centre-line edge scan"],
            "issue": TRACE_ISSUE,
            "date": TRACE_DATE,
        },
        "controls": [
            {
                "id": c.id,
                "px": list(_PX[c.id]),
                "x": _mm_box(_PX[c.id])[0],
                "y": _mm_box(_PX[c.id])[1],
                "w": _mm_box(_PX[c.id])[2],
                "h": _mm_box(_PX[c.id])[3],
            }
            for c in _controls()
        ],
    }


def build() -> dict[str, object]:
    controls = normalise(_controls())
    for c in controls:
        if c.x < 0 or c.y < 0 or c.x + c.w > PANEL_W_MM or c.y + c.h > PANEL_D_MM:
            raise SystemExit(f"[ERROR] {c.id} outside panel: {(c.x, c.y, c.w, c.h)}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "display_name": "2-deck compact computer DJ controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": (
                "Hercules DJ Control MP3 retail specs (B&H Photo 545415-REG; usermanuals.au specifications): "
                "Dimensions (W x D x H) 235 x 200 x 65 mm; the user manual gives no dimensions"
            ),
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-control-mp3.ts",
            "positions": (
                "measured trace of manual section 4.2 top face; "
                f"reference: tools/deck-diagrams/devices/{DEVICE}/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "Fx, Cue and Loop mode LEDs, headphone LEDs and the Master Tempo LEDs (no MIDI input wire)",
            "ministick Y axis (CC 0x39) shares the ministick control; X axis is its wire",
            "rear USB connector and shoulder-strap buckles",
        ],
        "controls": [asdict(c) for c in controls],
    }


if __name__ == "__main__":
    reference = build_reference()
    REFERENCE_OUT.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")
    doc = build()
    PANEL_OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    n = len(doc["controls"])  # type: ignore[arg-type]
    print(f"[OK] wrote {REFERENCE_OUT.name} and {PANEL_OUT.name} ({n} controls)")
