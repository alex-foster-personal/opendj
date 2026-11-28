"""Build the ION Discover DJ practice-replica panel pair (ADR-0137, issue #10935).

Writes two files under tools/deck-diagrams/devices/ion-discover-dj/:
- panel.reference.json: the measurement of record. One pixel box per control, read off the
  top-panel drawing on page 3 ("TOP PANEL FEATURES") of the official DISCOVER DJ Quickstart Guide
  v1.0, rendered at 300 dpi (1650 x 2550 px), converted to millimetres with the calibration below.
- panel.json: the layout the practice route renders, derived FROM the reference (never the other
  way round): centres snapped to 0.5 mm, sizes to whole mm, row and column mates aligned.

Sources (all public and official unless stated; no PDF, page or rendering enters the repository):
- Figure: "DISCOVER DJ Quickstart Guide - v1.0.pdf" (ionaudio.com downloads, Wayback capture of
  Sun 15 May 2011), page 3. The drawing is vector (about 2590 paths, no raster image). Callout
  numbers 1 to 14 are kept as `fig`; names and functions follow the drawing and the guide's
  Spanish and French text on PDF pages 6 and 8 where the English text differs (see LEGEND_NOTE).
- Panel size: ION publishes no dimensions (neither the quickstart guide, the 2009 product overview
  sheet nor the archived product page lists any). Tier 3 fallback: the width is the largest
  dimension of the Amazon listing B002S53CN2 (Wayback capture of Tue 15 Jun 2010, "Product
  Dimensions: 7 x 4 x 12 inches"), 12 in = 304.8 mm. The depth is NOT the listing's 7 in: the
  drawing is isotropic (both jog rims are circles, 371.5 x 371.5 px), so the depth follows from the
  plate's aspect ratio at the width scale, 135.5 mm. The 7 in figure (177.8 mm) would need a 1.31
  vertical stretch of a drawing whose circles are round, so it is read as a packaging or
  front-to-back-with-cable figure and not used.
- Wire identities: NONE exist. ION never published a MIDI implementation chart for this unit
  (docs/controller/research/ION-DISCOVER-DJ-MIDI-sources.md, requirement MIDI-11953). Every
  control's `midi` and `shift_midi` is null (wire explicitly unavailable, no number is invented),
  so the replica renders every control unwired and inert.
- Positions: `_PX` below, the first trace, is each control's vector path bounding box on page 3
  (pymupdf `page.get_drawings()`), scaled from PDF points to the 300 dpi raster. A second
  independent read of ten controls on the raster itself (contour boxes, Hough circles, the
  spindle-dot centroid for each jog) gave `REPEAT_SPREAD_MM`.

Calibration: the plate (outer outline of the top view) spans raster columns 247..1402 (1156 px =
304.8 mm, 0.26367 mm/px) and rows 1381..1894 (514 px). y uses the x scale (isotropic drawing).

Run: uv run --locked python tools/deck-diagrams/scripts/build_ion_discover_dj_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

DEVICE = "ion-discover-dj"
DEVICE_MAP = "ION_DISCOVER_DJ_MAP"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_PDF_SHA256 = "7e43d472db273bac0ecc57770e589470ce28a2843957856037f29fc78f6b05dc"
SIZE_PAGE_SHA256 = "3618cc6f34428325d73ba0dc6ec07923fbf5b0d8bce995b484465f6e6cf2d8d3"
SOURCE_PAGE = 3
RENDER_DPI = 300
IMAGE_PX = (1650, 2550)
PLATE_PX = {"x0": 247, "x1": 1402, "y0": 1381, "y1": 1894}
PANEL_W_MM = 304.8
MM_PER_PX_X = round(PANEL_W_MM / (PLATE_PX["x1"] - PLATE_PX["x0"] + 1), 5)
MM_PER_PX_Y = MM_PER_PX_X
PANEL_D_MM = round((PLATE_PX["y1"] - PLATE_PX["y0"] + 1) * MM_PER_PX_Y, 1)
REPEAT_SPREAD_MM = 0.6
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10935"
LEGEND_NOTE = (
    "the English text names callouts 4 to 7 PLAY / STUTTER, PAUSE, CUE and SYNC, but the drawing and "
    "the Spanish and French text on PDF pages 6 and 8 identify PLAY/PAUSE, CUE, REV and SYNC; "
    "descriptions follow those sections: pausing sets the cue point, CUE returns to it, REV reverses playback"
)


@dataclass(frozen=True)
class Control:
    id: str
    fig: str
    type: str  # jog | knob | button | crossfader | encoder
    label: str
    does: str
    x: float
    y: float
    w: float
    h: float
    section: str
    midi: None = None
    shift_midi: None = None


# Traced pixel boxes [x0, y0, x1, y1] on the 300 dpi raster of page 3: the vector path bounding
# box of each control, x 300/72. Knob: the knob cap circle (under its callout bubble). Key: the
# rounded key outline. Jog: the ticked outer rim. Browse: the outer ring. CROSSFADER: travel slot
# width (cap at the left end to slot end) with cap height.
_PX: dict[str, tuple[int, int, int, int]] = {
    "l-jog": (313, 1456, 684, 1828),
    "l-pitch-minus": (688, 1433, 708, 1453),
    "l-pitch-plus": (688, 1466, 708, 1487),
    "l-sync": (683, 1726, 727, 1748),
    "l-rev": (683, 1760, 727, 1783),
    "l-cue": (683, 1795, 727, 1817),
    "l-play": (683, 1830, 727, 1852),
    "r-jog": (965, 1456, 1336, 1828),
    "r-pitch-minus": (941, 1433, 962, 1453),
    "r-pitch-plus": (941, 1466, 962, 1487),
    "r-sync": (923, 1726, 966, 1748),
    "r-rev": (923, 1760, 966, 1783),
    "r-cue": (923, 1795, 966, 1817),
    "r-play": (923, 1830, 966, 1852),
    "l-treble": (726, 1505, 760, 1539),
    "l-bass": (726, 1577, 760, 1611),
    "l-volume": (726, 1649, 760, 1683),
    "r-treble": (889, 1505, 923, 1539),
    "r-bass": (889, 1577, 923, 1611),
    "r-volume": (889, 1649, 923, 1683),
    "master-volume": (808, 1462, 841, 1496),
    "browse": (795, 1550, 854, 1609),
    "load-a": (790, 1622, 811, 1642),
    "load-b": (838, 1622, 859, 1642),
    "scratch": (814, 1660, 835, 1681),
    "crossfader": (762, 1792, 890, 1844),
}

# Second independent read on the raster, used only for REPEAT_SPREAD_MM: contour boxes for the
# browse ring and the four keys whose outline no callout bubble covers, Hough circles for LOAD A,
# LOAD B and SCRATCH, the spindle-dot centroid for each jog (the rim box keeps the rim radius).
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "l-jog": (313, 1456, 683, 1826),
    "r-jog": (965, 1456, 1335, 1826),
    "browse": (795, 1550, 853, 1608),
    "l-sync": (685, 1725, 726, 1747),
    "l-play": (684, 1829, 726, 1851),
    "r-sync": (922, 1725, 963, 1747),
    "r-play": (922, 1829, 964, 1851),
    "load-a": (789, 1620, 811, 1642),
    "load-b": (836, 1620, 858, 1642),
    "scratch": (813, 1659, 835, 1681),
}

# ----------------------------------------------------------------- helpers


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
    """Largest centre distance between the two reads, in mm."""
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


# ----------------------------------------------------------------- inventory

# fig, id tail, type, section, label, does
Row = tuple[str, str, str, str, str, str]

_DECK_ROWS: list[Row] = [
    (
        "2",
        "jog",
        "jog",
        "deck",
        "JOG WHEEL",
        "Scratch in scratch mode; search, or bend pitch while playing, in search mode",
    ),
    ("9", "pitch-minus", "button", "deck", "PITCH -", "Bend the pitch down while held; it returns when released"),
    ("9", "pitch-plus", "button", "deck", "PITCH +", "Bend the pitch up while held; it returns when released"),
    ("7", "sync", "button", "deck", "SYNC", "Match tempo and beats to the other deck"),
    ("6", "rev", "button", "deck", "REV", "Reverse the direction of playback"),
    (
        "5",
        "cue",
        "button",
        "deck",
        "CUE",
        "Return to the cue point and pause; hold to play, release to return and pause",
    ),
    ("4", "play", "button", "deck", "PLAY/PAUSE", "Start or pause playback; pausing sets the cue point"),
]

_MIXER_ROWS: list[Row] = [
    ("10", "treble", "knob", "mixer", "TREBLE", "High frequencies"),
    ("11", "bass", "knob", "mixer", "BASS", "Low frequencies"),
    ("12", "volume", "knob", "mixer", "VOLUME", "Deck level in the mix"),
]


def _side(side: str) -> list[Control]:
    deck = "left" if side == "l" else "right"
    out: list[Control] = []
    for fig, tail, typ, section, label, does in (*_DECK_ROWS, *_MIXER_ROWS):
        cid = f"{side}-{tail}"
        x, y, w, h = _at(cid)
        out.append(Control(cid, fig, typ, label, f"{does} ({deck} deck)", x, y, w, h, section))
    return out


def _centre_strip() -> list[Control]:
    rows: list[Row] = [
        ("13", "master-volume", "knob", "mixer", "MASTER VOLUME", "Level of the whole mix"),
        ("1", "browse", "encoder", "browse", "BROWSE", "Scroll the track list; press to enter or leave a folder"),
        ("8", "load-a", "button", "browse", "LOAD A", "Load the selected track to the left deck"),
        ("8", "load-b", "button", "browse", "LOAD B", "Load the selected track to the right deck"),
        (
            "3",
            "scratch",
            "button",
            "deck",
            "SCRATCH / SEARCH",
            "Toggle both jog wheels between scratch and search mode",
        ),
        ("14", "crossfader", "crossfader", "mixer", "CROSSFADER", "Blend between the left and right decks"),
    ]
    out: list[Control] = []
    for fig, cid, typ, section, label, does in rows:
        x, y, w, h = _at(cid)
        out.append(Control(cid, fig, typ, label, does, x, y, w, h, section))
    return out


# ----------------------------------------------------------------- normalisation for the renderer


def _snap_half(v: float) -> float:
    return round(v * 2) / 2


def _aligned_groups(values: dict[str, float], tol_mm: float = 1.5) -> dict[str, float]:
    """Single-linkage clusters of centres within tol_mm; each member takes the cluster mean."""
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


# ----------------------------------------------------------------- documents


def _controls() -> list[Control]:
    controls = [*_side("l"), *_side("r"), *_centre_strip()]
    known = {c.id for c in controls}
    missing_pos = sorted(known - set(_PX))
    extra_pos = sorted(set(_PX) - known)
    if missing_pos or extra_pos:
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing_pos} extra={extra_pos}")
    ids = [c.id for c in controls]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise SystemExit(f"[ERROR] duplicate control ids: {dupes}")
    unknown_repeat = sorted(set(_PX_REPEAT) - known)
    if unknown_repeat:
        raise SystemExit(f"[ERROR] repeat trace names unknown controls: {unknown_repeat}")
    return controls


def build_reference() -> dict[str, object]:
    spread = repeat_spread_mm()
    if spread != REPEAT_SPREAD_MM:
        raise SystemExit(f"[ERROR] REPEAT_SPREAD_MM {REPEAT_SPREAD_MM} but the two reads give {spread}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": (
                "DISCOVER DJ Quickstart Guide v1.0 (ION Audio), page 3 TOP PANEL FEATURES, vector top-panel "
                f"drawing rendered at {RENDER_DPI} dpi ({IMAGE_PX[0]} x {IMAGE_PX[1]} px)"
            ),
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_page": SOURCE_PAGE,
            "render_dpi": RENDER_DPI,
            "panel_size_page_sha256": SIZE_PAGE_SHA256,
            "provenance": "docs/controller/research/ION-DISCOVER-DJ-MIDI-sources.md",
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "calibration": (
                "x from the plate width (304.8 mm over 1156 px; ION publishes no size, the width is the 12 in "
                "largest dimension of the archived Amazon B002S53CN2 listing). y set equal to x because the "
                "drawing is isotropic (jog rims 371.5 x 371.5 px, knob caps 34 x 34 px); the depth follows "
                "from the plate's 514 rows."
            ),
            "method": (
                "First read: vector path bounding boxes from the PDF page (pymupdf get_drawings), scaled to the "
                "raster. Knob: cap circle. Key: rounded outline. Jog: ticked outer rim. Browse: outer ring. "
                "CROSSFADER: slot width with cap height. Second read: raster contour boxes for the browse ring "
                "and the four unoccluded deck keys, Hough circles for LOAD A, LOAD B and SCRATCH, spindle-dot "
                "centroid for the jogs."
            ),
            "legend_note": LEGEND_NOTE,
            "repeat_spread_mm": spread,
            "repeat_controls": sorted(_PX_REPEAT),
            "issue": TRACE_ISSUE,
            "date": TRACE_DATE,
        },
        "controls": [{"id": c.id, "px": list(_PX[c.id]), "x": c.x, "y": c.y, "w": c.w, "h": c.h} for c in _controls()],
    }


def build() -> dict[str, object]:
    controls = normalise(_controls())
    for c in controls:
        if c.x < 0 or c.y < 0 or c.x + c.w > PANEL_W_MM or c.y + c.h > PANEL_D_MM:
            raise SystemExit(f"[ERROR] {c.id} lies outside the panel: {(c.x, c.y, c.w, c.h)}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "display_name": "2-channel beginner USB controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": DEVICE_MAP,
        "sources": {
            "panel_size": (
                "ION publishes no dimensions; width 304.8 mm is the 12 in largest dimension of the archived "
                "Amazon B002S53CN2 listing (Tue 15 Jun 2010, '7 x 4 x 12 inches'), depth 135.5 mm from the "
                "quickstart drawing's aspect ratio at that scale"
            ),
            "wire": (
                "none published: ION never released a MIDI chart for this unit (MIDI-11953); every control's "
                "midi is null (wire unavailable), nothing is invented"
            ),
            "positions": (
                "measured trace of the DISCOVER DJ Quickstart Guide v1.0 page 3 drawing, normalised for the "
                "renderer; reference: devices/ion-discover-dj/panel.reference.json (ADR-0137)"
            ),
        },
        "out_of_scope": [
            "every control is unwired (midi null) and inert: no MIDI chart exists, so nothing is bound and nothing lights",
            "shift_midi: the unit has no SHIFT key, so every shifted row is null",
            LEGEND_NOTE,
            "the jog rim and platter are one control: the renderer has no ring type yet",
            "the SCRATCH LED, the USB cable and the rear and front faces are not controls",
        ],
        "controls": [asdict(c) for c in controls],
    }


if __name__ == "__main__":
    reference = build_reference()
    REFERENCE_OUT.parent.mkdir(parents=True, exist_ok=True)
    REFERENCE_OUT.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8", newline="\n")
    doc = build()
    PANEL_OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")
    n = len(doc["controls"])  # type: ignore[arg-type]
    print(f"[OK] wrote {REFERENCE_OUT} and {PANEL_OUT} ({n} controls, repeat spread {REPEAT_SPREAD_MM} mm)")
