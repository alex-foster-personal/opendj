"""Build the DJ-Tech DJM-101 practice-replica panel pair (ADR-0137, issue #10902).

Writes tools/deck-diagrams/devices/dj-tech-djm-101/panel.reference.json and panel.json.

Sources:
- Panel size 140 x 210 mm (W x D): DJM-101 multilingual user manual (adorama.com
  col/productManuals/DJDJM101.pdf, the ManualsLib 1060047 manual), SPECIFICATIONS on PDF page 23:
  "DIMENSION: 210 x 140 x 73.5mm". The mixer stands portrait: the FUNCTIONS drawing puts the short
  side across the front, and the traced plate aspect (474 / 709 = 0.669) matches 140 / 210 (0.667).
- Positions: the English FUNCTIONS top-panel line drawing on PDF page 5, plate clipped at PDF
  points (154.98, 273.17)-(268.36, 443.26) (the drawn case outline) and rendered at 300 dpi
  (474 x 709 px, not committed). The drawing is vector art, so each box is the bounding box of the
  control's drawn outline.
- Wire identities: apps/webui/frontend/src/lib/rb/midi/maps/dj-tech-djm-101.ts (manual MIDI chart,
  PDF pages 24-28). Mixxx-derived midi.json and layout.json in the device dir are not used.

Physical controls: 6 per channel strip (GAIN, HI, MID, LOW, PFL, channel fader) plus crossfader,
MASTER LEVEL, MONITOR SOURCE, MONITOR LEVEL and the Master / PFL meter-select switch = 17. The
drawing has CH1 on the left (fader A) and CH2 on the right (fader B). The meter-select switch is
one control wired to its Master note (0x24); its PFL note (0x23) goes in `does`; both are hints.
The 2 x 10 LED meter column is an indicator with no schema control type, so it stays out; its four
MIDI-OUT CCs are hints in the map. The crossfader curve switch and the MIDIOUT channel knob sit on
the rear panel and send no MIDI, so they stay out too. The mixer has no SHIFT layer, so every
`shift_midi` is null.

Run: uv run python tools/deck-diagrams/scripts/build_dj_tech_djm_101_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 140.0
PANEL_D_MM = 210.0
DEVICE = "dj-tech-djm-101"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "5c3159ccccd5fb41a2c9f7ee6f5c3f936d1b339646ed7ac959e089f055c09485"
SOURCE_IMAGE_SHA256 = "d15af0265a4225542d8f38a065ad37f54a52c74909cf7e6ae013f49f7a5da3f8"
IMAGE_PX = (474, 709)
PLATE_PX = {"x0": 0, "x1": 473, "y0": 0, "y1": 708}
MM_PER_PX_X = round(PANEL_W_MM / (PLATE_PX["x1"] - PLATE_PX["x0"] + 1), 5)
MM_PER_PX_Y = round(PANEL_D_MM / (PLATE_PX["y1"] - PLATE_PX["y0"] + 1), 5)
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10902"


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
    "ch1-eq-high": (37, 37, 98, 98),
    "ch1-trim": (150, 37, 210, 98),
    "ch2-trim": (262, 37, 323, 98),
    "ch2-eq-high": (375, 37, 435, 98),
    "ch1-eq-mid": (37, 138, 98, 199),
    "ch2-eq-mid": (375, 138, 435, 199),
    "ch1-eq-low": (37, 240, 98, 300),
    "ch2-eq-low": (375, 240, 435, 300),
    "master": (144, 154, 172, 183),
    "phones-mix": (222, 154, 251, 183),
    "phones-level": (300, 154, 329, 183),
    "ch1-ch-cue": (160, 248, 211, 292),
    "ch2-ch-cue": (261, 248, 313, 292),
    "meter-select": (213, 313, 259, 342),
    "ch1-fader": (27, 375, 108, 570),
    "ch2-fader": (364, 375, 446, 570),
    "crossfader": (138, 607, 334, 675),
}

# Second, independent trace: dark-pixel bounding boxes on the 300 dpi raster render.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "ch1-trim": (150, 37, 211, 99),
    "ch2-eq-high": (375, 37, 435, 99),
    "ch1-eq-mid": (37, 138, 98, 200),
    "ch2-eq-low": (375, 239, 435, 301),
    "master": (148, 159, 168, 178),
    "phones-level": (305, 159, 324, 178),
    "ch1-ch-cue": (160, 247, 211, 292),
    "ch2-ch-cue": (262, 247, 313, 292),
    "meter-select": (214, 313, 252, 341),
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


# Per-channel wire ids from the map (chart pages 24-28): CH1 then CH2. Not monotonic; never derive.
CHANNEL_WIRES: dict[int, dict[str, int]] = {
    1: {"trim": 0x48, "high": 0x4A, "mid": 0x4E, "low": 0x4C, "fader": 0x41, "pfl": 0x21},
    2: {"trim": 0x4F, "high": 0x4D, "mid": 0x4B, "low": 0x49, "fader": 0x42, "pfl": 0x22},
}


def _channel(n: int) -> list[Control]:
    w = CHANNEL_WIRES[n]
    ch = f"ch{n}"
    rows: list[tuple[str, str, str, str, str, Wire]] = [
        (f"{ch}-trim", "1", "knob", "GAIN", "Input gain", _cc(w["trim"])),
        (f"{ch}-eq-high", "2", "knob", "HI", "High EQ", _cc(w["high"])),
        (f"{ch}-eq-mid", "2", "knob", "MID", "Mid EQ", _cc(w["mid"])),
        (f"{ch}-eq-low", "2", "knob", "LOW", "Low EQ", _cc(w["low"])),
        (f"{ch}-ch-cue", "6", "button", "PFL", "Headphone pre-listen (lit when on)", _note(w["pfl"])),
        (f"{ch}-fader", "8", "fader", "AB"[n - 1], "Channel volume", _cc(w["fader"])),
    ]
    out: list[Control] = []
    for cid, fig, typ, label, does, midi in rows:
        x, y, ww, h = _at(cid)
        out.append(Control(cid, fig, typ, label, f"{does} (channel {n})", x, y, ww, h, "mixer", midi))
    return out


def _centre_strip() -> list[Control]:
    rows: list[tuple[str, str, str, str, str, Wire]] = [
        ("crossfader", "9", "crossfader", "CROSSFADER", "Blend channels A and B", _cc(0x40)),
        ("master", "3", "knob", "MASTER LEVEL", "Master volume", _cc(0x43)),
        ("phones-mix", "4", "knob", "MONITOR SOURCE", "Headphone blend of PFL and master", _cc(0x44)),
        ("phones-level", "5", "knob", "MONITOR LEVEL", "Headphone volume", _cc(0x45)),
        (
            "meter-select",
            "7",
            "button",
            "MASTER / PFL",
            "LED meter source switch; Master position sends note 0x24, PFL position sends note 0x23",
            _note(0x24),
        ),
    ]
    out: list[Control] = []
    for cid, fig, typ, label, does, midi in rows:
        x, y, w, h = _at(cid)
        out.append(Control(cid, fig, typ, label, does, x, y, w, h, "mixer", midi))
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
    controls = [*_channel(1), *_channel(2), *_centre_strip()]
    known = {c.id for c in controls}
    if set(_PX) != known:
        missing = sorted(known - set(_PX))
        extra = sorted(set(_PX) - known)
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing} extra={extra}")
    return controls


def build_reference() -> dict[str, object]:
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": (
                "DJM-101 multilingual user manual DJDJM101.pdf page 5 English FUNCTIONS top-panel line drawing "
                "(plate clip rendered at 300 dpi, 474 x 709 px)"
            ),
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Vector bounding boxes. Knob: outer ring circle. PFL button: cap outline. Meter switch: housing. "
                "Channel fader: tick-scale width by slot length. Crossfader: slot length by cap height."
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
        "display_name": "2-channel USB MIDI DJ mixer",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": "DJM_101_MAP",
        "sources": {
            "panel_size": (
                "DJM-101 user manual (multilingual), SPECIFICATIONS, PDF page 23: DIMENSION 210 x 140 x 73.5mm; "
                "the portrait FUNCTIONS drawing (PDF page 5) puts 140 mm across the front and 210 mm front to back"
            ),
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/dj-tech-djm-101.ts",
            "positions": (
                "measured trace of the user manual FUNCTIONS top-panel drawing, normalised for the renderer; "
                "reference: devices/dj-tech-djm-101/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "the 2 x 10 LED meter column is an indicator only; its MIDI-OUT CCs 0x50-0x53 are map hints",
            "the meter-select PFL position (note 0x23) folds into the meter-select control",
            "crossfader curve switch and MIDIOUT channel knob are on the rear panel and send no MIDI",
            "no SHIFT layer: the MIDI chart publishes none",
        ],
        "controls": [asdict(c) for c in controls],
    }


if __name__ == "__main__":
    reference = build_reference()
    REFERENCE_OUT.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")
    panel = build()
    PANEL_OUT.write_text(json.dumps(panel, indent=1) + "\n", encoding="utf-8")
    n = len(panel["controls"])
    spread = reference["trace"]["repeat_spread_mm"]
    print(f"[OK] wrote {REFERENCE_OUT.name} and {PANEL_OUT.name} ({n} controls, repeat spread {spread} mm)")
