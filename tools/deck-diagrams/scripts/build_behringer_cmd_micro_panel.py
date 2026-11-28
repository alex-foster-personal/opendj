"""Build the Behringer CMD Micro practice-replica panel pair (ADR-0137, issue #10897).

Traces the top-panel drawing on the Behringer "CMD MICRO MIDI MAP" chart (one page, rendered
at 72 dpi), which draws the whole unit to scale. Control names follow the CMD Micro Quick Start
Guide, Step 2: Controls. Wire identities follow
apps/webui/frontend/src/lib/rb/midi/maps/behringer-cmd-micro.ts.

Run: uv run --locked python tools/deck-diagrams/scripts/build_behringer_cmd_micro_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 381.0
PANEL_D_MM = 102.0
DEVICE = "behringer-cmd-micro"
MAP_CONST = "BEHRINGER_CMD_MICRO_MAP"
DISPLAY_NAME = "2-deck compact DJ controller"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "f41defddf41ab6a39b6a6f7db95f11c040a5f02139b2007fd1ce9d78fb140fe6"
SOURCE_IMAGE_SHA256 = "49db03415ce96e87612a6f023a108b68a5adf413131758d6d15e398c78010203"
IMAGE_PX = (1650, 1288)
PLATE_PX = {"x0": 60, "x1": 1586, "y0": 510, "y1": 914}
PLATE_W_PX = PLATE_PX["x1"] - PLATE_PX["x0"] + 1
MM_PER_PX_X = round(PANEL_W_MM / PLATE_W_PX, 5)
MM_PER_PX_Y = MM_PER_PX_X
REPEAT_SPREAD_MM = 0.2
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10897"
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


# Inclusive pixel boxes on the 1650 x 1288 page render (chart drawing, top edge at y0).
_PX: dict[str, tuple[int, int, int, int]] = {
    # deck A (left half)
    "d1-pitch": (115, 566, 145, 776),
    "d1-jog": (195, 545, 447, 797),
    "d1-hot-cue-1": (486, 545, 550, 577),
    "d1-hot-cue-2": (486, 626, 550, 657),
    "d1-load": (590, 545, 654, 577),
    "d1-sync-toggle": (487, 708, 547, 768),
    "d1-fader": (607, 607, 637, 818),
    "d1-play-toggle": (388, 820, 444, 874),
    "d1-cue": (489, 820, 546, 877),
    "d1-ch-cue": (590, 848, 656, 880),
    "d1-pitch-bend-minus": (143, 841, 209, 873),
    "d1-pitch-bend-plus": (245, 841, 311, 873),
    # centre strip
    "master": (710, 545, 752, 590),
    "cue-level": (892, 545, 938, 590),
    "browse": (800, 642, 848, 688),
    "browse-left": (700, 648, 767, 685),
    "browse-right": (882, 648, 950, 685),
    "crossfader": (716, 783, 930, 850),
    # deck B (right half)
    "d2-load": (993, 545, 1057, 577),
    "d2-hot-cue-1": (1097, 545, 1161, 577),
    "d2-hot-cue-2": (1097, 626, 1161, 657),
    "d2-sync-toggle": (1099, 708, 1159, 768),
    "d2-fader": (1010, 607, 1040, 818),
    "d2-ch-cue": (992, 848, 1058, 880),
    "d2-play-toggle": (1101, 820, 1158, 877),
    "d2-cue": (1203, 820, 1260, 874),
    "d2-jog": (1199, 545, 1451, 797),
    "d2-pitch-bend-minus": (1335, 841, 1401, 873),
    "d2-pitch-bend-plus": (1437, 841, 1503, 873),
    "d2-pitch": (1501, 566, 1531, 776),
}

# Second independent trace, read from the white-fill extents instead of the outer border.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-jog": (196, 546, 446, 796),
    "d1-sync-toggle": (490, 711, 544, 765),
    "d1-play-toggle": (389, 822, 442, 871),
    "browse": (801, 643, 847, 689),
    "crossfader": (718, 784, 929, 849),
    "d2-cue": (1206, 823, 1258, 871),
    "d2-hot-cue-2": (1101, 628, 1158, 654),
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


# deck -> (play, cue, sync, hot cue 1, hot cue 2, load, CUE A/B, fader CC, pitch CC, jog CC, bend -, bend +)
_DECK_WIRES: dict[int, tuple[int, ...]] = {
    1: (23, 24, 22, 18, 19, 20, 25, 18, 16, 17, 16, 17),
    2: (39, 40, 38, 34, 36, 37, 41, 34, 32, 33, 32, 33),
}


def _deck(deck: int) -> list[Control]:
    p, side = f"d{deck}", "AB"[deck - 1]
    play, cue, sync, hc1, hc2, load, pfl, fader, pitch, jog, bend_m, bend_p = _DECK_WIRES[deck]
    rows: list[tuple[str, str, str, str, str, str, str, int]] = [
        (f"{p}-play-toggle", "Transport Control", "button", "PLAY/PAUSE", f"Start or pause deck {side}", "deck", "note", play),
        (f"{p}-cue", "Transport Control", "button", "CUE", f"Set or jump to the cue point on deck {side}", "deck", "note", cue),
        (f"{p}-sync-toggle", "SYNC", "button", "SYNC", f"Beat-sync deck {side} to the other deck", "deck", "note", sync),
        (f"{p}-hot-cue-1", "Cue Buttons", "pad", "1", f"Hot cue A on deck {side}", "performance", "note", hc1),
        (f"{p}-hot-cue-2", "Cue Buttons", "pad", "2", f"Hot cue B on deck {side}", "performance", "note", hc2),
        (f"{p}-load", "Deck Load Buttons", "button", f"LOAD {side}", f"Load the browser selection to deck {side}", "browse", "note", load),
        (f"{p}-ch-cue", "CUE A/B", "button", f"CUE {side}", f"Headphone cue deck {side}", "mixer", "note", pfl),
        (f"{p}-fader", "Volume fader", "fader", f"VOLUME {side}", f"Channel fader deck {side}", "mixer", "cc", fader),
        (f"{p}-pitch", "Pitch Fader", "fader", "PITCH", f"Tempo fader deck {side}", "deck", "cc", pitch),
        (f"{p}-jog", "Touch sensitive platter", "jog", "JOG", f"Scratch or nudge deck {side}; touch is a hint wire", "deck", "cc", jog),
        (f"{p}-pitch-bend-minus", "Pitch Control", "button", "PITCH BEND -", f"Momentary slow-down on deck {side} (hint)", "deck", "note", bend_m),
        (f"{p}-pitch-bend-plus", "Pitch Control", "button", "PITCH BEND +", f"Momentary speed-up on deck {side} (hint)", "deck", "note", bend_p),
    ]  # fmt: skip
    out: list[Control] = []
    for cid, fig, typ, label, does, section, kind, num in rows:
        x, y, w, h = _at(cid)
        out.append(Control(cid, fig, typ, label, does, x, y, w, h, section, Wire(CH, kind, num)))
    return out


def _centre_strip() -> list[Control]:
    rows: list[tuple[str, str, str, str, str, str, str, int]] = [
        ("master", "MAIN LEVEL", "knob", "MAIN LEVEL", "Master output level", "mixer", "cc", 48),
        ("cue-level", "Cue Volume", "knob", "CUE LEVEL", "Headphone cue level", "mixer", "cc", 49),
        ("browse", "Navigation Control", "encoder", "BROWSE", "Scroll the track list", "browse", "cc", 50),
        ("browse-left", "Navigation Control", "button", "LEFT", "Browser left (hint)", "browse", "note", 48),
        ("browse-right", "Navigation Control", "button", "RIGHT", "Browser right (hint)", "browse", "note", 49),
        ("crossfader", "Cross Fader", "crossfader", "CROSSFADER", "Blend deck A and deck B", "mixer", "cc", 64),
    ]
    out: list[Control] = []
    for cid, fig, typ, label, does, section, kind, num in rows:
        x, y, w, h = _at(cid)
        out.append(Control(cid, fig, typ, label, does, x, y, w, h, section, Wire(CH, kind, num)))
    return out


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
    controls = [*_deck(1), *_deck(2), *_centre_strip()]
    known = {c.id for c in controls}
    missing = sorted(known - set(_PX))
    extra = sorted(set(_PX) - known)
    if missing or extra:
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing} extra={extra}")
    if len(known) != len(controls):
        raise SystemExit("[ERROR] duplicate control ids")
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
            "source": "Behringer CMD MICRO MIDI MAP, one-page chart, top-panel drawing",
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "provenance": (
                "behringer.com/assets/CMD_MICRO_MAP.pdf via web.archive.org snapshot 20140513150129; "
                "control names from the CMD Micro Quick Start Guide, Step 2: Controls"
            ),
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Trace on a 72 dpi page render with a 10 px grid and white-fill component extents. "
                "Knob: visible cap. Button and pad: outer border. Jog: outer platter ring. "
                "Fader: slot travel with cap width."
            ),
            "repeat_spread_mm": spread,
            "repeat_controls": sorted(_PX_REPEAT),
            "repeat_pass": ["primary trace (outer border)", "second independent trace (white fill)"],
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
        "display_name": DISPLAY_NAME,
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": (
                "Behringer CMD Micro Quick Start Guide, Specifications: Dimensions (W x D x H) 381 x 102 x 54 mm"
            ),
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/behringer-cmd-micro.ts",
            "positions": (
                "measured trace of the CMD MICRO MIDI MAP top-panel drawing; "
                f"reference: tools/deck-diagrams/devices/{DEVICE}/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "jog TOUCH wires (C#-1, D-1) fold into the jog control; the map hints them",
            "rear USB socket and battery compartment",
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
