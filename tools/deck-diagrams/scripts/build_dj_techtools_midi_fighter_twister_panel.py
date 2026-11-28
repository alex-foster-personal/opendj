"""Build the DJ TechTools MIDI Fighter Twister practice-replica panel pair (ADR-0137, issue #10900).

Writes tools/deck-diagrams/devices/dj-techtools-midi-fighter-twister/panel.reference.json and panel.json.

Sources:
- Panel size 154 x 154 mm (W x D): Thomann UK and Woodbrass retailer listings (154 x 154 x 57 mm).
  The vendor guide gives no size; the traced Fig 1 plate is square (982 x 982 px), which agrees.
- Positions: DJ TechTools "Midi Fighter Twister User Guide" Ver 2026.11.20, page 5, "Fig 1 Hardware
  Naming Convention", the embedded line drawing (image xref 99, 1501 x 1163 px). The guide is
  downloaded from https://drive.google.com/uc?export=download&id=0B-QvIds_FsH3Z0ZLT041VnZfOTA and
  neither the PDF nor the image is committed. Each box is the bounding box of the drawn outline.
- Wire identities: apps/webui/frontend/src/lib/rb/midi/maps/dj-techtools-midi-fighter-twister.ts
  (guide Appendix 1, Bank 1). Mixxx-derived midi.json and layout.json in the device dir are not used.

Physical controls: 16 endless encoders, each with a push switch, = 32 hit targets. The numbered
cap carries the encoder wire (ch 1 CC n-1); the RGB pill at 6 o'clock under it carries the push
switch (ch 2 CC n-1). Encoders the map binds as relative (browse, both jogs) are `encoder`; the
rest send absolute CC and are `knob`. The six side switches sit on the side faces, not the top
plate, and stay out. The Twister has no SHIFT layer in Bank 1, so every `shift_midi` is null.

Run: uv run python tools/deck-diagrams/scripts/build_dj_techtools_midi_fighter_twister_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 154.0
PANEL_D_MM = 154.0
DEVICE = "dj-techtools-midi-fighter-twister"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "460fb196d581ba66f70def8c9853234cdf976ae63ae9bb6336025ec24cd59356"
SOURCE_IMAGE_SHA256 = "e990ea5518c8384475cfea55918e1a340e0f68a311956f12be79384d9fe4ab97"
IMAGE_PX = (1501, 1163)
PLATE_PX = {"x0": 250, "x1": 1231, "y0": 64, "y1": 1045}
MM_PER_PX_X = round(PANEL_W_MM / (PLATE_PX["x1"] - PLATE_PX["x0"] + 1), 5)
MM_PER_PX_Y = round(PANEL_D_MM / (PLATE_PX["y1"] - PLATE_PX["y0"] + 1), 5)
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10900"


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


# Outer edge of each drawn outline: dark-stroke connected components on the raster.
_PX: dict[str, tuple[int, int, int, int]] = {
    "enc-1": (378, 193, 464, 279),
    "enc-2": (592, 193, 678, 279),
    "enc-3": (806, 193, 892, 279),
    "enc-4": (1020, 193, 1106, 279),
    "enc-5": (378, 407, 464, 493),
    "enc-6": (592, 407, 678, 493),
    "enc-7": (806, 407, 892, 493),
    "enc-8": (1020, 407, 1106, 493),
    "enc-9": (378, 621, 464, 706),
    "enc-10": (592, 621, 678, 706),
    "enc-11": (806, 621, 892, 706),
    "enc-12": (1020, 621, 1106, 706),
    "enc-13": (378, 834, 464, 920),
    "enc-14": (592, 834, 678, 920),
    "enc-15": (806, 834, 892, 920),
    "enc-16": (1020, 834, 1106, 920),
    "enc-1-push": (377, 294, 466, 325),
    "enc-2-push": (590, 295, 680, 325),
    "enc-3-push": (804, 295, 894, 325),
    "enc-4-push": (1018, 295, 1107, 325),
    "enc-5-push": (377, 509, 466, 539),
    "enc-6-push": (590, 509, 680, 539),
    "enc-7-push": (804, 509, 894, 539),
    "enc-8-push": (1018, 509, 1107, 539),
    "enc-9-push": (377, 722, 466, 753),
    "enc-10-push": (590, 722, 680, 753),
    "enc-11-push": (804, 722, 894, 753),
    "enc-12-push": (1018, 722, 1107, 753),
    "enc-13-push": (377, 936, 466, 967),
    "enc-14-push": (590, 936, 680, 967),
    "enc-15-push": (804, 936, 894, 967),
    "enc-16-push": (1018, 936, 1107, 967),
}

# Second, independent trace: white interior components enclosed by each outline.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "enc-1": (381, 196, 461, 276),
    "enc-6": (595, 410, 675, 490),
    "enc-11": (809, 624, 889, 703),
    "enc-16": (1023, 837, 1103, 917),
    "enc-4-push": (1021, 298, 1105, 322),
    "enc-8-push": (1021, 511, 1104, 536),
    "enc-13-push": (379, 939, 463, 964),
    "enc-14-push": (593, 939, 677, 964),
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


# Bank 1 per encoder n (guide p.5 numbering, row-major): turn (type, label, does, section),
# then push (label, does, section). The map binds or hints every row.
ENCODERS: dict[int, tuple[tuple[str, str, str, str], tuple[str, str, str]]] = {
    1: (("knob", "D1 HIGH", "High EQ (deck 1)", "mixer"), ("SW 1", "Encoder 1 switch (unbound)", "performance")),
    2: (("knob", "D1 TRIM", "Gain trim (deck 1)", "mixer"), ("D1 SYNC", "Beat sync (deck 1)", "deck")),
    3: (("knob", "D2 TRIM", "Gain trim (deck 2)", "mixer"), ("D2 SYNC", "Beat sync (deck 2)", "deck")),
    4: (("knob", "D2 HIGH", "High EQ (deck 2)", "mixer"), ("SW 4", "Encoder 4 switch (unbound)", "performance")),
    5: (("knob", "D1 MID", "Mid EQ (deck 1)", "mixer"), ("SW 5", "Encoder 5 switch (unbound)", "performance")),
    6: (("knob", "D1 FILTER", "Colour filter (deck 1)", "mixer"), ("D1 CUE", "Cue point (deck 1)", "deck")),
    7: (("knob", "D2 FILTER", "Colour filter (deck 2)", "mixer"), ("D2 CUE", "Cue point (deck 2)", "deck")),
    8: (("knob", "D2 MID", "Mid EQ (deck 2)", "mixer"), ("SW 8", "Encoder 8 switch (unbound)", "performance")),
    9: (("knob", "D1 LOW", "Low EQ (deck 1)", "mixer"), ("SW 9", "Encoder 9 switch (unbound)", "performance")),
    10: (("knob", "XFADER", "Crossfader", "mixer"), ("LOAD 1", "Load the browsed track (deck 1)", "browse")),
    11: (
        ("encoder", "BROWSE", "Scroll the browser (relative encoder)", "browse"),
        ("LOAD 2", "Load the browsed track (deck 2)", "browse"),
    ),
    12: (("knob", "D2 LOW", "Low EQ (deck 2)", "mixer"), ("SW 12", "Encoder 12 switch (unbound)", "performance")),
    13: (("knob", "D1 VOL", "Channel volume (deck 1)", "mixer"), ("D1 PFL", "Headphone pre-listen (deck 1)", "mixer")),
    14: (
        ("encoder", "D1 JOG", "Nudge or scratch deck 1 (relative encoder)", "deck"),
        ("D1 PLAY", "Start or pause (deck 1)", "deck"),
    ),
    15: (
        ("encoder", "D2 JOG", "Nudge or scratch deck 2 (relative encoder)", "deck"),
        ("D2 PLAY", "Start or pause (deck 2)", "deck"),
    ),
    16: (("knob", "D2 VOL", "Channel volume (deck 2)", "mixer"), ("D2 PFL", "Headphone pre-listen (deck 2)", "mixer")),
}


def _control(cid: str, typ: str, label: str, does: str, section: str, midi: Wire) -> Control:
    x, y, w, h = _mm_box(_PX[cid])
    return Control(cid, "1", typ, label, does, x, y, w, h, section, midi)


def _controls() -> list[Control]:
    controls: list[Control] = []
    for n, ((typ, label, does, section), (push_label, push_does, push_section)) in ENCODERS.items():
        controls.append(_control(f"enc-{n}", typ, label, does, section, Wire(1, "cc", n - 1)))
        controls.append(_control(f"enc-{n}-push", "button", push_label, push_does, push_section, Wire(2, "cc", n - 1)))
    known = {c.id for c in controls}
    if set(_PX) != known:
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


def build_reference() -> dict[str, object]:
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": (
                "DJ TechTools Midi Fighter Twister User Guide Ver 2026.11.20, page 5 Fig 1 Hardware Naming "
                "Convention (embedded line drawing, 1501 x 1163 px)"
            ),
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "provenance": (
                "https://drive.google.com/uc?export=download&id=0B-QvIds_FsH3Z0ZLT041VnZfOTA (PDF not committed); "
                "image sha256 is over the decoded RGB samples of image xref 99"
            ),
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Raster connected components at luminance < 128. Plate: largest dark component (outer rounded "
                "rectangle). Encoder: outer edge of the numbered cap circle. Push switch: outer edge of the "
                "RGB pill at 6 o'clock. Repeat pass: bounding box of the white interior inside each outline."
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
        "display_name": "16-encoder MIDI controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": "MIDI_FIGHTER_TWISTER_MAP",
        "sources": {
            "panel_size": (
                "Thomann UK and Woodbrass retailer listings, Midi Fighter Twister: 154 x 154 x 57 mm (W x D x H); "
                "the vendor guide gives no size; the Fig 1 plate aspect 1.0 agrees"
            ),
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/dj-techtools-midi-fighter-twister.ts",
            "positions": (
                "measured trace of the user guide Fig 1 drawing, normalised for the renderer; "
                "reference: devices/dj-techtools-midi-fighter-twister/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "side_switches_on_side_faces: the six side switches (ch 4 CC 8-13, hint-only) sit on the side faces",
            "banks 2-8, shift encoders, Shift Pages and bank select: the map leaves them unbound",
            "encoder LED rings and RGB segments are indicators only; the push switch hit target is the RGB pill",
            "no SHIFT layer in Bank 1: every shift_midi is null",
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
