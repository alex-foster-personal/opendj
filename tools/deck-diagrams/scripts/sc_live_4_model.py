"""Model for the SC LIVE 4 panel builder: constants, records, the pixel trace and px-to-mm.

Split out of build_sc_live_4_panel.py, which re-exports every name here: the panel constants,
the Wire and Control records, the `_PX` render-pixel trace, TRACE and `_mm_box`. Moved verbatim;
build_sc_live_4_panel.py is still the entry point, and this module imports nothing from it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PANEL_W_MM = 719.0
PANEL_D_MM = 404.0
DEVICE_DIR = Path(__file__).resolve().parents[1] / "devices" / "sc-live-4"
PANEL_OUT = DEVICE_DIR / "panel.json"
REFERENCE_OUT = DEVICE_DIR / "panel.reference.json"

IMAGE_PX = (2481, 3509)
PANEL_PX = {"x0": 184, "x1": 2312, "y0": 444, "y1": 1640}
MM_PER_PX = {
    "x": round(PANEL_W_MM / (PANEL_PX["x1"] - PANEL_PX["x0"] + 1), 6),
    "y": round(PANEL_D_MM / (PANEL_PX["y1"] - PANEL_PX["y0"] + 1), 6),
}
SOURCE_PDF_SHA256 = "fc22e49892305f9c8ef476008aeaa590369839a919b03547d76ca28a8bcb85ac"
SOURCE_IMAGE_SHA256 = "bfe571866ffc221d60155d0b86c8bbc670106b45bf7cbbb548c29fdef96b114d"
ALIGN_TOL_MM = 1.5
PLACEHOLDER_CH = 16
_MANUAL_IDS: list[str] = [
    "back",
    "ch1-xf-assign",
    "ch2-xf-assign",
    "ch3-xf-assign",
    "ch4-xf-assign",
    "d1-pitch-bend-plus",
    "d2-pitch-bend-minus",
    "d2-pitch-bend-plus",
    "fwd",
    "load-1",
    "load-2",
    "speaker",
    "split-cue",
]


@dataclass(frozen=True)
class Wire:
    ch: int
    kind: str  # note | cc
    id: int


@dataclass(frozen=True)
class Control:
    id: str
    fig: str
    type: str  # jog | fader | knob | pad | button | crossfader | encoder
    label: str
    does: str
    x: float
    y: float
    w: float
    h: float
    section: str
    midi: Wire
    shift_midi: Wire | None = None


# ----------------------------------------------------------------- the trace (render pixels)

# Inclusive [x0, y0, x1, y1] on the 2481 x 3509 px render of page 23. Deck 2 was read on its own
# primitives, not derived from deck 1.
_PX_DECK_1: dict[str, list[int]] = {
    "d1-auto-loop": [218, 860, 290, 932],
    "d1-loop-in": [208, 971, 247, 998],
    "d1-loop-out": [261, 971, 299, 998],
    "d1-censor": [219, 1035, 288, 1075],
    "d1-deck": [229, 1150, 279, 1200],
    "d1-track-skip-back": [210, 1270, 242, 1303],
    "d1-track-skip-fwd": [266, 1270, 298, 1303],
    "d1-beat-jump-back": [210, 1345, 242, 1377],
    "d1-beat-jump-fwd": [266, 1345, 298, 1377],
    "d1-cue": [210, 1426, 298, 1500],
    "d1-play-pause": [210, 1534, 298, 1608],
    "d1-vinyl": [808, 901, 903, 958],
    "d1-sync": [810, 1014, 848, 1040],
    "d1-key-sync": [863, 1014, 901, 1040],
    "d1-jog": [310, 914, 800, 1405],
    "d1-tempo": [826, 1181, 885, 1462],
    "d1-slip": [744, 1353, 783, 1391],
    "d1-shift": [384, 1419, 428, 1451],
    "d1-hot-cue": [438, 1424, 472, 1446],
    "d1-loop": [488, 1424, 523, 1447],
    "d1-roll": [538, 1424, 572, 1447],
    "d1-slicer": [587, 1424, 622, 1447],
    "d1-param-prev": [637, 1424, 671, 1446],
    "d1-param-next": [685, 1422, 723, 1448],
    "d1-pad-1": [390, 1472, 457, 1528],
    "d1-pad-2": [476, 1471, 546, 1530],
    "d1-pad-3": [564, 1471, 634, 1530],
    "d1-pad-4": [652, 1471, 722, 1530],
    "d1-pad-5": [390, 1548, 457, 1605],
    "d1-pad-6": [476, 1548, 546, 1606],
    "d1-pad-7": [564, 1548, 634, 1606],
    "d1-pad-8": [652, 1548, 722, 1606],
    "d1-pitch-bend-minus": [810, 1558, 844, 1584],
    "d1-pitch-bend-plus": [865, 1558, 899, 1585],
}

_PX_DECK_2: dict[str, list[int]] = {
    "d2-auto-loop": [1605, 860, 1677, 932],
    "d2-loop-in": [1596, 971, 1634, 998],
    "d2-loop-out": [1648, 971, 1686, 998],
    "d2-censor": [1606, 1035, 1676, 1075],
    "d2-deck": [1616, 1150, 1666, 1200],
    "d2-track-skip-back": [1597, 1270, 1629, 1303],
    "d2-track-skip-fwd": [1653, 1270, 1685, 1303],
    "d2-beat-jump-back": [1597, 1345, 1629, 1377],
    "d2-beat-jump-fwd": [1653, 1344, 1685, 1377],
    "d2-cue": [1597, 1426, 1685, 1500],
    "d2-play-pause": [1597, 1534, 1685, 1608],
    "d2-vinyl": [2195, 901, 2290, 958],
    "d2-sync": [2198, 1014, 2236, 1040],
    "d2-key-sync": [2250, 1014, 2288, 1040],
    "d2-jog": [1697, 914, 2187, 1405],
    "d2-tempo": [2214, 1181, 2272, 1462],
    "d2-slip": [2131, 1353, 2170, 1391],
    "d2-shift": [1771, 1419, 1815, 1451],
    "d2-hot-cue": [1825, 1424, 1860, 1446],
    "d2-loop": [1875, 1423, 1910, 1446],
    "d2-roll": [1924, 1424, 1959, 1447],
    "d2-slicer": [1975, 1424, 2009, 1446],
    "d2-param-prev": [2025, 1424, 2059, 1446],
    "d2-param-next": [2074, 1423, 2109, 1447],
    "d2-pad-1": [1776, 1472, 1842, 1528],
    "d2-pad-2": [1863, 1471, 1933, 1530],
    "d2-pad-3": [1951, 1471, 2021, 1530],
    "d2-pad-4": [2039, 1471, 2109, 1530],
    "d2-pad-5": [1776, 1548, 1842, 1605],
    "d2-pad-6": [1863, 1548, 1933, 1606],
    "d2-pad-7": [1951, 1548, 2021, 1606],
    "d2-pad-8": [2039, 1548, 2109, 1606],
    "d2-pitch-bend-minus": [2197, 1558, 2231, 1585],
    "d2-pitch-bend-plus": [2251, 1558, 2285, 1585],
}

# Mixer strips in physical order 3 1 2 4 (the guide prints the channel numbers under the CUE buttons).
_PX_MIXER: dict[str, list[int]] = {
    "ch3-level": [1075, 847, 1120, 892],
    "ch3-eq-high": [1075, 929, 1120, 974],
    "ch3-eq-mid": [1075, 1010, 1120, 1055],
    "ch3-eq-low": [1075, 1091, 1120, 1136],
    "ch3-sweep-fx": [1075, 1172, 1120, 1217],
    "ch3-cue": [1070, 1247, 1125, 1273],
    "ch3-fader": [1058, 1318, 1138, 1451],
    "ch3-xf-assign": [1079, 1513, 1117, 1537],
    "ch1-level": [1176, 847, 1220, 892],
    "ch1-eq-high": [1176, 929, 1220, 974],
    "ch1-eq-mid": [1176, 1010, 1220, 1055],
    "ch1-eq-low": [1176, 1091, 1220, 1136],
    "ch1-sweep-fx": [1176, 1172, 1220, 1217],
    "ch1-cue": [1171, 1247, 1225, 1273],
    "ch1-fader": [1158, 1318, 1238, 1451],
    "ch1-xf-assign": [1179, 1513, 1217, 1537],
    "ch2-level": [1276, 847, 1321, 892],
    "ch2-eq-high": [1276, 929, 1321, 974],
    "ch2-eq-mid": [1276, 1010, 1321, 1055],
    "ch2-eq-low": [1276, 1091, 1321, 1136],
    "ch2-sweep-fx": [1276, 1172, 1321, 1217],
    "ch2-cue": [1271, 1247, 1326, 1273],
    "ch2-fader": [1259, 1318, 1338, 1451],
    "ch2-xf-assign": [1280, 1513, 1317, 1537],
    "ch4-level": [1377, 847, 1422, 892],
    "ch4-eq-high": [1377, 929, 1422, 974],
    "ch4-eq-mid": [1377, 1010, 1422, 1055],
    "ch4-eq-low": [1377, 1091, 1422, 1136],
    "ch4-sweep-fx": [1377, 1172, 1422, 1217],
    "ch4-cue": [1372, 1247, 1426, 1273],
    "ch4-fader": [1359, 1318, 1439, 1451],
    "ch4-xf-assign": [1380, 1513, 1417, 1537],
}

_PX_GLOBAL: dict[str, list[int]] = {
    "crossfader": [1171, 1591, 1301, 1617],
    "main-vol": [1489, 847, 1534, 892],
    "speaker": [1004, 863, 1035, 915],
    "speaker-booth-level": [940, 867, 985, 912],
    "mic1-level": [940, 966, 985, 1011],
    "talkover-1": [1003, 972, 1035, 1004],
    "mic2-level": [940, 1054, 985, 1099],
    "talkover-2": [1003, 1061, 1035, 1093],
    "cue-mix": [963, 1282, 1008, 1327],
    "headphones-level": [963, 1359, 1008, 1404],
    "split-cue": [960, 1441, 996, 1472],
    "sweep-filter": [941, 1150, 974, 1183],
    "sweep-noise": [998, 1150, 1030, 1183],
    "sweep-echo": [941, 1213, 974, 1245],
    "sweep-wash": [998, 1213, 1030, 1245],
    "fx-select": [1489, 1103, 1534, 1148],
    "fx-channel-assign": [1490, 1193, 1532, 1235],
    "fx-time": [1489, 1280, 1534, 1325],
    "fx-amount": [1489, 1369, 1534, 1414],
    "fx-on-off": [1474, 1453, 1548, 1528],
    "view": [903, 553, 953, 600],
    "menu": [893, 630, 963, 668],
    "lighting": [893, 710, 963, 747],
    "back": [1533, 558, 1568, 616],
    "fwd": [1569, 558, 1604, 616],
    "browse": [1530, 613, 1608, 680],
    "load-1": [1533, 686, 1568, 741],
    "load-2": [1569, 686, 1604, 741],
}

_PX: dict[str, list[int]] = {**_PX_DECK_1, **_PX_DECK_2, **_PX_MIXER, **_PX_GLOBAL}

# Independent second read of five controls off a 25 px/pt ruled zoom (repeat pass).
_PX_REPEAT: dict[str, list[int]] = {
    "d1-cue": [210, 1425, 299, 1499],
    "ch1-level": [1177, 847, 1221, 891],
    "d1-pad-8": [651, 1548, 723, 1606],
    "fx-on-off": [1475, 1453, 1549, 1528],
    "d2-slip": [2132, 1357, 2170, 1391],
}

REPEAT_SPREAD_MM = 0.7

TRACE: dict[str, object] = {
    "source": (
        "User Guide - PRIME 4, PRIME 4+, PRIME 2, PRIME GO, PRIME GO+, SC LIVE 4, SC LIVE 2, v4.2.0 RevB, "
        "page 23 (SC LIVE 4 Top Panel, vector figure) rendered at 300 dpi, 2481 x 3509 px"
    ),
    "source_pdf_sha256": SOURCE_PDF_SHA256,
    "source_image_sha256": SOURCE_IMAGE_SHA256,
    "render": "PyMuPDF 2.1 (MuPDF 1.28.6), page.get_pixmap(dpi=300, alpha=False), PNG",
    "provenance": "docs/controller/research/SC-LIVE-4-User-Guide.md",
    "image_px": list(IMAGE_PX),
    "panel_px": PANEL_PX,
    "mm_per_px": MM_PER_PX,
    "method": (
        "Boxes read from the figure's vector primitives on the render: knob and round button = largest "
        "polygon circle of the body; button and pad = closed rounded rectangle, or the box between the nearest "
        "hairline sides; vertical fader = travel-slot hairlines with cap-grip width; crossfader = slot hairlines "
        "with cap-grip height; jog = outer platter ring. Controls in manual_ids were read off a 25 px/pt ruled "
        "zoom of the same render (arcs and switch glyphs with no closed path). Calibration: footprint "
        "hairlines, screen housing included, against the published 719 x 404 mm."
    ),
    "manual_ids": _MANUAL_IDS,
    "repeat_pass": _PX_REPEAT,
    "repeat_spread_mm": REPEAT_SPREAD_MM,
    "issue": "#9366",
    "date": "Sun 8 Nov 2026",
}


# ----------------------------------------------------------------- geometry helpers


def _mm_box(px: list[int]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = px
    sx, sy = MM_PER_PX["x"], MM_PER_PX["y"]
    return (
        round((x0 - PANEL_PX["x0"]) * sx, 1),
        round((y0 - PANEL_PX["y0"]) * sy, 1),
        round((x1 - x0 + 1) * sx, 1),
        round((y1 - y0 + 1) * sy, 1),
    )
