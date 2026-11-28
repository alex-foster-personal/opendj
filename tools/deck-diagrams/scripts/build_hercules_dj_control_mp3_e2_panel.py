"""Build the Hercules MP3 e2 practice-replica panel pair (ADR-0137, issue #10926).

The pixel table is a clean-room trace of the official manual's page-10 top-face drawing.
The drawing is used locally only; this module stores its hashes and derived measurements.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 265.0
PANEL_D_MM = 187.0
DEVICE = "hercules-dj-control-mp3-e2"
MAP_CONST = "HERCULES_MP3_E2_MAP"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "ec5a4a109087082d25a516ff3154fc966f545f5c67a4ae7097726697bca73e4a"
SOURCE_IMAGE_SHA256 = "2eced7044ed05de36332a4e27012fbf252af6eaf163202f9f9d0be3912d2bed7"
SOURCE_URL = "https://ts.hercules.com/download/sound/manuals/MP3_E2/01_DJ_Control_MP3_e2_ENG.pdf"
IMAGE_PX = (1245, 1654)
PLATE_PX = {"x0": 176, "x1": 1052, "y0": 525, "y1": 1134}
MM_PER_PX_X = round(PANEL_W_MM / (PLATE_PX["x1"] - PLATE_PX["x0"] + 1), 5)
MM_PER_PX_Y = round(PANEL_D_MM / (PLATE_PX["y1"] - PLATE_PX["y0"] + 1), 5)
REPEAT_SPREAD_MM = 0.6
TRACE_DATE = "Sun 22 Nov 2026"
TRACE_ISSUE = "#10926"
UNDRAWN_WIRES = {(1, "note", 20), (1, "note", 40)}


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
    midi: Wire
    shift_midi: Wire | None = None


# Inclusive [x0, y0, x1, y1] boxes on the 1245 x 1654 page-10 render. The panel bounds
# are the outside chassis line. Boxes cover the control body, cap or platter, never its legend.
_PX: dict[str, tuple[int, int, int, int]] = {
    "d1-master-tempo": (235, 572, 282, 607),
    "d1-pitch": (235, 616, 282, 665),
    "d1-loops-fx": (380, 572, 424, 607),
    "d1-treble": (486, 570, 529, 612),
    "d1-pitch-bend-minus": (202, 698, 250, 735),
    "d1-pitch-bend-plus": (273, 698, 321, 735),
    "d1-sync": (237, 751, 279, 785),
    "d1-pad-1": (344, 625, 388, 660),
    "d1-pad-2": (414, 625, 458, 660),
    "d1-mid": (486, 637, 529, 679),
    "d1-pad-3": (344, 684, 388, 719),
    "d1-pad-4": (414, 684, 458, 719),
    "d1-bass": (486, 703, 529, 745),
    "d1-prev": (344, 751, 389, 785),
    "d1-next": (414, 751, 459, 785),
    "d1-listen": (492, 793, 531, 828),
    "d1-load": (566, 793, 611, 828),
    "d1-volume": (486, 850, 515, 1018),
    "d1-jog": (224, 814, 467, 1057),
    "d1-cue": (215, 1062, 258, 1098),
    "d1-play": (307, 1062, 350, 1098),
    "d2-master-tempo": (945, 572, 992, 607),
    "d2-pitch": (943, 616, 990, 665),
    "d2-loops-fx": (821, 572, 865, 607),
    "d2-treble": (716, 570, 759, 612),
    "d2-pitch-bend-minus": (905, 698, 953, 735),
    "d2-pitch-bend-plus": (975, 698, 1023, 735),
    "d2-sync": (943, 751, 986, 785),
    "d2-pad-1": (766, 625, 810, 660),
    "d2-pad-2": (837, 625, 881, 660),
    "d2-mid": (716, 637, 759, 679),
    "d2-pad-3": (766, 684, 810, 719),
    "d2-pad-4": (837, 684, 881, 719),
    "d2-bass": (716, 703, 759, 745),
    "d2-prev": (766, 751, 811, 785),
    "d2-next": (837, 751, 882, 785),
    "d2-listen": (718, 793, 757, 828),
    "d2-load": (644, 793, 689, 828),
    "d2-volume": (711, 850, 740, 1018),
    "d2-jog": (761, 814, 1004, 1057),
    "d2-cue": (875, 1062, 918, 1098),
    "d2-play": (970, 1062, 1013, 1098),
    "scratch": (590, 572, 634, 607),
    "automix": (650, 572, 694, 607),
    "browse-up": (590, 632, 634, 667),
    "folders": (542, 688, 586, 728),
    "files": (650, 688, 695, 728),
    "browse-down": (590, 751, 634, 785),
    "crossfader": (535, 1018, 721, 1070),
}

# Fresh second-pass boxes, sampled across both decks and the centre. They are independent
# measurements, not an offset copied from the first pass.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-master-tempo": (236, 573, 283, 608),
    "d1-jog": (225, 815, 468, 1058),
    "d1-pad-3": (345, 683, 389, 718),
    "d2-treble": (717, 571, 760, 613),
    "d2-pitch-bend-plus": (976, 699, 1024, 736),
    "d2-jog": (760, 813, 1003, 1056),
    "folders": (543, 689, 587, 729),
    "crossfader": (534, 1019, 720, 1071),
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
    return (
        (x0 + x1 + 1) / 2 * MM_PER_PX_X,
        (y0 + y1 + 1) / 2 * MM_PER_PX_Y,
    )


def repeat_spread_mm() -> float:
    worst = 0.0
    for control_id, repeat in _PX_REPEAT.items():
        ax, ay = _centre(_PX[control_id])
        bx, by = _centre(repeat)
        worst = max(worst, ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
    return round(worst, 1)


def _at(control_id: str) -> tuple[float, float, float, float]:
    return _mm_box(_PX[control_id])


def _wire(kind: str, number: int) -> Wire:
    return Wire(1, kind, number)


def _pad_layers(deck: int, pad: int) -> dict[str, dict[str, object]]:
    base = 1 if deck == 1 else 21
    effects = 5 if deck == 1 else 25
    loop = _wire("note", base + pad - 1)
    fx = _wire("note", effects + pad - 1)
    return {
        "loops": {
            "label": f"LOOP PAD {pad}",
            "does": f"Trigger the {4 * (2 ** (pad - 1))}-beat loop on deck {deck}",
            "midi": asdict(loop),
            "shift_midi": None,
        },
        "effects": {
            "label": f"FX PAD {pad}",
            "does": f"Inspect the effects pad wire on deck {deck}; no effect action is implemented",
            "midi": asdict(fx),
            "shift_midi": None,
        },
    }


def _deck(deck: int) -> list[Control]:
    note_base = 0 if deck == 1 else 20
    cc = (48, 50, 52, 53, 54, 55) if deck == 1 else (49, 51, 57, 58, 59, 60)
    rows = [
        (
            "master-tempo",
            "2",
            "button",
            "MASTER TEMPO",
            "Keep pitch changes from altering tone",
            "note",
            19 + note_base,
        ),
        ("pitch", "3", "knob", "PITCH", "Adjust deck tempo", "cc", cc[1]),
        ("loops-fx", "4", "button", "LOOPS/FX", "Toggle the documented loop/effects layer hint", "note", 9 + note_base),
        ("treble", "5", "knob", "TREBLE", "Adjust the high EQ band", "cc", cc[3]),
        ("pitch-bend-minus", "1-", "button", "PITCH BEND -", "Nudge the deck tempo down", "note", 10 + note_base),
        ("pitch-bend-plus", "1+", "button", "PITCH BEND +", "Nudge the deck tempo up", "note", 11 + note_base),
        ("sync", "13", "button", "SYNC", "Match the deck to the shared beat grid", "note", 18 + note_base),
        ("mid", "5", "knob", "MID", "Adjust the mid EQ band", "cc", cc[4]),
        ("bass", "5", "knob", "BASS", "Adjust the low EQ band", "cc", cc[5]),
        ("prev", "21", "button", "PREVIOUS", "Inspect the previous-track hint", "note", 12 + note_base),
        ("next", "12", "button", "NEXT", "Inspect the next-track hint", "note", 13 + note_base),
        ("listen", "20", "button", "LISTEN", "Cue this deck in headphones", "note", 16 + note_base),
        ("load", "18", "button", "LOAD", "Load the selected track to this deck", "note", 17 + note_base),
        ("volume", "17", "fader", "VOLUME", "Set the deck channel volume", "cc", cc[2]),
        ("jog", "16", "jog", "JOG", "Scratch or nudge the deck", "cc", cc[0]),
        ("cue", "15", "button", "CUE", "Set or return to the cue point", "note", 14 + note_base),
        ("play", "14", "button", "PLAY/PAUSE", "Start or pause the deck", "note", 15 + note_base),
    ]
    out: list[Control] = []
    for tail, fig, typ, label, does, kind, number in rows:
        control_id = f"d{deck}-{tail}"
        x, y, w, h = _at(control_id)
        out.append(
            Control(control_id, fig, typ, label, f"{does} (deck {deck})", x, y, w, h, "deck", _wire(kind, number))
        )
    for pad in range(1, 5):
        control_id = f"d{deck}-pad-{pad}"
        x, y, w, h = _at(control_id)
        base = 1 if deck == 1 else 21
        fx = 5 if deck == 1 else 25
        out.append(
            Control(
                control_id,
                "11",
                "pad",
                f"PAD {pad}",
                f"Trigger the selected loop or effects layer (deck {deck})",
                x,
                y,
                w,
                h,
                "performance",
                _wire("note", base + pad - 1),
                _wire("note", fx + pad - 1),
            )
        )
    return out


def _globals() -> list[Control]:
    rows = [
        ("scratch", "7", "button", "SCRATCH", "Inspect scratch mode", "note", 45),
        ("automix", "9", "button", "AUTOMIX", "Inspect automix mode", "note", 46),
        ("browse-up", "8", "button", "BROWSE UP", "Move the browser selection upward", "note", 41),
        ("folders", "6", "button", "FOLDERS", "Inspect the folder view hint", "note", 44),
        ("files", "10", "button", "FILES", "Inspect the file view hint", "note", 43),
        ("browse-down", "8", "button", "BROWSE DOWN", "Move the browser selection downward", "note", 42),
        ("crossfader", "19", "crossfader", "CROSSFADER", "Blend deck 1 and deck 2", "cc", 56),
    ]
    out: list[Control] = []
    for control_id, fig, typ, label, does, kind, number in rows:
        x, y, w, h = _at(control_id)
        out.append(
            Control(
                control_id,
                fig,
                typ,
                label,
                does,
                x,
                y,
                w,
                h,
                "mixer" if typ == "crossfader" else "browse",
                _wire(kind, number),
            )
        )
    return out


def _controls() -> list[Control]:
    controls = [*_deck(1), *_deck(2), *_globals()]
    if set(_PX) != {control.id for control in controls}:
        raise SystemExit("[ERROR] _PX does not match the 49 traced controls")
    return controls


def _aligned_groups(values: dict[str, float], tolerance: float = 1.0) -> dict[str, float]:
    result: dict[str, float] = {}
    group: list[str] = []
    for control_id in sorted(values, key=values.__getitem__):
        if group and values[control_id] - values[group[-1]] > tolerance:
            mean = sum(values[item] for item in group) / len(group)
            result.update({item: mean for item in group})
            group = []
        group.append(control_id)
    if group:
        mean = sum(values[item] for item in group) / len(group)
        result.update({item: mean for item in group})
    return result


def _normalise(controls: list[Control]) -> list[Control]:
    centres_x = _aligned_groups({c.id: c.x + c.w / 2 for c in controls})
    centres_y = _aligned_groups({c.id: c.y + c.h / 2 for c in controls})
    result: list[Control] = []
    for control in controls:
        w = float(max(1, round(control.w)))
        h = float(max(1, round(control.h)))
        x = round(round(centres_x[control.id] * 2) / 2 - w / 2, 1)
        y = round(round(centres_y[control.id] * 2) / 2 - h / 2, 1)
        result.append(replace(control, x=x, y=y, w=w, h=h))
    return result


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
            "source": "Hercules DJ Control MP3 e2 User Manual, section 4.1, page 10, top-face drawing",
            "source_url": SOURCE_URL,
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "provenance": "Local 200 dpi render of the published manual; no vendor artwork is committed",
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "calibration": (
                "Published 265 x 187 mm chassis over the inclusive plate bounds; "
                "anisotropic x/y calibration preserves the drawing's 1.45% aspect mismatch"
            ),
            "method": (
                "Button: visible body. Knob: cap. Pad: outer square. Jog: outside platter ring. "
                "Fader: travel slot and cap. Crossfader: slot and cap."
            ),
            "repeat_spread_mm": repeat_spread_mm(),
            "repeat_controls": sorted(_PX_REPEAT),
            "repeat_pass": {control_id: list(_PX_REPEAT[control_id]) for control_id in sorted(_PX_REPEAT)},
            "issue": TRACE_ISSUE,
            "date": TRACE_DATE,
        },
        "controls": [
            {
                "id": control.id,
                "px": list(_PX[control.id]),
                "x": _mm_box(_PX[control.id])[0],
                "y": _mm_box(_PX[control.id])[1],
                "w": _mm_box(_PX[control.id])[2],
                "h": _mm_box(_PX[control.id])[3],
            }
            for control in _controls()
        ],
    }


def build() -> dict[str, object]:
    controls = _normalise(_controls())
    if any(c.x < 0 or c.y < 0 or c.x + c.w > PANEL_W_MM or c.y + c.h > PANEL_D_MM for c in controls):
        raise SystemExit("[ERROR] traced control escapes the panel")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "display_name": "2-deck USB DJ controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": "DJResource Gearbase, Hercules DJ Control MP3 e2 specifications: 265 x 187 x 64 mm (W x D x H)",
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-control-mp3-e2.ts",
            "positions": "Measured trace of the official manual top-face drawing; reference: devices/hercules-dj-control-mp3-e2/panel.reference.json",
        },
        "out_of_scope": [
            "The two latch-state reports (ch 1 notes 20 and 40) are not physical targets",
            "FX pad wires are hints and remain inert until a matching action exists",
            "PITCH CC 50/51, master tempo, previous and next are hints documented by the app map",
            "Vendor logos, wordmarks, decorative text and rear-panel controls",
        ],
        "pad_layer_groups": {
            "d1": {
                "label": "Left pad layer",
                "default_mode": "loops",
                "modes": [{"id": "loops", "label": "Loops"}, {"id": "effects", "label": "Effects"}],
            },
            "d2": {
                "label": "Right pad layer",
                "default_mode": "loops",
                "modes": [{"id": "loops", "label": "Loops"}, {"id": "effects", "label": "Effects"}],
            },
        },
        "controls": [_control_document(control) for control in controls],
    }


def _write(path: Path, value: dict[str, object]) -> None:
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def write_pair(out_dir: Path = OUT_DIR) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    reference_out = out_dir / "panel.reference.json"
    panel_out = out_dir / "panel.json"
    _write(reference_out, build_reference())
    _write(panel_out, build())
    return reference_out, panel_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args(argv)
    reference_out, panel_out = write_pair(args.out_dir)
    print(
        f"[OK] wrote {reference_out} and {panel_out} "
        f"({len(build()['controls'])} controls, repeat spread {repeat_spread_mm()} mm)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
