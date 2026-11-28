"""Build the Denon DJ MC6000MK2 practice-replica panel pair (ADR-0137, issue #10910).

Writes tools/deck-diagrams/devices/denon-mc6000mk2/panel.reference.json and panel.json.

Sources:
- Panel size 460.0 x 255.0 mm (W x D): Denon DJ MC6000MK2 Owner's Manual, Dimensions (manual p. 30).
- Positions: the top-view drawing on that Dimensions page (MC6000MK2_ENGLISH.pdf, PDF page 36,
  cdn.inmusicbrands.com/denondj/MC6000Mk2/), clipped to the top-face outline at PDF points
  (76.832, 107.442)-(418.752, 296.979) and rendered at 300 dpi (1425 x 791 px, not committed).
  The clip aspect (1.804) matches 460 x 255. Figure numbers follow the "Part names and functions"
  top-panel key (manual pp. 20-23), counting its circled marks 1 to 45 in order.
- Wire identities: apps/webui/frontend/src/lib/rb/midi/maps/denon-mc6000mk2.ts (owner's manual MIDI
  command list). Mixxx-derived midi.json and layout.json in the device dir are not used.

Physical controls: 23 per deck side, 12 per FX unit, 7 mic, 3 master/booth, 7 per mixer strip and
15 in the centre browse strip = 123. One physical deck-side control serves two deck layers (left
1/3, right 2/4); its wire is the deck 1 (ch 1) or deck 2 (ch 3) layer, and the map repeats it on the
deck 3 (ch 2) and deck 4 (ch 4) channels. The hot-cue pads carry HOT CUE and SAMPLE layers. The
chart publishes no SHIFT wires, so every `shift_midi` is null. The pitch sliders send pitch-bend
messages, which the panel wire format (note / cc) cannot hold, so their `midi` is null.

Run: uv run python tools/deck-diagrams/scripts/build_denon_mc6000mk2_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 460.0
PANEL_D_MM = 255.0
DEVICE = "denon-mc6000mk2"
DISPLAY_NAME = "4-deck DJ controller with mixer"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "a5165c5a2f163311f32d1a6fec830b987c18c6555b175fcb4a5012fc935f7d57"
SOURCE_IMAGE_SHA256 = "0a74ff511fd8f00e1bd30af8ccf8a04fa4f397f4720133489d0a81650fa064e1"
IMAGE_PX = (1425, 791)
PLATE_PX = {"x0": 0, "x1": 1424, "y0": 0, "y1": 790}
MM_PER_PX_X = round(PANEL_W_MM / (PLATE_PX["x1"] - PLATE_PX["x0"] + 1), 5)
MM_PER_PX_Y = round(PANEL_D_MM / (PLATE_PX["y1"] - PLATE_PX["y0"] + 1), 5)
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10910"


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


# Primary trace: the drawn cap of each control. Buttons, pads and knobs are flood-filled cap regions on
# the raster; jogs are the platter ring vector box; faders and the crossfader are read by hand on a
# 10 px grid (cap width by slot or tick length); small selector knobs are the drawn circle.
_PX: dict[str, tuple[int, int, int, int]] = {
    "fx1-efx1": (152, 75, 188, 112),
    "fx1-efx1-on": (147, 135, 193, 150),
    "fx1-efx2": (241, 73, 285, 116),
    "fx1-efx2-on": (240, 135, 286, 150),
    "fx1-efx3": (334, 73, 378, 116),
    "fx1-efx3-on": (333, 135, 379, 150),
    "fx1-beats": (426, 72, 471, 117),
    "fx1-assign-3": (163, 182, 177, 196),
    "fx1-assign-1": (220, 177, 244, 201),
    "fx1-assign-2": (282, 177, 306, 201),
    "fx1-assign-4": (349, 182, 363, 196),
    "fx1-tap": (436, 172, 461, 197),
    "d1-loop-in": (142, 228, 197, 243),
    "d1-loop-out": (235, 228, 290, 243),
    "d1-loop-minus": (324, 224, 349, 247),
    "d1-auto-loop": (375, 228, 430, 243),
    "d1-loop-plus": (457, 224, 481, 247),
    "d1-pad-1": (142, 273, 197, 294),
    "d1-pad-2": (235, 273, 290, 294),
    "d1-pad-3": (328, 273, 383, 294),
    "d1-pad-4": (421, 273, 476, 294),
    "d1-deck-1": (152, 315, 186, 349),
    "d1-deck-3": (158, 366, 182, 390),
    "d1-shift": (231, 320, 295, 343),
    "d1-sample": (437, 315, 462, 338),
    "d1-censor": (441, 375, 457, 391),
    "d1-key-lock": (74, 474, 89, 487),
    "d1-vinyl": (441, 682, 456, 697),
    "d1-sync-toggle": (147, 736, 193, 754),
    "d1-cue": (240, 727, 298, 763),
    "d1-play-toggle": (321, 727, 379, 763),
    "d1-pitch-bend-minus": (415, 732, 442, 758),
    "d1-pitch-bend-plus": (455, 732, 482, 758),
    "fx2-efx1": (957, 77, 993, 112),
    "fx2-efx1-on": (952, 135, 998, 150),
    "fx2-efx2": (1046, 73, 1090, 116),
    "fx2-efx2-on": (1045, 135, 1091, 150),
    "fx2-efx3": (1139, 73, 1183, 116),
    "fx2-efx3-on": (1138, 135, 1184, 150),
    "fx2-beats": (1231, 72, 1277, 117),
    "fx2-assign-3": (968, 182, 983, 196),
    "fx2-assign-1": (1025, 177, 1049, 201),
    "fx2-assign-2": (1087, 177, 1111, 201),
    "fx2-assign-4": (1154, 182, 1169, 196),
    "fx2-tap": (1241, 172, 1267, 197),
    "d2-loop-in": (948, 228, 1003, 243),
    "d2-loop-out": (1041, 228, 1096, 243),
    "d2-loop-minus": (1129, 224, 1153, 247),
    "d2-auto-loop": (1180, 228, 1235, 243),
    "d2-loop-plus": (1262, 224, 1286, 247),
    "d2-pad-1": (948, 273, 1003, 294),
    "d2-pad-2": (1041, 273, 1096, 294),
    "d2-pad-3": (1133, 273, 1189, 294),
    "d2-pad-4": (1226, 273, 1281, 294),
    "d2-deck-2": (959, 315, 992, 348),
    "d2-deck-4": (963, 366, 987, 390),
    "d2-shift": (1036, 320, 1100, 343),
    "d2-sample": (1242, 315, 1266, 338),
    "d2-censor": (1246, 375, 1262, 391),
    "d2-key-lock": (1334, 474, 1349, 488),
    "d2-vinyl": (1246, 682, 1262, 697),
    "d2-sync-toggle": (952, 736, 998, 754),
    "d2-cue": (1045, 727, 1103, 763),
    "d2-play-toggle": (1126, 727, 1184, 763),
    "d2-pitch-bend-minus": (1219, 732, 1247, 758),
    "d2-pitch-bend-plus": (1261, 732, 1287, 758),
    "mic1-level": (60, 113, 104, 157),
    "mic2-level": (64, 201, 100, 236),
    "mic-on-1": (54, 282, 69, 297),
    "mic-on-2": (94, 282, 109, 297),
    "ducking": (74, 344, 89, 359),
    "echo-on-1": (54, 406, 69, 421),
    "echo-on-2": (94, 406, 109, 421),
    "master-level": (1316, 110, 1369, 163),
    "booth-level": (1320, 238, 1364, 282),
    "ch3-eq-high": (511, 221, 554, 265),
    "ch3-eq-mid": (515, 312, 550, 348),
    "ch3-eq-low": (511, 395, 554, 438),
    "ch3-cue": (513, 464, 552, 478),
    "ch1-level": (586, 145, 621, 181),
    "ch1-eq-high": (586, 225, 621, 261),
    "ch1-eq-mid": (586, 312, 621, 348),
    "ch1-eq-low": (586, 399, 621, 435),
    "ch1-cue": (579, 459, 628, 483),
    "ch2-eq-high": (803, 225, 838, 261),
    "ch2-eq-mid": (803, 312, 838, 348),
    "ch2-eq-low": (803, 399, 838, 435),
    "ch2-cue": (796, 459, 845, 483),
    "ch4-level": (874, 145, 909, 181),
    "ch4-eq-high": (874, 225, 909, 261),
    "ch4-eq-mid": (874, 312, 909, 348),
    "ch4-eq-low": (874, 399, 909, 435),
    "ch4-cue": (872, 464, 911, 478),
    "filter-l": (655, 128, 691, 164),
    "filter-r": (733, 128, 768, 163),
    "filter-on-l": (650, 188, 696, 203),
    "filter-on-r": (728, 188, 773, 203),
    "load-l": (643, 225, 701, 275),
    "load-r": (723, 225, 781, 275),
    "track-select": (689, 264, 734, 309),
    "back": (643, 298, 701, 348),
    "fwd": (723, 298, 781, 348),
    "panel": (641, 366, 666, 390),
    "view": (681, 365, 704, 391),
    "area": (718, 366, 743, 391),
    "list": (758, 366, 782, 390),
    "xf-link": (688, 419, 736, 442),
    "d1-jog": (147, 374, 472, 699),
    "d2-jog": (952, 374, 1277, 699),
    "d1-pitch-fader": (57, 542, 107, 753),
    "d2-pitch-fader": (1317, 542, 1368, 753),
    "ch3-fader": (510, 514, 574, 679),
    "ch1-fader": (603, 514, 666, 679),
    "ch2-fader": (758, 514, 821, 679),
    "ch4-fader": (851, 514, 914, 679),
    "crossfader": (630, 707, 795, 780),
    "ch3-source": (514, 81, 552, 119),
    "ch1-source": (585, 81, 623, 120),
    "ch2-source": (804, 81, 843, 120),
    "ch4-source": (875, 81, 914, 120),
    "booth-assign": (1323, 336, 1362, 376),
    "ch3-level": (515, 145, 550, 181),
    "ch2-level": (803, 145, 838, 181),
}

# Second, independent trace: vector path bounding boxes snapped from the PDF drawing.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "fx1-efx1": (149, 74, 190, 114),
    "fx1-efx1-on": (147, 135, 193, 149),
    "fx1-efx2": (242, 74, 283, 114),
    "fx1-efx2-on": (240, 135, 286, 149),
    "fx1-efx3": (335, 74, 376, 114),
    "fx1-efx3-on": (333, 135, 378, 149),
    "fx1-beats": (427, 73, 470, 115),
    "fx1-assign-3": (162, 181, 177, 196),
    "fx1-assign-4": (348, 181, 363, 196),
    "fx1-tap": (436, 171, 461, 197),
    "d1-loop-in": (142, 227, 197, 242),
    "d1-loop-out": (235, 227, 290, 242),
    "d1-auto-loop": (375, 227, 430, 242),
    "d1-pad-1": (142, 272, 197, 293),
    "d1-pad-2": (235, 272, 290, 293),
    "d1-pad-3": (328, 272, 383, 293),
    "d1-pad-4": (421, 272, 476, 293),
    "d1-deck-1": (155, 316, 185, 346),
    "d1-deck-3": (158, 365, 182, 390),
    "d1-sample": (438, 316, 459, 336),
    "d1-censor": (441, 375, 457, 390),
    "d1-key-lock": (74, 473, 89, 489),
    "d1-vinyl": (441, 681, 456, 696),
    "d1-sync-toggle": (147, 735, 193, 753),
    "d1-cue": (240, 726, 298, 763),
    "d1-play-toggle": (320, 726, 379, 763),
    "fx2-efx1": (955, 74, 995, 114),
    "fx2-efx1-on": (952, 135, 998, 149),
    "fx2-efx2": (1048, 74, 1088, 114),
    "fx2-efx2-on": (1045, 135, 1091, 149),
    "fx2-efx3": (1141, 74, 1181, 114),
    "fx2-efx3-on": (1138, 135, 1184, 149),
    "fx2-beats": (1233, 73, 1275, 115),
    "fx2-assign-3": (968, 181, 982, 196),
    "fx2-assign-4": (1154, 181, 1168, 196),
    "fx2-tap": (1241, 171, 1267, 197),
    "d2-loop-in": (948, 227, 1003, 242),
    "d2-loop-out": (1041, 227, 1096, 242),
    "d2-auto-loop": (1180, 227, 1235, 242),
    "d2-pad-1": (948, 272, 1003, 293),
    "d2-pad-2": (1040, 272, 1096, 293),
    "d2-pad-3": (1133, 272, 1188, 293),
    "d2-pad-4": (1226, 272, 1281, 293),
    "d2-deck-2": (960, 316, 990, 346),
    "d2-deck-4": (963, 365, 987, 390),
    "d2-sample": (1243, 316, 1264, 336),
    "d2-censor": (1246, 375, 1262, 390),
    "d2-key-lock": (1334, 473, 1350, 489),
    "d2-vinyl": (1246, 681, 1262, 696),
    "d2-sync-toggle": (952, 735, 998, 753),
    "d2-cue": (1045, 726, 1103, 763),
    "d2-play-toggle": (1126, 726, 1184, 763),
    "mic1-level": (61, 114, 102, 155),
    "mic2-level": (61, 197, 102, 238),
    "mic-on-1": (54, 282, 69, 296),
    "mic-on-2": (94, 282, 109, 296),
    "ducking": (74, 344, 89, 358),
    "echo-on-1": (54, 406, 69, 420),
    "echo-on-2": (94, 406, 109, 420),
    "master-level": (1317, 111, 1367, 161),
    "booth-level": (1322, 239, 1362, 280),
    "ch3-eq-high": (512, 222, 553, 263),
    "ch3-eq-mid": (512, 309, 553, 350),
    "ch3-eq-low": (512, 396, 553, 436),
    "ch3-cue": (513, 463, 552, 478),
    "ch1-level": (586, 146, 621, 179),
    "ch1-eq-high": (583, 222, 624, 263),
    "ch1-eq-mid": (583, 309, 624, 350),
    "ch1-eq-low": (583, 396, 624, 436),
    "ch2-eq-high": (800, 222, 841, 263),
    "ch2-eq-mid": (800, 309, 841, 350),
    "ch2-eq-low": (800, 396, 841, 436),
    "ch4-level": (874, 146, 909, 179),
    "ch4-eq-high": (871, 222, 912, 263),
    "ch4-eq-mid": (871, 309, 912, 350),
    "ch4-eq-low": (871, 396, 912, 436),
    "ch4-cue": (872, 463, 911, 478),
    "filter-l": (656, 129, 690, 162),
    "filter-r": (733, 129, 768, 162),
    "filter-on-l": (650, 187, 696, 202),
    "filter-on-r": (728, 187, 773, 202),
    "track-select": (697, 271, 727, 301),
    "panel": (643, 367, 664, 388),
    "view": (682, 367, 703, 388),
    "area": (721, 367, 742, 388),
    "list": (760, 367, 780, 388),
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


def _note(ch: int, id_: int) -> Wire:
    return Wire(ch, "note", id_)


def _cc(ch: int, id_: int) -> Wire:
    return Wire(ch, "cc", id_)


# Deck layer -> channel, as in the map: left 1/3 on ch 1/2, right 2/4 on ch 3/4.
DECK_CH = {1: 1, 3: 2, 2: 3, 4: 4}
DECK_CHANGE_NOTE = {1: 0x03, 2: 0x08, 3: 0x09, 4: 0x0A}
HOT_CUE_NOTES = (0x17, 0x18, 0x19, 0x20)
SAMPLE_NOTES = (0x21, 0x22, 0x23, 0x24)


@dataclass(frozen=True)
class FxUnit:
    """One FX unit's wires on ch 1 (EFX1-3 knobs and switches, BEATS knob and press, TAP, CH ASSIGN 1-4)."""

    knobs: tuple[int, int, int]
    switches: tuple[int, int, int]
    beats: int
    beats_press: int
    tap: int
    assign: tuple[int, int, int, int]


FX_UNITS: dict[int, FxUnit] = {
    1: FxUnit((0x55, 0x56, 0x57), (0x15, 0x12, 0x13), 0x58, 0x40, 0x46, (0x58, 0x59, 0x5A, 0x5B)),
    2: FxUnit((0x59, 0x5A, 0x5B), (0x55, 0x52, 0x53), 0x5C, 0x41, 0x47, (0x5C, 0x5D, 0x5E, 0x5F)),
}

# mixer strip CHn -> deck n: (CUE note, LEVEL, HI, MID, LOW, FADER cc, input source PC note).
STRIP_WIRES: dict[int, tuple[int, int, int, int, int, int, int]] = {
    1: (0x01, 0x01, 0x02, 0x03, 0x04, 0x05, 0x2F),
    2: (0x02, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x4F),
    3: (0x05, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x6D),
    4: (0x07, 0x11, 0x12, 0x13, 0x14, 0x15, 0x6F),
}

# mode id -> (label, pad 1..4 notes); the map binds HOT CUE and hints SAMPLE.
PAD_LAYER_MODES: dict[str, tuple[str, tuple[int, int, int, int]]] = {
    "hot_cue": ("HOT CUE", HOT_CUE_NOTES),
    "sampler": ("SAMPLE", SAMPLE_NOTES),
}

Row = tuple[str, str, str, str, str, str, Wire | None]


def _pad_layers(side: int, pad: int) -> dict[str, object]:
    ch = DECK_CH[side]
    return {
        mode: {
            "label": f"{label} {pad}",
            "does": f"{label} pad {pad} (deck {side}/{side + 2})",
            "midi": asdict(_note(ch, notes[pad - 1])),
            "shift_midi": None,
        }
        for mode, (label, notes) in PAD_LAYER_MODES.items()
    }


def _side(side: int) -> list[Row]:
    ch = DECK_CH[side]
    other = side + 2
    shift = 0x60 if side == 1 else 0x61
    layers = f"deck {side}/{other}"
    jog_does = f"Scratch or bend ({layers}); VINYL off sends cc 0x52, a touch sends note 0x51 or 0x56"
    rows: list[Row] = [
        (f"d{side}-loop-in", "6", "button", "IN", f"Loop in point ({layers})", "deck", _note(ch, 0x37)),
        (f"d{side}-loop-out", "6", "button", "OUT", f"Loop out point ({layers})", "deck", _note(ch, 0x39)),
        (f"d{side}-loop-minus", "7", "button", "LOOP -", f"Halve the loop ({layers})", "deck", _note(ch, 0x69)),
        (f"d{side}-auto-loop", "7", "button", "AUTO LOOP", f"Auto loop on/off ({layers})", "deck", _note(ch, 0x1D)),
        (f"d{side}-loop-plus", "7", "button", "LOOP +", f"Double the loop ({layers})", "deck", _note(ch, 0x6A)),
        (
            f"d{side}-deck-{side}",
            "9",
            "button",
            f"DECK {side}",
            f"Select deck {side} on this side",
            "deck",
            _note(DECK_CH[side], DECK_CHANGE_NOTE[side]),
        ),
        (
            f"d{side}-deck-{other}",
            "9",
            "button",
            f"DECK {other}",
            f"Select deck {other} on this side",
            "deck",
            _note(DECK_CH[other], DECK_CHANGE_NOTE[other]),
        ),
        (f"d{side}-shift", "10", "button", "SHIFT", f"Shift layer ({layers})", "deck", _note(ch, shift)),
        (
            f"d{side}-key-lock",
            "11",
            "button",
            "KEY LOCK",
            f"Hold the key while the tempo changes ({layers})",
            "deck",
            _note(ch, 0x06),
        ),
        (
            f"d{side}-sample",
            "12",
            "button",
            "SAMPLE",
            f"Pads switch between hot cues and samples ({layers})",
            "performance",
            _note(ch, 0x1A),
        ),
        (f"d{side}-jog", "13", "jog", "JOG", jog_does, "deck", _cc(ch, 0x51)),
        (f"d{side}-pitch-fader", "14", "fader", "PITCH", f"Tempo fader ({layers}; sends pitch bend)", "deck", None),
        (f"d{side}-sync-toggle", "15", "button", "SYNC", f"Beat sync ({layers})", "deck", _note(ch, 0x6B)),
        (f"d{side}-cue", "16", "button", "CUE", f"Cue point ({layers})", "deck", _note(ch, 0x42)),
        (f"d{side}-play-toggle", "17", "button", "PLAY/PAUSE", f"Start or pause ({layers})", "deck", _note(ch, 0x43)),
        (f"d{side}-censor", "18", "button", "CENSOR", f"Censor ({layers})", "deck", _note(ch, 0x50)),
        (
            f"d{side}-pitch-bend-minus",
            "19",
            "button",
            "PITCH BEND -",
            f"Pitch bend down ({layers})",
            "deck",
            _note(ch, 0x0D),
        ),
        (
            f"d{side}-pitch-bend-plus",
            "19",
            "button",
            "PITCH BEND +",
            f"Pitch bend up ({layers})",
            "deck",
            _note(ch, 0x0C),
        ),
        (
            f"d{side}-vinyl",
            "20",
            "button",
            "VINYL",
            f"Jog scratch (VINYL) or bend mode ({layers})",
            "deck",
            _note(ch, 0x04),
        ),
    ]
    fx = FX_UNITS[side]
    unit = f"fx{side}"
    for i in range(3):
        rows.append(
            (
                f"{unit}-efx{i + 1}",
                "3",
                "knob",
                f"FX{side} EFX{i + 1}",
                f"Effect {i + 1} amount (FX{side})",
                "effect",
                _cc(1, fx.knobs[i]),
            )
        )
        rows.append(
            (
                f"{unit}-efx{i + 1}-on",
                "4",
                "button",
                "ON",
                f"Effect {i + 1} on/off (FX{side})",
                "effect",
                _note(1, fx.switches[i]),
            )
        )
    beats_does = f"Effect beats (FX{side}); a press sends note {fx.beats_press:#04x}"
    rows.append((f"{unit}-beats", "1", "knob", "BEATS", beats_does, "effect", _cc(1, fx.beats)))
    rows.append((f"{unit}-tap", "2", "button", "TAP", f"Tap the effect BPM (FX{side})", "effect", _note(1, fx.tap)))
    rows.extend(
        (
            f"{unit}-assign-{deck}",
            "5",
            "button",
            f"CH ASSIGN {deck}",
            f"Send deck {deck} to FX{side}",
            "effect",
            _note(1, fx.assign[deck - 1]),
        )
        for deck in (1, 2, 3, 4)
    )
    return rows


def _pads(side: int) -> list[Control]:
    out: list[Control] = []
    for pad in range(1, 5):
        cid = f"d{side}-pad-{pad}"
        x, y, w, h = _mm_box(_PX[cid])
        does = f"Hot cue {pad} (deck {side}/{side + 2}; SAMPLE switches the pads to the sampler)"
        out.append(
            Control(
                cid,
                "8",
                "pad",
                f"HOT CUE {pad}",
                does,
                x,
                y,
                w,
                h,
                "performance",
                _note(DECK_CH[side], HOT_CUE_NOTES[pad - 1]),
            )
        )
    return out


def _strip(deck: int) -> list[Row]:
    cue, level, high, mid, low, fader, source = STRIP_WIRES[deck]
    ch = f"ch{deck}"
    return [
        (
            f"{ch}-source",
            "45",
            "knob",
            f"CH{deck} SOURCE",
            f"Input source LINE or PC (CH{deck}); PC position wire shown",
            "mixer",
            _note(1, source),
        ),
        (f"{ch}-level", "44", "knob", "LEVEL", f"Input level (CH{deck})", "mixer", _cc(1, level)),
        (f"{ch}-eq-high", "43", "knob", "HI", f"High EQ (CH{deck})", "mixer", _cc(1, high)),
        (f"{ch}-eq-mid", "43", "knob", "MID", f"Mid EQ (CH{deck})", "mixer", _cc(1, mid)),
        (f"{ch}-eq-low", "43", "knob", "LOW", f"Low EQ (CH{deck})", "mixer", _cc(1, low)),
        (f"{ch}-cue", "35", "button", "CUE", f"Headphone cue (CH{deck})", "mixer", _note(1, cue)),
        (f"{ch}-fader", "37", "fader", f"CH{deck}", f"Channel fader (CH{deck})", "mixer", _cc(1, fader)),
    ]


def _centre_and_edges() -> list[Row]:
    return [
        ("filter-l", "30", "knob", "FILTER L", "Filter cutoff, left decks", "effect", _cc(1, 0x65)),
        ("filter-r", "30", "knob", "FILTER R", "Filter cutoff, right decks", "effect", _cc(1, 0x66)),
        ("filter-on-l", "29", "button", "FILTER ON L", "Filter on/off, left decks", "effect", _note(1, 0x16)),
        ("filter-on-r", "29", "button", "FILTER ON R", "Filter on/off, right decks", "effect", _note(1, 0x1E)),
        ("load-l", "28", "button", "LOAD <", "Load the browsed track on the left deck", "browse", _note(1, 0x62)),
        ("load-r", "28", "button", "LOAD >", "Load the browsed track on the right deck", "browse", _note(3, 0x63)),
        (
            "track-select",
            "27",
            "encoder",
            "TRACK SELECT",
            "Scroll the browser; a press sends note 0x28",
            "browse",
            _cc(1, 0x54),
        ),
        ("back", "26", "button", "BACK", "Move the browser cursor back", "browse", _note(1, 0x30)),
        ("fwd", "26", "button", "FWD", "Move the browser cursor forward", "browse", _note(1, 0x29)),
        ("panel", "21", "button", "PANEL", "Show or hide software panels", "browse", _note(1, 0x64)),
        ("view", "22", "button", "VIEW", "Change the software view", "browse", _note(1, 0x4C)),
        ("area", "24", "button", "AREA", "Change the browser area", "browse", _note(1, 0x4D)),
        ("list", "25", "button", "LIST", "Open the list", "browse", _note(1, 0x65)),
        ("xf-link", "23", "button", "X-F LINK", "Crossfader mode audio / video / both", "mixer", _note(1, 0x1B)),
        ("crossfader", "38", "crossfader", "CROSSFADER", "Blend left and right", "mixer", _cc(1, 0x16)),
        ("mic1-level", "31", "knob", "MIC1 LEVEL", "Mic 1 input level (analogue, no MIDI row)", "mixer", None),
        ("mic2-level", "31", "knob", "MIC2 LEVEL", "Mic 2 input level (analogue, no MIDI row)", "mixer", None),
        ("mic-on-1", "32", "button", "MIC ON 1", "Mic 1 on/off", "mixer", _note(1, 0x26)),
        ("mic-on-2", "32", "button", "MIC ON 2", "Mic 2 on/off", "mixer", _note(1, 0x27)),
        ("ducking", "33", "button", "DUCKING", "Duck the master under the mic", "mixer", _note(1, 0x2A)),
        ("echo-on-1", "34", "button", "ECHO ON 1", "Mic 1 echo on/off", "mixer", _note(1, 0x44)),
        ("echo-on-2", "34", "button", "ECHO ON 2", "Mic 2 echo on/off", "mixer", _note(1, 0x45)),
        ("booth-assign", "40", "knob", "BOOTH ASSIGN", "Booth output source (no MIDI row)", "mixer", None),
        ("booth-level", "41", "knob", "BOOTH LEVEL", "Booth output level", "mixer", _cc(1, 0x1B)),
        ("master-level", "42", "knob", "MASTER LEVEL", "Master output level", "mixer", _cc(1, 0x19)),
    ]


def _controls() -> list[Control]:
    rows: list[Row] = [*_side(1), *_side(2), *(r for deck in (3, 1, 2, 4) for r in _strip(deck)), *_centre_and_edges()]
    controls: list[Control] = []
    for cid, fig, typ, label, does, section, midi in rows:
        x, y, w, h = _mm_box(_PX[cid])
        controls.append(Control(cid, fig, typ, label, does, x, y, w, h, section, midi))
    controls += [*_pads(1), *_pads(2)]
    known = {c.id for c in controls}
    if set(_PX) != known or len(known) != len(controls):
        missing = sorted(known - set(_PX))
        extra = sorted(set(_PX) - known)
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing} extra={extra}")
    return controls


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


def _control_document(control: Control) -> dict[str, object]:
    row: dict[str, object] = asdict(control)
    if control.type == "pad":
        side = int(control.id[1])
        pad = int(control.id.rsplit("-", 1)[1])
        row["pad_layer_group"] = f"d{side}"
        row["pad_layers"] = _pad_layers(side, pad)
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
                "Denon DJ MC6000MK2 Owner's Manual MC6000MK2_ENGLISH.pdf page 36 (manual p. 30, Dimensions) "
                "top-view drawing, clipped to the top-face outline and rendered at 300 dpi (1425 x 791 px)"
            ),
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Button, pad and knob: flood-filled drawn cap on the raster (white interior grown by the 2 px outline). "
                "Jog: platter ring vector box. Fader and crossfader: cap width by slot or tick length, read on a 10 px grid. "
                "Selector knobs: drawn circle. Repeat: vector path bounding boxes from the PDF."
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
        "display_name": DISPLAY_NAME,
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": "DENON_MC6000MK2_MAP",
        "sources": {
            "panel_size": "Denon DJ MC6000MK2 Owner's Manual, Dimensions (manual p. 30): 460.0 x 255.0 mm (W x D)",
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/denon-mc6000mk2.ts",
            "positions": (
                "measured trace of the owner's manual Dimensions top-view drawing, normalised for the renderer; "
                "reference: devices/denon-mc6000mk2/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "deck 3 and deck 4 layers share the left and right deck controls; the map repeats each wire on channels 2 and 4",
            "pitch sliders send pitch-bend messages, which the panel wire format cannot hold (midi null; the map binds them)",
            "MIC 1/2 LEVEL and BOOTH ASSIGN publish no MIDI row (midi null)",
            "front-panel controls (phones, pan, split cue, mic EQ, echo level, crossfader assign and contour) are not on the top panel",
            "level meter display select switch and the level meters are not MIDI controls",
            "no SHIFT layer wires: the chart publishes none",
        ],
        "pad_layer_groups": {
            f"d{side}": {
                "label": f"Deck {side}/{side + 2} pad layer",
                "default_mode": "hot_cue",
                "modes": [{"id": mode, "label": row[0]} for mode, row in PAD_LAYER_MODES.items()],
            }
            for side in (1, 2)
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
