"""Build the Hercules DJControl Inpulse 500 practice-replica layout pair (ADR-0137, issue #10876).

Writes tools/deck-diagrams/devices/hercules-inpulse-500/panel.reference.json (measurement of record)
and panel.json (normalised for the renderer). The pixel table `_PX` is the single source of position
truth; nothing is copied from the legacy layout.json grid or from the parked PR #10488.

Sources:
- Panel size 542 x 296 mm (W x D, feet retracted): user manual section 3.1 Mechanical specifications.
- Positions: the page 2 top-panel line drawing of the English user manual, rendered at 400 dpi with
  pdftoppm (3308 x 4678 px). The drawing is vector art, so each box is the bounding box of the
  control's own outline path on that page, read in PDF points and scaled by 400 / 72: button and pad =
  body outline, knob = cap circle, encoder = knob circle (not the light ring), jog = outer platter
  ring, fader = cap width over the slot travel, crossfader = slot length over the cap height. The
  crossfader curve switch is not drawn on page 2; its housing is read on the page 18 mixer drawing and
  registered onto page 2 through both channel fader slots (x and y scale per axis). The image never
  enters the repo.
- Labels and figure numbers: the page 12 overview callouts (1 to 14) and the page 14, 18 and 20 close
  ups.
- Wire identities: apps/webui/frontend/src/lib/rb/midi/maps/hercules-inpulse-500.ts (the vendor MIDI
  commands chart, #12050). Never from tools/deck-diagrams/devices/hercules-inpulse-500/midi.json.

Run: uv run --locked python tools/deck-diagrams/scripts/build_hercules_inpulse_500_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 542.0
PANEL_D_MM = 296.0
DEVICE_ID = "hercules-inpulse-500"
MAP_CONST = "HERCULES_INPULSE_500_MAP"
DEVICE_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE_ID
PANEL_OUT = DEVICE_DIR / "panel.json"
REFERENCE_OUT = DEVICE_DIR / "panel.reference.json"

SOURCE_URL = "https://ts.hercules.com/download/sound/manuals/DJC_Inpulse500/DJControl_Inpulse_500_User_Manual_EN.pdf"
SOURCE_PDF_SHA256 = "dde094b2d83c3f99f4aa4f7eced369e2f6ddb22d9cef9c2f2542faf24ef4374a"
SOURCE_IMAGE_SHA256 = "9e5f6a7539583987c59b3f66e80011bf7834b8b20780305c9b8279dcb6a4842f"
IMAGE_PX = (3308, 4678)
# Plate outline path on page 2 (inclusive pixel box at 400 dpi).
PANEL_PX = {"x0": 427, "x1": 2884, "y0": 781, "y1": 2091}
_PLATE_W_PX = PANEL_PX["x1"] - PANEL_PX["x0"] + 1
_PLATE_H_PX = PANEL_PX["y1"] - PANEL_PX["y0"] + 1
MM_PER_PX_X = round(PANEL_W_MM / _PLATE_W_PX, 5)
MM_PER_PX_Y = round(PANEL_D_MM / _PLATE_H_PX, 5)
ALIGN_TOL_MM = 1.5
TRACE_DATE = "Thu 19 Nov 2026"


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


# Inclusive (x0, y0, x1, y1) boxes on the 400 dpi page 2 render. Both decks are read on their own
# outlines (no mirroring or translation).
_PX: dict[str, tuple[int, int, int, int]] = {
    "d1-vinyl": (500, 837, 575, 868),
    "d1-slip": (597, 837, 672, 868),
    "d1-quant": (694, 837, 769, 868),
    "d1-jog": (489, 896, 1205, 1608),
    "d1-loop-size": (505, 1568, 550, 1613),
    "d1-loop-in": (488, 1667, 530, 1694),
    "d1-loop-out": (550, 1667, 592, 1694),
    "d1-sync": (1095, 1624, 1190, 1655),
    "d1-pitch": (1102, 1760, 1184, 2028),
    "d1-shift": (493, 1760, 589, 1791),
    "d1-cue": (493, 1831, 589, 1915),
    "d1-play": (493, 1943, 589, 2026),
    "d1-mode-1": (629, 1760, 725, 1791),
    "d1-mode-2": (744, 1760, 839, 1791),
    "d1-mode-3": (858, 1760, 953, 1791),
    "d1-mode-4": (972, 1760, 1068, 1791),
    "d1-pad-1": (629, 1822, 725, 1917),
    "d1-pad-2": (744, 1822, 839, 1917),
    "d1-pad-3": (858, 1822, 953, 1917),
    "d1-pad-4": (972, 1822, 1068, 1917),
    "d1-pad-5": (629, 1941, 725, 2035),
    "d1-pad-6": (744, 1941, 839, 2035),
    "d1-pad-7": (858, 1941, 953, 2035),
    "d1-pad-8": (972, 1941, 1068, 2035),
    "d2-vinyl": (2117, 837, 2192, 868),
    "d2-slip": (2214, 837, 2289, 868),
    "d2-quant": (2311, 837, 2386, 868),
    "d2-jog": (2105, 896, 2822, 1608),
    "d2-loop-size": (2122, 1568, 2167, 1613),
    "d2-loop-in": (2105, 1667, 2147, 1694),
    "d2-loop-out": (2167, 1667, 2209, 1694),
    "d2-sync": (2712, 1624, 2807, 1655),
    "d2-pitch": (2720, 1761, 2802, 2029),
    "d2-shift": (2111, 1760, 2206, 1791),
    "d2-cue": (2111, 1831, 2206, 1915),
    "d2-play": (2111, 1943, 2206, 2026),
    "d2-mode-1": (2247, 1760, 2342, 1791),
    "d2-mode-2": (2361, 1760, 2456, 1791),
    "d2-mode-3": (2475, 1760, 2570, 1791),
    "d2-mode-4": (2590, 1760, 2685, 1791),
    "d2-pad-1": (2247, 1822, 2342, 1917),
    "d2-pad-2": (2361, 1822, 2456, 1917),
    "d2-pad-3": (2475, 1822, 2570, 1917),
    "d2-pad-4": (2590, 1822, 2685, 1917),
    "d2-pad-5": (2247, 1941, 2342, 2035),
    "d2-pad-6": (2361, 1941, 2456, 2035),
    "d2-pad-7": (2475, 1941, 2570, 2035),
    "d2-pad-8": (2590, 1941, 2685, 2035),
    "ch1-gain": (1422, 875, 1510, 963),
    "ch1-high": (1422, 1021, 1510, 1109),
    "ch1-mid": (1422, 1167, 1510, 1255),
    "ch1-low": (1422, 1313, 1510, 1402),
    "ch1-filter": (1423, 1488, 1509, 1574),
    "ch1-cue": (1421, 1638, 1511, 1673),
    "ch1-load": (1507, 824, 1597, 859),
    "ch1-fader": (1417, 1721, 1516, 1922),
    "ch2-gain": (1800, 875, 1889, 963),
    "ch2-high": (1800, 1021, 1889, 1109),
    "ch2-mid": (1800, 1167, 1889, 1255),
    "ch2-low": (1800, 1313, 1889, 1402),
    "ch2-filter": (1801, 1488, 1888, 1574),
    "ch2-cue": (1799, 1638, 1889, 1673),
    "ch2-load": (1714, 824, 1804, 859),
    "ch2-fader": (1798, 1721, 1897, 1922),
    "browse": (1619, 877, 1692, 949),
    "assistant": (1610, 1048, 1700, 1082),
    "guide": (1610, 1638, 1700, 1673),
    "fx-1": (1603, 1477, 1644, 1517),
    "fx-2": (1666, 1477, 1708, 1517),
    "fx-3": (1603, 1540, 1644, 1580),
    "fx-4": (1666, 1540, 1708, 1580),
    "master-cue": (1949, 1308, 2040, 1343),
    "master": (1950, 944, 2039, 1033),
    "phones-mix": (1950, 1414, 2039, 1502),
    "phones-level": (1950, 1560, 2039, 1648),
    "mic-vol": (1272, 944, 1360, 1032),
    "mic-high": (1272, 1091, 1360, 1179),
    "mic-low": (1272, 1237, 1360, 1325),
    "aux-vol": (1272, 1414, 1360, 1502),
    "aux-filter": (1272, 1560, 1360, 1648),
    "crossfader": (1553, 1964, 1755, 2064),
    "xfader-curve": (1626, 1901, 1683, 1937),
}

# Independent second pass: ink-edge scan outward from each box centre on the 400 dpi raster (not the
# vector paths), giving the inner edge of each outline stroke.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-play": (494, 1944, 588, 2025),
    "d1-cue": (494, 1832, 588, 1914),
    "d2-pad-3": (2476, 1823, 2569, 1916),
    "d1-pad-6": (745, 1942, 838, 2034),
    "ch1-cue": (1422, 1639, 1510, 1672),
    "fx-1": (1604, 1478, 1643, 1516),
    "d2-sync": (2713, 1625, 2806, 1654),
    "master-cue": (1950, 1309, 2039, 1342),
    "d1-vinyl": (501, 838, 574, 867),
    "ch2-load": (1715, 825, 1803, 858),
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
        "Hercules DJControl Inpulse 500 user manual EN, page 2 (1. Overview top-panel line drawing), "
        "rendered at 400 dpi with pdftoppm; crossfader curve switch from the page 18 mixer drawing"
    ),
    "source_url": SOURCE_URL,
    "source_pdf_sha256": SOURCE_PDF_SHA256,
    "source_image_sha256": SOURCE_IMAGE_SHA256,
    "image_px": list(IMAGE_PX),
    "panel_px": dict(PANEL_PX),
    "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
    "calibration": (
        "anisotropic: published 542 mm width maps to the plate outline width (2458 px) and published "
        "296 mm depth to the drawn plate height (1311 px). The drawing is 1.875:1 against 1.831:1 "
        "published, so x and y scales differ by 2.4 percent."
    ),
    "method": (
        "Vector outline bounding boxes read from the page 2 PDF paths (points x 400 / 72, floor and ceil "
        "to inclusive pixels), checked as an overlay on the raster. Each deck is read on its own outlines. "
        "xfader-curve: page 18 housing mapped through both channel fader slots "
        "(x scale 0.49127, y scale 0.48885, page 18 to page 2 at 200 dpi)."
    ),
    "occluded": {
        "xfader-curve": "not drawn on page 2; registered from the page 18 mixer drawing",
        "d1-jog": "outer platter ring; the light-guide arrows below it are not controls",
        "d2-jog": "outer platter ring; the light-guide arrows below it are not controls",
    },
    "repeat_pass": {k: list(v) for k, v in _PX_REPEAT.items()},
    "repeat_controls": sorted(_PX_REPEAT),
    "repeat_spread_mm": _repeat_spread_mm(),
    "issue": "#10876",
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


def _c(
    cid: str,
    fig: str,
    typ: str,
    label: str,
    does: str,
    section: str,
    midi: Wire | None,
    shift: Wire | None = None,
) -> Control:
    return Control(cid, fig, typ, label, does, 0, 0, 0, 0, section, midi, shift)


_MODES = (("HOT CUE", "MODE 5"), ("LOOP", "MODE 6"), ("SLICER", "MODE 7"), ("SAMPLER", "MODE 8"))


def _deck(deck: int) -> list[Control]:
    ch, sch, pch = deck + 1, deck + 4, deck + 6
    p = f"d{deck}-"
    tail = f" (deck {deck})"
    out = [
        _c(
            p + "vinyl",
            "5",
            "button",
            "VINYL",
            "Toggle scratch mode on the jog top" + tail,
            "deck",
            Wire(ch, "note", 0x03),
        ),
        _c(p + "slip", "5", "button", "SLIP", "Toggle slip mode" + tail, "deck", Wire(ch, "note", 0x01)),
        _c(p + "quant", "5", "button", "QUANT.", "Toggle quantize" + tail, "deck", Wire(ch, "note", 0x02)),
        _c(p + "jog", "14", "jog", "JOG", "Nudge, or scratch when VINYL is lit" + tail, "deck", Wire(ch, "cc", 0x09)),
        _c(
            p + "loop-size",
            "4",
            "encoder",
            "AUTOLOOP",
            "Turn to change the loop length" + tail,
            "deck",
            Wire(ch, "cc", 0x0E),
        ),
        _c(p + "loop-in", "4", "button", "IN", "Set the loop start" + tail, "deck", Wire(ch, "note", 0x09)),
        _c(
            p + "loop-out",
            "4",
            "button",
            "OUT",
            "Set the loop end, or exit the loop" + tail,
            "deck",
            Wire(ch, "note", 0x0A),
        ),
        _c(
            p + "sync",
            "3",
            "button",
            "SYNC",
            "Match tempo to the other deck" + tail,
            "deck",
            Wire(ch, "note", 0x05),
            Wire(sch, "note", 0x05),
        ),
        _c(p + "pitch", "3", "fader", "TEMPO", "Tempo fader" + tail, "deck", Wire(ch, "cc", 0x08)),
        _c(
            p + "shift",
            "1",
            "button",
            "SHIFT",
            "Hold for each control's second function" + tail,
            "deck",
            Wire(ch, "note", 0x04),
        ),
        _c(
            p + "cue",
            "1",
            "button",
            "CUE",
            "Set or return to the cue point" + tail,
            "deck",
            Wire(ch, "note", 0x06),
            Wire(sch, "note", 0x06),
        ),
        _c(
            p + "play",
            "1",
            "button",
            "PLAY/PAUSE",
            "Start or pause the deck" + tail,
            "deck",
            Wire(ch, "note", 0x07),
            Wire(sch, "note", 0x07),
        ),
    ]
    out.extend(
        _c(
            f"{p}mode-{i + 1}",
            "2",
            "button",
            base,
            f"Pad mode {i + 1}; with SHIFT, {alt.lower()}{tail}",
            "performance",
            Wire(ch, "note", 0x0F + i),
            Wire(ch, "note", 0x13 + i),
        )
        for i, (base, alt) in enumerate(_MODES)
    )
    out.extend(
        _c(
            f"{p}pad-{i + 1}",
            "2",
            "pad",
            f"PAD {i + 1}",
            f"Performance pad in hot-cue mode{tail}",
            "performance",
            Wire(pch, "note", i),
            Wire(pch, "note", 0x08 + i),
        )
        for i in range(8)
    )
    return out


def _channel(n: int) -> list[Control]:
    ch, sch = n + 1, n + 4
    p = f"ch{n}-"
    tail = f" (channel {n})"
    return [
        _c(p + "gain", "7", "knob", "GAIN", "Channel gain" + tail, "mixer", Wire(ch, "cc", 0x05)),
        _c(p + "high", "7", "knob", "HIGH", "High EQ band" + tail, "mixer", Wire(ch, "cc", 0x04)),
        _c(p + "mid", "7", "knob", "MID", "Mid EQ band" + tail, "mixer", Wire(ch, "cc", 0x03)),
        _c(p + "low", "7", "knob", "LOW", "Low EQ band" + tail, "mixer", Wire(ch, "cc", 0x02)),
        _c(
            p + "filter",
            "8",
            "knob",
            "FILTER",
            "Low-pass to high-pass filter, or the FX amount" + tail,
            "effect",
            Wire(ch, "cc", 0x01),
        ),
        _c(p + "cue", "9", "button", "CUE", "Headphone cue for this channel" + tail, "mixer", Wire(ch, "note", 0x0C)),
        _c(
            p + "load",
            "6",
            "button",
            "LOAD",
            f"Load the selected track on deck {n}",
            "browse",
            Wire(ch, "note", 0x0D),
            Wire(sch, "note", 0x0D),
        ),
        _c(p + "fader", "9", "fader", "VOLUME", "Channel volume" + tail, "mixer", Wire(ch, "cc", 0x00)),
    ]


def _globals() -> list[Control]:
    out = [
        _c(
            "browse",
            "6",
            "encoder",
            "BROWSE",
            "Turn to move through the library",
            "browse",
            Wire(1, "cc", 0x01),
            Wire(4, "cc", 0x01),
        ),
        _c("assistant", "6", "button", "ASSISTANT", "Suggest well-suited tracks", "browse", Wire(1, "note", 0x01)),
        _c(
            "guide",
            "9",
            "button",
            "BEATMATCH GUIDE",
            "Light the tempo and phase guides (the chart prints the ASSISTANT note for it, so it stays unwired)",
            "mixer",
            None,
        ),
    ]
    out.extend(
        _c(
            f"fx-{i + 1}",
            "8",
            "button",
            f"FX{i + 1}",
            f"Apply effect {i + 1} through the FILTER knobs",
            "effect",
            Wire(1, "note", 0x14 + i),
            Wire(4, "note", 0x14 + i),
        )
        for i in range(4)
    )
    out.extend(
        [
            _c(
                "master-cue",
                "12",
                "button",
                "MASTER CUE",
                "Play the master output on the headphones",
                "mixer",
                Wire(1, "note", 0x02),
                Wire(4, "note", 0x02),
            ),
            _c("master", "12", "knob", "MASTER VOL.", "Master output level", "mixer", Wire(1, "cc", 0x03)),
            _c(
                "phones-mix",
                "13",
                "knob",
                "CUE / MASTER",
                "Blend cue and master in the headphones",
                "mixer",
                Wire(1, "cc", 0x05),
            ),
            _c("phones-level", "13", "knob", "PHONES VOL.", "Headphone level", "mixer", Wire(1, "cc", 0x04)),
            _c("mic-vol", "10", "knob", "MIC VOL.", "Microphone level (hardware)", "mixer", Wire(1, "cc", 0x06)),
            _c("mic-high", "10", "knob", "MIC HIGH", "Microphone treble (hardware)", "mixer", Wire(1, "cc", 0x07)),
            _c("mic-low", "10", "knob", "MIC LOW", "Microphone bass (hardware)", "mixer", Wire(1, "cc", 0x08)),
            _c("aux-vol", "11", "knob", "AUX VOL.", "Aux input level (hardware)", "mixer", Wire(1, "cc", 0x09)),
            _c("aux-filter", "11", "knob", "AUX FILTER", "Aux input filter (hardware)", "mixer", Wire(1, "cc", 0x0A)),
            _c(
                "crossfader",
                "9",
                "crossfader",
                "CROSSFADER",
                "Blend between the two decks",
                "mixer",
                Wire(1, "cc", 0x00),
            ),
            _c(
                "xfader-curve",
                "9",
                "button",
                "CURVE",
                "Crossfader curve switch: off, mix or scratch",
                "mixer",
                Wire(1, "note", 0x18),
            ),
        ]
    )
    return out


def _controls() -> list[Control]:
    base = [*_deck(1), *_deck(2), *_channel(1), *_channel(2), *_globals()]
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
    **{(d + 1, "cc", 0x0A): f"jog vinyl CC on deck {d}: same jog action, one wire per control" for d in (1, 2)},
    **{(d + 1, "note", 0x2C): f"AUTOLOOP push on deck {d}: the encoder carries its turn CC" for d in (1, 2)},
    **{(d + 1, "note", 0x0B): f"IN long press on deck {d}: a hold of the same button" for d in (1, 2)},
    **{(d + 1, "note", 0x0E): f"LOAD long press on deck {d}: a hold of the same button" for d in (1, 2)},
    **{(2, "note", 0x40 + i): f"deck 1 mode {i + 1} long press: a hold of the same button" for i in range(4)},
    **{(3, "note", 0x40 + i): f"deck 2 mode {i + 1} long press: a hold of the same button" for i in range(3)},
    (1, "note", 0x00): "BROWSE push: the encoder carries its turn CC",
    (4, "note", 0x00): "SHIFT + BROWSE push: the encoder carries its turn CC",
    (1, "cc", 0x02): "BROWSE turned with ASSISTANT held: a chord of two drawn controls",
    (1, "cc", 0x0B): "crossfader curve position CC: the curve switch carries its on/off note",
}


def build() -> dict[str, object]:
    controls = _normalised(_controls())
    for c in controls:
        if c.x < 0 or c.y < 0 or c.x + c.w > PANEL_W_MM or c.y + c.h > PANEL_D_MM:
            raise SystemExit(f"[ERROR] {c.id} lies outside the panel: {c.x},{c.y},{c.w},{c.h}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE_ID,
        "display_name": "2-deck USB controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": "Hercules DJControl Inpulse 500 user manual, section 3.1 Mechanical specifications (54 x 29.6 cm)",
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/hercules-inpulse-500.ts (vendor MIDI commands chart)",
            "positions": (
                "measured trace of the manual page 2 top-panel drawing, normalised for the renderer; "
                f"reference: devices/{DEVICE_ID}/panel.reference.json (ADR-0137)"
            ),
        },
        "out_of_scope": [
            "pad modes other than HOT CUE: pads carry the mode 1 wire, SHIFT pads the mode 1 SHIFT wire",
            "MSB/LSB companion CCs: each control carries its MSB",
            "jog touch: the chart prints the tempo fader MSB for it, so the map leaves it unbound",
            "BEATMATCH GUIDE: the chart prints the ASSISTANT note 90 01 for it, so it is drawn unwired",
            "long presses, encoder pushes and the BROWSE + ASSISTANT chord: no separate control to draw",
            "VU meters, tempo and phase light guides, energy ring: outputs only",
            "front and rear jacks: no performance input",
        ],
        "controls": _serialise_controls(controls),
    }


def _export_wires() -> tuple[set[tuple[int, str, int]], set[tuple[int, str, int]]]:
    root = Path(__file__).resolve().parents[3]
    doc = json.loads((root / "apps" / "audio-engine" / "maps" / "device-maps.json").read_text(encoding="utf-8"))
    export = next(m for m in doc["maps"] if m["nameMatch"] == "Inpulse\\s*500")
    bound = {(s["ch"], s["kind"], s["id"]) for s in (b["source"] for b in export["bindings"])}
    hinted = {(s["ch"], s["kind"], s["id"]) for s in (h["source"] for h in export.get("hints", []))}
    return bound, hinted


def _verify_map_export() -> None:
    bound, hinted = _export_wires()
    drawn: list[tuple[int, str, int]] = []
    for c in _controls():
        for w in (c.midi, c.shift_midi):
            if w is not None:
                drawn.append((w.ch, w.kind, w.id))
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
