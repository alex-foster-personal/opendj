"""Build the Hercules DJ Control AIR practice-replica panel pair (ADR-0137, issue #10924).

Writes tools/deck-diagrams/devices/hercules-dj-control-air/panel.reference.json and panel.json.

Sources:
- Panel size 350 x 220 mm (W x D): Hercules DJ Control AIR product page, Mechanical specifications
  (casing 13.78 x 8.66 x 1.18 in / 35 x 22 x 3 cm). The traced plate aspect (1.591) matches it.
- Positions: the top-panel line drawing on page 1 of the multilingual quick-start sheet
  UK_US_FR_NL_IT_DE_ES_DJcontrolAir.pdf (ts.hercules.com manuals/DJ_AIR), plate clipped at PDF
  points (518.47, 124.05)-(1002.42, 428.25) and rendered at 300 dpi (2017 x 1269 px, not committed).
  The drawing is vector art, so each box is the bounding box of the control's drawn cap.
- Wire identities: apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-control-air.ts (reference
  manual section D.2). Mixxx-derived midi.json and layout.json in the device dir are not used.

Physical controls: 19 per deck plus 14 in the centre strip = 52. The jog folds the scratch-mode
CC and the jog-pressure note into its `does` text. Each deck's 4 pads are one hit target with named
LOOPS / EFFECTS / SAMPLE layers. The AIR has no SHIFT layer, so every `shift_midi` is null. The
headphone Cue, Mix and volume -/+ buttons sit on the front face, not the top panel, and stay out.

Run: uv run python tools/deck-diagrams/scripts/build_hercules_dj_control_air_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 350.0
PANEL_D_MM = 220.0
DEVICE = "hercules-dj-control-air"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "8e0607c8d20daaa116f6720f765f504004d2d7d86f9cbe8f42e694aa9c9be234"
SOURCE_IMAGE_SHA256 = "b61740d56b72e174ac60a22673ed232c3460391bd1b7cca1545044774589a6ed"
IMAGE_PX = (2017, 1269)
PLATE_PX = {"x0": 0, "x1": 2016, "y0": 0, "y1": 1268}
MM_PER_PX_X = round(PANEL_W_MM / (PLATE_PX["x1"] - PLATE_PX["x0"] + 1), 5)
MM_PER_PX_Y = round(PANEL_D_MM / (PLATE_PX["y1"] - PLATE_PX["y0"] + 1), 5)
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10924"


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


_PX: dict[str, tuple[int, int, int, int]] = {
    "d1-jog": (36, 547, 614, 1125),
    "d2-jog": (1401, 547, 1980, 1125),
    "d1-sync-toggle": (88, 29, 180, 88),
    "d2-sync-toggle": (1837, 29, 1929, 88),
    "d1-pitch-bend-minus": (30, 101, 122, 160),
    "d1-pitch-bend-plus": (145, 101, 237, 159),
    "d2-pitch-bend-minus": (1779, 101, 1871, 160),
    "d2-pitch-bend-plus": (1894, 101, 1986, 159),
    "d1-pitch-fader": (53, 231, 208, 489),
    "d2-pitch-fader": (1810, 230, 1965, 489),
    "d1-pad-1": (286, 119, 423, 255),
    "d1-pad-2": (451, 119, 587, 255),
    "d1-pad-3": (286, 284, 423, 421),
    "d1-pad-4": (451, 284, 587, 421),
    "d2-pad-1": (1428, 119, 1565, 255),
    "d2-pad-2": (1592, 119, 1729, 255),
    "d2-pad-3": (1428, 284, 1565, 421),
    "d2-pad-4": (1592, 284, 1729, 421),
    "d1-rewind": (381, 468, 473, 526),
    "d1-forward": (496, 468, 588, 526),
    "d2-rewind": (1428, 468, 1520, 526),
    "d2-forward": (1543, 468, 1635, 526),
    "d1-cue": (65, 1160, 170, 1230),
    "d1-play-toggle": (258, 1160, 364, 1230),
    "d2-cue": (1652, 1160, 1758, 1230),
    "d2-play-toggle": (1846, 1160, 1951, 1230),
    "d1-listen": (753, 641, 832, 686),
    "d2-listen": (1184, 641, 1262, 686),
    "d1-load": (862, 615, 941, 659),
    "d2-load": (1075, 615, 1154, 659),
    "ch1-fader": (741, 760, 850, 1025),
    "ch2-fader": (1165, 760, 1275, 1025),
    "ch1-eq-high": (743, 134, 828, 220),
    "ch1-eq-mid": (743, 261, 828, 347),
    "ch1-eq-low": (743, 387, 828, 474),
    "ch2-eq-high": (1186, 134, 1272, 220),
    "ch2-eq-mid": (1186, 261, 1272, 347),
    "ch2-eq-low": (1186, 387, 1272, 474),
    "crossfader": (855, 1099, 1158, 1213),
    "select-up": (968, 208, 1047, 253),
    "loops-mode": (879, 281, 946, 324),
    "effects-mode": (975, 281, 1041, 324),
    "sample-mode": (1069, 281, 1136, 324),
    "select-down": (968, 352, 1047, 397),
    "browse-up": (968, 460, 1047, 504),
    "folders": (862, 501, 941, 545),
    "files": (1075, 501, 1154, 545),
    "browse-down": (968, 545, 1047, 589),
    "record": (968, 796, 1047, 840),
    "magic": (968, 868, 1047, 912),
    "scratch-toggle": (968, 940, 1047, 984),
    "air-sensor": (952, 38, 1063, 88),
}

# Second, independent trace: dark-fill connected components found on the raster render.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-pad-2": (450, 119, 589, 257),
    "d1-play-toggle": (256, 1158, 366, 1233),
    "d1-sync-toggle": (92, 35, 175, 84),
    "d2-pad-3": (1427, 284, 1566, 422),
    "d2-cue": (1650, 1158, 1760, 1233),
    "record": (963, 790, 1053, 847),
    "d1-load": (856, 609, 947, 666),
    "loops-mode": (874, 275, 952, 331),
    "d2-rewind": (1432, 473, 1515, 523),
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
        ax, ay = _centre(_PX[cid])
        bx, by = _centre(px2)
        worst = max(worst, ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
    return round(worst, 1)


def _at(cid: str) -> tuple[float, float, float, float]:
    return _mm_box(_PX[cid])


def _note(id_: int) -> Wire:
    return Wire(1, "note", id_)


def _cc(id_: int) -> Wire:
    return Wire(1, "cc", id_)


# Per-deck wire ids from the map (D.2): deck 1 then deck 2.
DECK_WIRES: dict[int, dict[str, int]] = {
    1: {
        "cue": 0x11,
        "play": 0x12,
        "sync": 0x13,
        "listen": 0x14,
        "load": 0x15,
        "bend_minus": 0x0D,
        "bend_plus": 0x0E,
        "rewind": 0x0F,
        "forward": 0x10,
        "jog": 0x30,
        "jog_scratch": 0x32,
        "jog_pressure": 0x16,
        "pitch": 0x34,
        "volume": 0x36,
        "treble": 0x37,
        "mid": 0x38,
        "bass": 0x39,
        "loop_pad": 0x09,
        "effect_pad": 0x01,
        "sample_pad": 0x05,
    },
    2: {
        "cue": 0x27,
        "play": 0x28,
        "sync": 0x29,
        "listen": 0x2A,
        "load": 0x2B,
        "bend_minus": 0x23,
        "bend_plus": 0x24,
        "rewind": 0x25,
        "forward": 0x26,
        "jog": 0x31,
        "jog_scratch": 0x33,
        "jog_pressure": 0x2C,
        "pitch": 0x35,
        "volume": 0x3B,
        "treble": 0x3C,
        "mid": 0x3D,
        "bass": 0x3E,
        "loop_pad": 0x1F,
        "effect_pad": 0x17,
        "sample_pad": 0x1B,
    },
}

# mode id -> (label, DECK_WIRES key of pad 1's note); the map binds LOOPS and hints the others.
PAD_LAYER_MODES: dict[str, tuple[str, str]] = {
    "beat_loop": ("LOOPS", "loop_pad"),
    "instant_fx": ("EFFECTS", "effect_pad"),
    "sampler": ("SAMPLE", "sample_pad"),
}


def _pad_layers(deck: int, pad: int) -> dict[str, object]:
    wires = DECK_WIRES[deck]
    return {
        mode: {
            "label": f"{label} PAD {pad}",
            "does": f"{label} pad {pad} (deck {deck})",
            "midi": asdict(_note(wires[key] + pad - 1)),
            "shift_midi": None,
        }
        for mode, (label, key) in PAD_LAYER_MODES.items()
    }


def _deck(deck: int) -> list[Control]:
    w = DECK_WIRES[deck]
    ch = f"ch{deck}"
    jog_does = f"Scratch or nudge; scratch mode sends cc {w['jog_scratch']:#04x} and a press sends note {w['jog_pressure']:#04x}"
    rows: list[tuple[str, str, str, str, str, str, Wire]] = [
        (f"d{deck}-jog", "1", "jog", "JOG", jog_does, "deck", _cc(w["jog"])),
        (f"d{deck}-sync-toggle", "16", "button", "SYNC", "Beat sync", "deck", _note(w["sync"])),
        (f"d{deck}-pitch-bend-minus", "17", "button", "PITCH -", "Pitch bend down", "deck", _note(w["bend_minus"])),
        (f"d{deck}-pitch-bend-plus", "17", "button", "PITCH +", "Pitch bend up", "deck", _note(w["bend_plus"])),
        (f"d{deck}-pitch-fader", "18", "fader", "PITCH", "Tempo fader", "deck", _cc(w["pitch"])),
        (f"d{deck}-rewind", "19", "button", "REWIND", "Fast rewind", "deck", _note(w["rewind"])),
        (f"d{deck}-forward", "19", "button", "FORWARD", "Fast forward", "deck", _note(w["forward"])),
        (f"d{deck}-cue", "20", "button", "CUE", "Cue point", "deck", _note(w["cue"])),
        (f"d{deck}-play-toggle", "21", "button", "PLAY/PAUSE", "Start or pause", "deck", _note(w["play"])),
        (f"d{deck}-listen", "10", "button", "PFL", "Headphone pre-listen", "mixer", _note(w["listen"])),
        (
            f"d{deck}-load",
            "9",
            "button",
            f"LOAD {'AB'[deck - 1]}",
            "Load the browsed track",
            "browse",
            _note(w["load"]),
        ),
        (f"{ch}-fader", "14", "fader", "VOLUME", "Channel volume", "mixer", _cc(w["volume"])),
        (f"{ch}-eq-high", "7", "knob", "TREBLE", "Treble EQ", "mixer", _cc(w["treble"])),
        (f"{ch}-eq-mid", "7", "knob", "MID", "Mid EQ", "mixer", _cc(w["mid"])),
        (f"{ch}-eq-low", "7", "knob", "BASS", "Bass EQ", "mixer", _cc(w["bass"])),
    ]
    out: list[Control] = []
    for cid, fig, typ, label, does, section, midi in rows:
        x, y, ww, h = _at(cid)
        out.append(Control(cid, fig, typ, label, f"{does} (deck {deck})", x, y, ww, h, section, midi))
    for pad in range(1, 5):
        cid = f"d{deck}-pad-{pad}"
        x, y, ww, h = _at(cid)
        out.append(
            Control(
                cid,
                "2",
                "pad",
                f"PAD {pad}",
                f"Performance pad {pad} (deck {deck}; Loops / Effects / Sample select the layer)",
                x,
                y,
                ww,
                h,
                "performance",
                _note(w["loop_pad"] + pad - 1),
            )
        )
    return out


def _centre_strip() -> list[Control]:
    rows: list[tuple[str, str, str, str, str, str, Wire]] = [
        ("crossfader", "15", "crossfader", "CROSSFADER", "Blend decks", "mixer", _cc(0x3A)),
        ("air-sensor", "4", "knob", "AIR SENSOR", "Hand-distance proximity sensor (0 to 10 cm)", "effect", _cc(0x3F)),
        ("loops-mode", "6", "button", "LOOPS", "Pads play loops", "performance", _note(0x37)),
        ("effects-mode", "6", "button", "EFFECTS", "Pads trigger effects", "performance", _note(0x38)),
        ("sample-mode", "6", "button", "SAMPLE", "Pads trigger samples", "performance", _note(0x2F)),
        ("select-up", "6", "button", "SELECT UP", "Step the pad selection up", "performance", _note(0x32)),
        ("select-down", "6", "button", "SELECT DOWN", "Step the pad selection down", "performance", _note(0x31)),
        ("browse-up", "8", "button", "BROWSE UP", "Move up in the browser", "browse", _note(0x33)),
        ("browse-down", "8", "button", "BROWSE DOWN", "Move down in the browser", "browse", _note(0x34)),
        ("folders", "8", "button", "FOLDERS", "Folder browser; press again to expand", "browse", _note(0x36)),
        ("files", "8", "button", "FILES", "Files browser", "browse", _note(0x35)),
        ("record", "11", "button", "REC", "Record the mix", "mixer", _note(0x30)),
        ("magic", "12", "button", "MAGIC", "Split the loop into 4 samples", "effect", _note(0x2E)),
        ("scratch-toggle", "13", "button", "SCRATCH", "Jog scratch mode on/off", "deck", _note(0x2D)),
    ]
    out: list[Control] = []
    for cid, fig, typ, label, does, section, midi in rows:
        x, y, w, h = _at(cid)
        out.append(Control(cid, fig, typ, label, does, x, y, w, h, section, midi))
    return out


def _snap_half(v: float) -> float:
    return round(v * 2) / 2


def _aligned_groups(values: dict[str, float], tol_mm: float = 1.2) -> dict[str, float]:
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
    if set(_PX) != known:
        missing = sorted(known - set(_PX))
        extra = sorted(set(_PX) - known)
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing} extra={extra}")
    return controls


def _control_document(control: Control) -> dict[str, object]:
    row: dict[str, object] = asdict(control)
    if control.type == "pad":
        deck = int(control.id[1])
        pad = int(control.id.rsplit("-", 1)[1])
        row["pad_layer_group"] = f"d{deck}"
        row["pad_layers"] = _pad_layers(deck, pad)
    return row


def build_reference() -> dict[str, object]:
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": (
                "Hercules DJ Control AIR quick-start sheet UK_US_FR_NL_IT_DE_ES_DJcontrolAir.pdf page 1 "
                "top-panel line drawing (plate clip rendered at 300 dpi, 2017 x 1269 px)"
            ),
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Vector bounding boxes. Button and pad: dark cap. Knob: cap circle. Jog: platter ring. "
                "Fader and crossfader: tick-scale extent of the slot. AIR sensor: centre window of the Min/Max meter."
            ),
            "repeat_spread_mm": repeat_spread_mm(),
            "repeat_controls": sorted(_PX_REPEAT),
            "repeat_pass": sorted(_PX_REPEAT),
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
            raise SystemExit(f"[ERROR] {c.id} outside panel {(c.x, c.y, c.w, c.h)}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "display_name": "2-channel DJ controller with motion sensor",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": "HERCULES_DJ_CONTROL_AIR_MAP",
        "sources": {
            "panel_size": (
                "Hercules DJ Control AIR product page, Mechanical specifications: "
                "casing 13.78 x 8.66 x 1.18 in / 35 x 22 x 3 cm (W x D x H)"
            ),
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-control-air.ts",
            "positions": (
                "measured trace of the quick-start sheet top-panel drawing, normalised for the renderer; "
                "reference: devices/hercules-dj-control-air/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "headphone Cue, Mix and volume -/+ buttons are on the front face, not the top panel (hint-only wires)",
            "jog scratch-mode CC and jog pressure note fold into the jog control",
            "pads mode display, beat LEDs and the proximity meter LEDs are indicators only",
            "EFFECTS and SAMPLE pad layers, browse, mode, REC, MAGIC, SCRATCH and the AIR sensor are hint-only",
            "no SHIFT layer: the D.2 chart publishes none",
        ],
        "pad_layer_groups": {
            f"d{deck}": {
                "label": f"Deck {deck} pad layer",
                "default_mode": "beat_loop",
                "modes": [{"id": mode, "label": row[0]} for mode, row in PAD_LAYER_MODES.items()],
            }
            for deck in (1, 2)
        },
        "controls": [_control_document(c) for c in controls],
    }


if __name__ == "__main__":
    reference = build_reference()
    REFERENCE_OUT.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")
    panel = build()
    PANEL_OUT.write_text(json.dumps(panel, indent=1) + "\n", encoding="utf-8")
    n = len(panel["controls"])
    spread = reference["trace"]["repeat_spread_mm"]
    print(f"[OK] wrote {REFERENCE_OUT.name} and {PANEL_OUT.name} ({n} controls, repeat spread {spread} mm)")
