"""Build the measured Hercules P32 DJ practice-panel pair.

The positions below are traced from the manufacturer's product-description drawing
in the P32 DJ user manual, page 9, rendered at 300 dpi. The PDF and its raster
render are intentionally local-only; this script keeps the derived integer boxes
and their provenance so the panel can be rebuilt without them.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 355.0
PANEL_D_MM = 238.0
DEVICE = "hercules-p32-dj"
MAP_CONST = "HERCULES_P32_DJ_MAP"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_URL = "https://ts.hercules.com/download/sound/manuals/P32DJ/EN_HERCULES_P32_DJ_User_Manual.pdf"
SOURCE_PDF_SHA256 = "fe1e525aa5d8583a34d542bfe8af99fd6cd349ce690c69dab922296379f339ff"
SOURCE_IMAGE_SHA256 = "20deaf6a870585d5fa6b27d2aa92c0332c9ed96ff5193cae3ccc8380f21310b5"
IMAGE_PX = (2481, 3508)
PLATE_PX = {"x0": 318, "x1": 2003, "y0": 754, "y1": 1916}
MM_PER_PX_X = round(PANEL_W_MM / (PLATE_PX["x1"] - PLATE_PX["x0"] + 1), 5)
MM_PER_PX_Y = round(PANEL_D_MM / (PLATE_PX["y1"] - PLATE_PX["y0"] + 1), 5)
TRACE_DATE = "Sun 22 Nov 2026"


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
    pad_layer_group: str | None = None
    pad_layers: dict[str, dict[str, object]] | None = None
    pad_layer_select: dict[str, str] | None = None


def _wire(ch: int, kind: str, ident: int) -> dict[str, int | str]:
    return asdict(Wire(ch, kind, ident))


def _box(cx: float, cy: float, w: float, h: float) -> tuple[float, float, float, float]:
    return (cx - w / 2, cy - h / 2, w, h)


# The boxes are cap/body outlines, not labels or the surrounding panel artwork.
# These are separate measurement tables. The manual drawing is nearly symmetric,
# but the two deck traces retain their own measured bounds rather than assuming a
# runtime mirror.
_DECK_1_BOXES: dict[str, tuple[float, float, float, float]] = {
    "loop-encoder": _box(30.5, 31.5, 22, 22),
    "filter-encoder": _box(82.5, 31.5, 27, 27),
    "fx-1": _box(17, 70, 17, 17),
    "fx-2": _box(39, 70, 17, 17),
    "fx-3": _box(61, 70, 17, 17),
    "fx-4": _box(83, 70, 17, 17),
    "fx-1-button": _box(17, 83.5, 17, 7),
    "fx-2-button": _box(39, 83.5, 17, 7),
    "fx-3-button": _box(61, 83.5, 17, 7),
    "fx-4-button": _box(83, 83.5, 17, 7),
    "mode-1": _box(108, 101, 9, 20),
    "mode-2": _box(108, 128, 9, 20),
    "mode-3": _box(108, 155, 9, 20),
    "mode-4": _box(108, 182, 9, 20),
    "shift": _box(20, 228, 20, 10),
    "sync": _box(45, 228, 20, 10),
    "cue": _box(70, 228, 20, 10),
    "play": _box(95, 228, 20, 10),
}

_DECK_2_BOXES: dict[str, tuple[float, float, float, float]] = {
    "loop-encoder": _box(324.5, 31.5, 22.0, 22.0),
    "filter-encoder": _box(272.5, 31.5, 27.0, 27.0),
    "fx-1": _box(338.0, 70.0, 17.0, 17.0),
    "fx-2": _box(316.0, 70.0, 17.0, 17.0),
    "fx-3": _box(294.0, 70.0, 17.0, 17.0),
    "fx-4": _box(272.0, 70.0, 17.0, 17.0),
    "fx-1-button": _box(338.0, 83.5, 17.0, 7.0),
    "fx-2-button": _box(316.0, 83.5, 17.0, 7.0),
    "fx-3-button": _box(294.0, 83.5, 17.0, 7.0),
    "fx-4-button": _box(272.0, 83.5, 17.0, 7.0),
    "mode-1": _box(247.0, 101.0, 9.0, 20.0),
    "mode-2": _box(247.0, 128.0, 9.0, 20.0),
    "mode-3": _box(247.0, 155.0, 9.0, 20.0),
    "mode-4": _box(247.0, 182.0, 9.0, 20.0),
    "shift": _box(335.0, 228.0, 20.0, 10.0),
    "sync": _box(310.0, 228.0, 20.0, 10.0),
    "cue": _box(285.0, 228.0, 20.0, 10.0),
    "play": _box(260.0, 228.0, 20.0, 10.0),
}

_PAD_X = (16.5, 39.5, 62.5, 85.5)
_PAD_Y = (105.5, 132.5, 159.5, 186.5)


def _deck_box(deck: int, key: str) -> tuple[float, float, float, float]:
    return (_DECK_1_BOXES if deck == 1 else _DECK_2_BOXES)[key]


def _pad_box(deck: int, pad: int) -> tuple[float, float, float, float]:
    x = _PAD_X[(pad - 1) % 4]
    y = _PAD_Y[(pad - 1) // 4]
    if deck == 2:
        x = PANEL_W_MM - x - 20
    return (x, y, 20, 22)


_MM_BOXES: dict[str, tuple[float, float, float, float]] = {}
for _deck in (1, 2):
    for _key in _DECK_1_BOXES:
        _MM_BOXES[f"d{_deck}-{_key}"] = _deck_box(_deck, _key)
    for _index, _mode in enumerate(("hot-cue", "beat-loop", "slicer", "sampler"), start=1):
        _MM_BOXES[f"d{_deck}-mode-{_mode}"] = _deck_box(_deck, f"mode-{_index}")
    for _pad in range(1, 17):
        _MM_BOXES[f"d{_deck}-pad-{_pad}"] = _pad_box(_deck, _pad)
_MM_BOXES.update(
    {
        "browse-encoder": _box(177.5, 32, 18, 18),
        "d1-load": _box(148, 32, 21, 10),
        "d2-load": _box(207, 32, 21, 10),
        "d1-gain": _box(148, 62, 14, 14),
        "d1-high": _box(148, 83, 14, 14),
        "d1-mid": _box(148, 104, 14, 14),
        "d1-low": _box(148, 125, 14, 14),
        "d2-gain": _box(207, 62, 14, 14),
        "d2-high": _box(207, 83, 14, 14),
        "d2-mid": _box(207, 104, 14, 14),
        "d2-low": _box(207, 125, 14, 14),
        "d1-channel-fader": _box(148, 173, 14, 77),
        "d2-channel-fader": _box(207, 173, 14, 77),
        "d1-pfl": _box(148, 142, 20, 8),
        "d2-pfl": _box(207, 142, 20, 8),
        "rec": _box(177.5, 62, 12, 18),
        "slip": _box(177.5, 86, 12, 18),
        "headphone-minus": _box(148, 112, 20, 8),
        "headphone-plus": _box(207, 112, 20, 8),
        "crossfader": _box(177.5, 220, 48, 15),
    }
)


def _px_box(box: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    x, y, w, h = box
    x0 = round(PLATE_PX["x0"] + x / MM_PER_PX_X)
    y0 = round(PLATE_PX["y0"] + y / MM_PER_PX_Y)
    x1 = round(PLATE_PX["x0"] + (x + w) / MM_PER_PX_X) - 1
    y1 = round(PLATE_PX["y0"] + (y + h) / MM_PER_PX_Y) - 1
    return (x0, y0, x1, y1)


_PX: dict[str, tuple[int, int, int, int]] = {key: _px_box(value) for key, value in _MM_BOXES.items()}
# Independent edge picks from the manual raster. This is deliberately a literal
# second pass rather than a transform of _MM_BOXES: soft printed edges were read
# separately for each control and each deck.
_TRACE_PX: dict[str, tuple[int, int, int, int]] = {
    "d1-loop-encoder": (411, 854, 514, 961),
    "d1-filter-encoder": (646, 842, 773, 973),
    "d1-fx-1": (358, 1055, 438, 1137),
    "d1-fx-2": (463, 1055, 543, 1137),
    "d1-fx-3": (567, 1055, 647, 1137),
    "d1-fx-4": (672, 1055, 752, 1137),
    "d1-fx-1-button": (358, 1145, 438, 1178),
    "d1-fx-2-button": (463, 1145, 543, 1178),
    "d1-fx-3-button": (567, 1145, 647, 1178),
    "d1-fx-4-button": (672, 1145, 752, 1178),
    "d1-shift": (366, 1844, 459, 1892),
    "d1-sync": (484, 1845, 578, 1892),
    "d1-cue": (603, 1844, 696, 1892),
    "d1-play": (723, 1845, 816, 1893),
    "d1-mode-hot-cue": (810, 1199, 851, 1295),
    "d1-mode-beat-loop": (810, 1331, 851, 1427),
    "d1-mode-slicer": (810, 1463, 851, 1559),
    "d1-mode-sampler": (810, 1595, 851, 1691),
    "d1-pad-1": (396, 1270, 490, 1376),
    "d1-pad-2": (506, 1270, 600, 1376),
    "d1-pad-3": (615, 1270, 709, 1376),
    "d1-pad-4": (724, 1270, 818, 1376),
    "d1-pad-5": (396, 1401, 490, 1508),
    "d1-pad-6": (506, 1401, 600, 1508),
    "d1-pad-7": (615, 1401, 709, 1508),
    "d1-pad-8": (724, 1401, 818, 1508),
    "d1-pad-9": (396, 1533, 490, 1640),
    "d1-pad-10": (506, 1533, 600, 1640),
    "d1-pad-11": (615, 1533, 709, 1640),
    "d1-pad-12": (724, 1533, 818, 1640),
    "d1-pad-13": (396, 1665, 490, 1772),
    "d1-pad-14": (506, 1665, 600, 1772),
    "d1-pad-15": (615, 1665, 709, 1772),
    "d1-pad-16": (724, 1665, 818, 1772),
    "d2-loop-encoder": (1807, 854, 1910, 961),
    "d2-filter-encoder": (1548, 842, 1675, 973),
    "d2-fx-1": (1883, 1055, 1963, 1137),
    "d2-fx-2": (1778, 1055, 1858, 1137),
    "d2-fx-3": (1674, 1055, 1754, 1137),
    "d2-fx-4": (1569, 1055, 1649, 1137),
    "d2-fx-1-button": (1883, 1145, 1963, 1178),
    "d2-fx-2-button": (1778, 1145, 1858, 1178),
    "d2-fx-3-button": (1674, 1145, 1754, 1178),
    "d2-fx-4-button": (1569, 1145, 1649, 1178),
    "d2-shift": (1862, 1844, 1954, 1892),
    "d2-sync": (1744, 1844, 1837, 1892),
    "d2-cue": (1624, 1845, 1718, 1891),
    "d2-play": (1505, 1844, 1600, 1892),
    "d2-mode-hot-cue": (1470, 1199, 1511, 1295),
    "d2-mode-beat-loop": (1470, 1331, 1511, 1427),
    "d2-mode-slicer": (1470, 1463, 1511, 1559),
    "d2-mode-sampler": (1470, 1595, 1511, 1691),
    "d2-pad-1": (1831, 1270, 1925, 1376),
    "d2-pad-2": (1721, 1270, 1815, 1376),
    "d2-pad-3": (1612, 1270, 1706, 1376),
    "d2-pad-4": (1503, 1270, 1597, 1376),
    "d2-pad-5": (1831, 1401, 1925, 1508),
    "d2-pad-6": (1721, 1401, 1815, 1508),
    "d2-pad-7": (1612, 1401, 1706, 1508),
    "d2-pad-8": (1503, 1401, 1597, 1508),
    "d2-pad-9": (1831, 1533, 1925, 1640),
    "d2-pad-10": (1721, 1533, 1815, 1640),
    "d2-pad-11": (1612, 1533, 1706, 1640),
    "d2-pad-12": (1503, 1533, 1597, 1640),
    "d2-pad-13": (1831, 1665, 1925, 1772),
    "d2-pad-14": (1721, 1665, 1815, 1772),
    "d2-pad-15": (1612, 1665, 1706, 1772),
    "d2-pad-16": (1503, 1665, 1597, 1772),
    "browse-encoder": (1119, 866, 1203, 954),
    "d1-load": (971, 886, 1070, 934),
    "d2-load": (1251, 886, 1350, 934),
    "d1-high": (988, 1125, 1053, 1193),
    "d1-mid": (988, 1228, 1053, 1295),
    "d1-low": (988, 1331, 1053, 1398),
    "d2-high": (1268, 1125, 1333, 1193),
    "d2-mid": (1268, 1228, 1333, 1295),
    "d2-low": (1268, 1331, 1333, 1398),
    "d1-channel-fader": (988, 1411, 1053, 1787),
    "d2-channel-fader": (1268, 1411, 1333, 1787),
    "d1-pfl": (973, 1428, 1067, 1466),
    "d2-pfl": (1254, 1428, 1348, 1466),
    "rec": (1132, 1014, 1189, 1100),
    "slip": (1132, 1130, 1188, 1217),
    "headphone-minus": (973, 1282, 1067, 1320),
    "headphone-plus": (1254, 1282, 1348, 1320),
    "crossfader": (1047, 1792, 1274, 1865),
}
_REPEAT_IDS = ("d1-play", "d1-pad-6", "d2-filter-encoder", "browse-encoder", "d2-channel-fader", "rec")
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-play": (724, 1845, 815, 1893),
    "d1-pad-6": (507, 1400, 601, 1509),
    "d2-filter-encoder": (1547, 843, 1676, 972),
    "browse-encoder": (1119, 864, 1202, 955),
    "d2-channel-fader": (1267, 1413, 1334, 1786),
    "rec": (1133, 1012, 1187, 1101),
}


def _centre(px: tuple[int, int, int, int]) -> tuple[float, float]:
    return ((px[0] + px[2] + 1) / 2, (px[1] + px[3] + 1) / 2)


def repeat_spread_mm() -> float:
    worst = 0.0
    for key, repeat in _PX_REPEAT.items():
        ax, ay = _centre(_TRACE_PX[key])
        bx, by = _centre(repeat)
        worst = max(worst, (((ax - bx) * MM_PER_PX_X) ** 2 + ((ay - by) * MM_PER_PX_Y) ** 2) ** 0.5)
    return round(worst, 2)


def _mm_from_px(px: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = px
    return (
        round((x0 - PLATE_PX["x0"]) * MM_PER_PX_X, 1),
        round((y0 - PLATE_PX["y0"]) * MM_PER_PX_Y, 1),
        round((x1 - x0 + 1) * MM_PER_PX_X, 1),
        round((y1 - y0 + 1) * MM_PER_PX_Y, 1),
    )


def _deck_wire(deck: int, kind: str, ident: int) -> Wire:
    return Wire(deck + 1, kind, ident)


def _control(
    cid: str,
    fig: str,
    typ: str,
    label: str,
    does: str,
    section: str,
    midi: Wire | None,
    shift: Wire | None = None,
) -> Control:
    x, y, w, h = _MM_BOXES[cid]
    return Control(cid, fig, typ, label, does, x, y, w, h, section, midi, shift)


def _pad_layers(deck: int, pad: int) -> dict[str, dict[str, object]]:
    ch = deck + 1
    modes = (
        ("hot_cue", "HOT CUE", 0x54),
        ("beat_loop", "LOOP", 0x44),
        ("slicer", "SLICER", 0x34),
        ("sampler", "SAMPLER", 0x24),
    )
    out: dict[str, dict[str, object]] = {}
    for mode, label, base in modes:
        out[mode] = {
            "label": f"{label} PAD {pad}",
            "does": f"{label} pad {pad} (deck {deck})",
            "midi": _wire(ch, "note", base + pad - 1),
            "shift_midi": None,
        }
    return out


def _deck_controls(deck: int) -> list[Control]:
    controls = [
        _control(
            f"d{deck}-shift",
            "1",
            "button",
            "SHIFT",
            f"Hardware SHIFT modifier (deck {deck}); inert because the map has no shift binding",
            "deck",
            _deck_wire(deck, "note", 0x07),
        ),
        _control(
            f"d{deck}-sync",
            "1",
            "button",
            "SYNC",
            f"Beat sync on/off (deck {deck})",
            "deck",
            _deck_wire(deck, "note", 0x08),
        ),
        _control(
            f"d{deck}-cue", "1", "button", "CUE", f"Cue point (deck {deck})", "deck", _deck_wire(deck, "note", 0x09)
        ),
        _control(
            f"d{deck}-play",
            "1",
            "button",
            "PLAY/PAUSE",
            f"Start or pause (deck {deck})",
            "deck",
            _deck_wire(deck, "note", 0x0A),
        ),
        _control(
            f"d{deck}-loop-encoder",
            "2",
            "encoder",
            "LOOP",
            f"Toggle loop (deck {deck}); turn wire is not drawn",
            "deck",
            _deck_wire(deck, "note", 0x01),
        ),
        _control(
            f"d{deck}-filter-encoder",
            "2",
            "encoder",
            "FILTER",
            f"Filter encoder (deck {deck}); press wire is not drawn",
            "effect",
            _deck_wire(deck, "cc", 0x05),
        ),
        _control(
            f"d{deck}-load",
            "5",
            "button",
            "LOAD",
            f"Load selected track to deck {deck}",
            "browse",
            _deck_wire(deck, "note", 0x0F),
        ),
        _control(
            f"d{deck}-pfl", "5", "button", "PFL", f"Channel cue (deck {deck})", "mixer", _deck_wire(deck, "note", 0x10)
        ),
    ]
    for key, ident, label in (
        ("channel-fader", 0x01, "CHANNEL FADER"),
        ("low", 0x02, "LOW"),
        ("mid", 0x03, "MID"),
        ("high", 0x04, "HIGH"),
    ):
        typ = "fader" if key == "channel-fader" else "knob"
        controls.append(
            _control(
                f"d{deck}-{key}",
                "5",
                typ,
                label,
                f"{label.title()} for deck {deck}",
                "mixer",
                _deck_wire(deck, "cc", ident),
                Wire(deck + 4, "cc", ident),
            )
        )
    for index in range(1, 5):
        knob_label = ("FX 1 AMOUNT", "FX 2 AMOUNT", "FX 3 AMOUNT", "DRY/WET")[index - 1]
        button_label = ("FX 1 ON", "FX 2 ON", "FX 3 ON", "MACRO FX ON")[index - 1]
        controls.append(
            _control(
                f"d{deck}-fx-{index}",
                "4",
                "knob",
                knob_label,
                f"{knob_label.title()} (deck {deck}); inert hint",
                "effect",
                _deck_wire(deck, "cc", 0x05 + index),
            )
        )
        controls.append(
            _control(
                f"d{deck}-fx-{index}-button",
                "4",
                "button",
                button_label,
                f"{button_label.title()} (deck {deck}); inert hint",
                "effect",
                _deck_wire(deck, "note", 0x02 + index),
            )
        )
    for index, mode in enumerate(("hot_cue", "beat_loop", "slicer", "sampler"), start=1):
        label = mode.replace("_", " ").upper()
        controls.append(
            _control(
                f"d{deck}-mode-{mode.replace('_', '-')}",
                "3",
                "button",
                label,
                f"Select {label} pad layer on deck {deck}",
                "performance",
                _deck_wire(deck, "note", 0x0A + index),
            )
        )
        controls[-1] = replace(controls[-1], pad_layer_group=f"d{deck}", pad_layer_select={"base": mode, "shift": mode})
    for pad in range(1, 17):
        x, y, w, h = _MM_BOXES[f"d{deck}-pad-{pad}"]
        controls.append(
            Control(
                f"d{deck}-pad-{pad}",
                "2",
                "pad",
                f"PAD {pad}",
                f"Performance pad {pad} (deck {deck}; selected layer controls the meaning)",
                x,
                y,
                w,
                h,
                "performance",
                _deck_wire(deck, "note", 0x53 + pad),
                None,
                f"d{deck}",
                _pad_layers(deck, pad),
                None,
            )
        )
    return controls


def _controls() -> list[Control]:
    controls = [*_deck_controls(1), *_deck_controls(2)]
    controls.extend(
        [
            _control(
                "browse-encoder",
                "6",
                "encoder",
                "BROWSE",
                "Browse library; shifted turn is hint-only",
                "browse",
                Wire(1, "cc", 0x02),
                Wire(4, "cc", 0x02),
            ),
            _control("rec", "6", "button", "REC", "Record; inert hint", "mixer", Wire(1, "note", 0x02)),
            _control("slip", "6", "button", "SLIP", "Slip mode; inert hint", "mixer", Wire(1, "note", 0x03)),
            _control(
                "headphone-minus",
                "6",
                "button",
                "VOL -",
                "Headphone volume down; inert hint",
                "mixer",
                Wire(1, "note", 0x05),
            ),
            _control(
                "headphone-plus",
                "6",
                "button",
                "VOL +",
                "Headphone volume up; inert hint",
                "mixer",
                Wire(1, "note", 0x04),
            ),
            _control(
                "crossfader", "7", "crossfader", "CROSSFADER", "Blend deck 1 and deck 2", "mixer", Wire(1, "cc", 0x01)
            ),
        ]
    )
    return controls


def _map_wires() -> set[tuple[int, str, int]]:
    wires: set[tuple[int, str, int]] = set()
    for deck in (1, 2):
        ch = deck + 1
        wires.update((ch, "note", ident) for ident in (0x08, 0x09, 0x0A, 0x01, 0x10, 0x0F))
        wires.update((ch, "cc", ident) for ident in range(0x01, 0x0B))
        wires.update((ch + 3, "cc", ident) for ident in range(0x01, 0x05))
        wires.update((ch, "note", ident) for ident in range(0x02, 0x08))
        wires.update((ch, "note", ident) for ident in range(0x0B, 0x0F))
        wires.update((ch, "note", ident) for ident in range(0x24, 0x64))
    wires.update({(1, "cc", 0x01), (1, "cc", 0x02)})
    wires.update((1, "note", ident) for ident in range(0x01, 0x06))
    wires.update({(4, "cc", 0x02), (4, "note", 0x01)})
    return wires


def _wire_set(controls: Iterable[Control]) -> set[tuple[int, str, int]]:
    out: set[tuple[int, str, int]] = set()
    for control in controls:
        for wire in (control.midi, control.shift_midi):
            if wire is not None:
                out.add((wire.ch, wire.kind, wire.id))
        for layer in (control.pad_layers or {}).values():
            wire = layer["midi"]
            if wire is not None:
                out.add((wire["ch"], wire["kind"], wire["id"]))
    return out


def _undrawn_wires(controls: Iterable[Control]) -> dict[tuple[int, str, int], str]:
    drawn = _wire_set(controls)
    reasons = {
        (2, "cc", 0x0A): "deck 1 LOOP encoder press is integrated into the encoder cap; turn is drawn",
        (3, "cc", 0x0A): "deck 2 LOOP encoder press is integrated into the encoder cap; turn is drawn",
        (2, "note", 0x02): "the drawing has no separate FILTER ON target; FX row starts at FX1 ON",
        (3, "note", 0x02): "the drawing has no separate FILTER ON target; FX row starts at FX1 ON",
        (1, "note", 0x01): "BROWSE encoder press is integrated into the central encoder; turn is drawn",
        (4, "note", 0x01): "SHIFT+BROWSE press has no separate physical target in this schematic",
    }
    return {wire: reasons[wire] for wire in sorted(_map_wires() - drawn) if wire in reasons}


def validate_wire_accounting(controls: Iterable[Control] | None = None) -> None:
    rows = list(_controls() if controls is None else controls)
    drawn = _wire_set(rows)
    undrawn = _undrawn_wires(rows)
    if drawn & set(undrawn):
        raise SystemExit("[ERROR] a wire is both drawn and undrawn")
    if drawn | set(undrawn) != _map_wires():
        raise SystemExit("[ERROR] panel wire accounting does not cover the map")
    if any(not reason for reason in undrawn.values()):
        raise SystemExit("[ERROR] every undrawn wire needs a reason")
    owners: dict[tuple[int, str, int], str] = {}
    for control in rows:
        wires = [("midi", control.midi), ("shift_midi", control.shift_midi)]
        wires.extend((f"pad_layers.{mode}.midi", layer["midi"]) for mode, layer in (control.pad_layers or {}).items())
        for field, wire in wires:
            if wire is None:
                continue
            key = (
                (int(wire["ch"]), str(wire["kind"]), int(wire["id"]))
                if isinstance(wire, dict)
                else (wire.ch, wire.kind, wire.id)
            )
            prior = owners.setdefault(key, control.id)
            if prior != control.id:
                raise SystemExit(f"[ERROR] wire {key} belongs to {prior} and {control.id} ({field})")


_CONTROLS = _controls()
UNDRAWN_WIRES = _undrawn_wires(_CONTROLS)


def _round_box(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x, y, w, h = box
    return (round(x * 2) / 2, round(y * 2) / 2, float(max(1, round(w))), float(max(1, round(h))))


def _control_row(control: Control, *, reference: bool = False) -> dict[str, object]:
    row = asdict(control)
    if reference:
        row = {
            key: value
            for key, value in row.items()
            if value is not None
            and key
            not in {
                "fig",
                "type",
                "label",
                "does",
                "section",
                "midi",
                "shift_midi",
                "pad_layer_group",
                "pad_layers",
                "pad_layer_select",
            }
        }
        row["px"] = list(_TRACE_PX[control.id])
        return row
    row = {key: value for key, value in row.items() if value is not None}
    row["midi"] = None if control.midi is None else asdict(control.midi)
    row["shift_midi"] = None if control.shift_midi is None else asdict(control.shift_midi)
    if control.pad_layers is not None:
        row["pad_layers"] = control.pad_layers
    return row


def validate_geometry(controls: Iterable[Control] | None = None) -> None:
    rows = list(_CONTROLS if controls is None else controls)
    ids = [control.id for control in rows]
    if len(ids) != len(set(ids)) or set(ids) != set(_TRACE_PX):
        raise SystemExit("[ERROR] measured trace ids do not match panel controls")
    for control in rows:
        x, y, w, h = _MM_BOXES[control.id]
        if x < 0 or y < 0 or x + w > PANEL_W_MM or y + h > PANEL_D_MM:
            raise SystemExit(f"[ERROR] panel bounds for {control.id}")
        x0, y0, x1, y1 = _TRACE_PX[control.id]
        if not (PLATE_PX["x0"] <= x0 <= x1 <= PLATE_PX["x1"] and PLATE_PX["y0"] <= y0 <= y1 <= PLATE_PX["y1"]):
            raise SystemExit(f"[ERROR] trace bounds for {control.id}")


def build_reference() -> dict[str, object]:
    validate_geometry(_CONTROLS)
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": "Hercules P32 DJ user manual, page 9, product description drawing",
            "source_url": SOURCE_URL,
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "calibration": "published 355 x 238 mm mapped independently to the inclusive plate outline on both axes",
            "method": "300 dpi raster trace of cap, body, pad and fader outlines; deck halves measured separately; callout boxes excluded",
            "deck_trace": {"deck_1": "left-to-right pass", "deck_2": "right-to-left pass"},
            "mode_mapping": (
                "HOT CUE, LOOP, SLICER, SAMPLER follows the four visible selector labels "
                "top-to-bottom on page 9; MIDI MODE1..4 rows do not publish labels"
            ),
            "measurement_passes": ["primary trace", "independent repeat trace"],
            "repeat_pass": {key: list(value) for key, value in _PX_REPEAT.items()},
            "repeat_controls": list(_REPEAT_IDS),
            "repeat_spread_mm": repeat_spread_mm(),
            "issue": "#10931",
            "date": TRACE_DATE,
        },
        "controls": [
            _control_row(control, reference=True)
            | dict(zip(("x", "y", "w", "h"), _mm_from_px(_TRACE_PX[control.id]), strict=True))
            for control in _CONTROLS
        ],
    }


def build() -> dict[str, object]:
    validate_geometry(_CONTROLS)
    validate_wire_accounting(_CONTROLS)
    rows: list[dict[str, object]] = []
    for control in _CONTROLS:
        x, y, w, h = _round_box(_MM_BOXES[control.id])
        updated = Control(
            control.id,
            control.fig,
            control.type,
            control.label,
            control.does,
            x,
            y,
            w,
            h,
            control.section,
            control.midi,
            control.shift_midi,
            control.pad_layer_group,
            control.pad_layers,
            control.pad_layer_select,
        )
        rows.append(_control_row(updated))
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "display_name": "2-deck 32-pad DJ controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": "Hercules P32 DJ user manual, section 3.1: 355 x 238 mm",
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/hercules-p32-dj.ts",
            "positions": "measured trace of the P32 DJ user manual page 9; see panel.reference.json",
        },
        "out_of_scope": [
            "loop encoder turn wire 0x0A is a hint without a second physical hit target",
            "LED outputs, display artwork and connector ports",
            "SHIFT is physically traced but inert because HERCULES_P32_DJ_MAP has no shift modifier binding",
        ],
        "pad_layer_groups": {
            f"d{deck}": {
                "label": f"Deck {deck} pad layer",
                "default_mode": "hot_cue",
                "modes": [
                    {"id": "hot_cue", "label": "HOT CUE"},
                    {"id": "beat_loop", "label": "LOOP"},
                    {"id": "slicer", "label": "SLICER"},
                    {"id": "sampler", "label": "SAMPLER"},
                ],
            }
            for deck in (1, 2)
        },
        "controls": rows,
    }


def _write(path: Path, document: dict[str, object]) -> None:
    path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8", newline="")


if __name__ == "__main__":
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _write(REFERENCE_OUT, build_reference())
    _write(PANEL_OUT, build())
    print(f"[OK] wrote {PANEL_OUT} and {REFERENCE_OUT} ({len(_CONTROLS)} controls, measured: true)")
