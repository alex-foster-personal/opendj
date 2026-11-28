"""Build the Denon DJ PRIME 4+ practice-replica layout pair (ADR-0137, epic #9366).

Writes tools/deck-diagrams/devices/denon-prime4-plus/panel.reference.json (the measurement of
record) and panel.json (the same trace normalised for the renderer). The pixel table `_PX`
below is the single source of position truth.

Sources (public, official, cited in docs/controller/research/DENON-PRIME-4-PLUS-sources.md):
- Panel size 728.47 x 496.82 mm (W x D; H 103.63 mm not modelled): "User Guide - PRIME 4,
  PRIME 4+, PRIME 2, PRIME GO, PRIME GO+, SC LIVE 4, SC LIVE 2" v5.3.0, Technical
  Specifications, PRIME 4 / PRIME 4+, Dimensions (page 101). The same guide states that every
  PRIME 4 feature applies to PRIME 4+ unless noted (page 6).
- Positions: the "Top Panel" figure of that guide (page 6, a vector drawing). The page was
  rendered once with pdftoppm 26.08.0 at 400 dpi (3307 x 4678 px, sha256 in TRACE) and the
  figure's drawing paths were read in that pixel frame with PyMuPDF, so each `_PX` row is a
  path rectangle of the figure, not an eyeballed box. Neither the PDF nor the render enters
  the repo. The 143 numbered callout discs that the guide overlays on the figure were excluded
  by their fill and 77 px size before reading.
- Control names and numbers (`fig`) are the figure's callout numbers (pages 6 to 10).
- Wire identities: Denon DJ publishes NO MIDI message list for the PRIME 4+ (checked at
  denondj.com/downloads, Sun 8 Nov 2026; the LC6000, MCX8000 and legacy lists are other
  products). Every control therefore carries a PLACEHOLDER wire on channel 16 that exists only
  so the layout joins to the hint table of DENON_PRIME4_PLUS_MAP; nothing is transcribed from
  the hardware, no binding exists, and the map is not registered for hardware.

Calibration is ISOTROPIC: one scale from the published 728.47 mm width over the plate outline's
2584 px (x 360..2943); every round control is round in the figure (knob rings 53.0 x 52.3 px,
pads 77.8 x 76.8, jog bezel 569.2 x 561.6, all within 1.5 percent), so no separate y scale is
fitted. The plate outline spans 1504 px = 424.0 mm of the published 496.82 mm depth. The
remaining 72.8 mm is the sloped front face (the figure draws its headphone jack and knob below
the plate line) and the rear connector edge, neither of which carries a top-panel control; the
trace puts y 0 at the plate's rear edge, so if part of that remainder lies behind the plate,
every control shifts equally in y, which control_position_error cannot see.

Rectangle rule (TRACE["method"]): button = its filled body path (CUE and PLAY, which are
outlined, from their four corner arcs); pad = the filled pad face; knob and encoder = the knob
drawing's outermost ring (the scale ring, 53.0 px for the 13 mm class, 63.6 px for SWEEP FX
and MASTER, 70.5 px for BROWSE); jog = the outermost bezel ring; vertical fader = the slot
rails' travel with the cap's width; crossfader = the slot rails' length with the cap's height;
crossfader assign = the slide switch surround. Deck 2 is deck 1 translated by +1730.2 px: for
35 of 38 deck controls an identical path exists at that offset (spread 0.6 px); the three
composite boxes (PITCH, CUE, PLAY) were checked by their corner arcs.

Normalisation (panel.json only): centres snapped to 0.5 mm, sizes to whole mm, and row or
column mates (same control type, centres within 1.5 mm) placed on one line.

Run: uv run --locked python tools/deck-diagrams/scripts/build_denon_prime4_plus_panel.py
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import asdict, replace
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from build_denon_prime4_plus_panel_controls import _controls  # noqa: E402
from build_denon_prime4_plus_panel_trace import (  # noqa: E402, F401
    ALIGN_TOL_MM,
    Control,
    DECK_SHIFT_PX,
    DEVICE,
    DEVICE_DIR,
    DEVICE_MAP,
    IMAGE_PX,
    MM_PER_PX,
    PANEL_D_MM,
    PANEL_OUT,
    PANEL_PX,
    PANEL_W_MM,
    PLACEHOLDER_CH,
    REFERENCE_OUT,
    SOURCE_IMAGE_SHA256,
    SOURCE_PDF_SHA256,
    TRACE,
    Wire,
    _PX,
    _PX_DECK_1,
    _PX_DECK_2,
    _PX_GLOBAL,
    _PX_MIXER,
    _PX_REPEAT,
    _mm_box,
)

# Re-export control builders for callers that imported them from the entry module.
from build_denon_prime4_plus_panel_controls import (  # noqa: E402, F401
    _DECK_ROWS,
    _NO_WIRE,
    _assign_placeholder_wires,
    _channel,
    _deck,
    _globals,
)

# ----------------------------------------------------------------- geometry


def _reference_rows(order: list[str]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for cid in order:
        x, y, w, h = _mm_box(_PX[cid])
        rows.append({"id": cid, "px": list(_PX[cid]), "x": x, "y": y, "w": w, "h": h})
    return rows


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
    mean = math.fsum(centres[c.id] for c in group) / len(group)  # fsum: identical on every Python version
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
        x = round(cx[c.id] - w / 2, 1)
        y = round(cy[c.id] - h / 2, 1)
        out.append(replace(c, x=x, y=y, w=w, h=h))
    return out


# ----------------------------------------------------------------- build


def build_reference() -> dict[str, object]:
    controls = _controls()
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": TRACE,
        "controls": _reference_rows([c.id for c in controls]),
    }


def build() -> dict[str, object]:
    controls = _normalised(_controls())
    for c in controls:
        if c.x < 0 or c.y < 0 or c.x + c.w > PANEL_W_MM or c.y + c.h > PANEL_D_MM:
            raise SystemExit(f"[ERROR] {c.id} lies outside the panel: {c.x},{c.y},{c.w},{c.h}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "display_name": "4-deck standalone DJ system",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": DEVICE_MAP,
        "sources": {
            "panel_size": (
                "User Guide - PRIME 4, PRIME 4+, PRIME 2, PRIME GO, PRIME GO+, SC LIVE 4, SC LIVE 2 v5.3.0, "
                "Technical Specifications, PRIME 4 / PRIME 4+, Dimensions (728.47 x 496.82 x 103.63 mm)"
            ),
            "wire": (
                "PLACEHOLDER wires on channel 16 (apps/webui/frontend/src/lib/rb/midi/maps/denon-prime4-plus.ts hints): "
                "Denon DJ publishes no MIDI message list for the PRIME 4+"
            ),
            "positions": (
                "measured trace of the official top-panel figure (vector paths of the user guide, page 6), "
                f"normalised for the renderer; reference: devices/{DEVICE}/panel.reference.json (ADR-0137)"
            ),
        },
        "out_of_scope": [
            "every wire identity: no published MIDI list, so every control is a map hint (inert) until one exists",
            "touchscreen, platter displays, FX OLED displays, channel and master level meters: displays, not controls",
            "SD card slot and USB 1/2 ports: media slots on the top panel, not controls",
            "front-panel and rear-panel controls (mic inputs, headphone jacks, zone and booth outputs)",
            "pad modes other than the mode button pressed: pads carry one placeholder wire each",
        ],
        "controls": [asdict(c) for c in controls],
    }


if __name__ == "__main__":
    ref = build_reference()
    doc = build()
    REFERENCE_OUT.parent.mkdir(parents=True, exist_ok=True)
    REFERENCE_OUT.write_text(json.dumps(ref, indent=1) + "\n", encoding="utf-8")
    PANEL_OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(f"[OK] wrote {REFERENCE_OUT} and {PANEL_OUT} ({len(doc['controls'])} controls)")  # type: ignore[arg-type]
