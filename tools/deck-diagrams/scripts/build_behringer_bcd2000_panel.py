"""Build the Behringer BCD2000 practice-replica panel pair (ADR-0137, issue #10893).

Traces Fig. 3.1 "The BCD2000's control elements" in the Behringer B-CONTROL DEEJAY BCD2000
user manual (EN) section 3.1, page 8 (rendered at 200 dpi). Wire identities follow
apps/webui/frontend/src/lib/rb/midi/maps/behringer-bcd2000.ts (manual chapter 6 tables).

Run: uv run --locked python tools/deck-diagrams/scripts/build_behringer_bcd2000_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 330.0
PANEL_D_MM = 300.0
DEVICE = "behringer-bcd2000"
DISPLAY_NAME = "2-deck USB DJ controller with audio interface"
MAP_CONST = "BEHRINGER_BCD2000_MAP"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_URL = "https://web.archive.org/web/20140727114021id_/http://www.behringer.com/assets/BCD2000_P0234_M_EN.pdf"
SOURCE_PDF_SHA256 = "76f4c902fb23c294176ac9c38e650dc4cbc2cafcdface7bc031621415588e66f"
SOURCE_IMAGE_SHA256 = "6422a889fb8e436103cc3cde5d6d4da301178ecf194252fd8b6d013f4dad85f6"
IMAGE_PX = (1653, 2339)
# Widest extent of the drawn housing outline (its sides flare); front edge at y1.
PLATE_PX = {"x0": 221, "x1": 1395, "y0": 433, "y1": 1465}
PLATE_W_PX = PLATE_PX["x1"] - PLATE_PX["x0"] + 1
MM_PER_PX_X = round(PANEL_W_MM / PLATE_W_PX, 5)
MM_PER_PX_Y = MM_PER_PX_X
REPEAT_SPREAD_MM = 1.3
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10893"
CH = 1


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


# Absolute inclusive pixel boxes on the 200 dpi page render (x0, y0, x1, y1).
_PX: dict[str, tuple[int, int, int, int]] = {
    # deck A strip
    "d1-search-back": (309, 843, 369, 886),
    "d1-search-fwd": (309, 899, 369, 942),
    "ch1-eq-low": (380, 840, 480, 940),
    "ch1-eq-mid": (488, 840, 588, 940),
    "ch1-eq-high": (596, 840, 696, 940),
    "ch1-trim": (705, 840, 805, 940),
    "ch1-eq-low-cut": (399, 954, 460, 995),
    "ch1-eq-mid-cut": (507, 954, 568, 995),
    "ch1-eq-high-cut": (614, 954, 676, 995),
    "d1-pitch": (309, 955, 371, 1217),
    "d1-jog": (383, 1019, 602, 1237),
    "d1-back-to-top": (722, 975, 787, 1017),
    "d1-loop-in": (722, 1031, 787, 1074),
    "d1-loop-out": (722, 1087, 787, 1130),
    "d1-sync-toggle": (722, 1143, 787, 1186),
    "d1-scratch": (722, 1199, 787, 1242),
    "ch1-fader": (614, 1023, 678, 1286),
    "d1-tempo-nudge-minus": (310, 1234, 370, 1276),
    "d1-tempo-nudge-plus": (310, 1292, 370, 1335),
    "d1-cue": (397, 1272, 481, 1335),
    "d1-play-toggle": (505, 1272, 588, 1335),
    # deck B strip
    "ch2-trim": (810, 840, 910, 940),
    "ch2-eq-low": (918, 840, 1018, 940),
    "ch2-eq-mid": (1027, 840, 1127, 940),
    "ch2-eq-high": (1135, 840, 1235, 940),
    "ch2-eq-low-cut": (940, 954, 1000, 995),
    "ch2-eq-mid-cut": (1048, 954, 1108, 995),
    "ch2-eq-high-cut": (1156, 954, 1216, 995),
    "d2-search-back": (1248, 842, 1310, 885),
    "d2-search-fwd": (1248, 898, 1310, 942),
    "d2-back-to-top": (829, 975, 894, 1017),
    "d2-loop-in": (829, 1031, 894, 1074),
    "d2-loop-out": (829, 1087, 894, 1130),
    "d2-sync-toggle": (829, 1143, 894, 1186),
    "d2-scratch": (829, 1199, 894, 1242),
    "ch2-fader": (937, 1023, 1003, 1286),
    "d2-jog": (1014, 1019, 1233, 1237),
    "d2-pitch": (1247, 955, 1309, 1217),
    "d2-tempo-nudge-minus": (1247, 1234, 1308, 1276),
    "d2-tempo-nudge-plus": (1247, 1292, 1308, 1335),
    "d2-cue": (1028, 1272, 1112, 1335),
    "d2-play-toggle": (1135, 1272, 1220, 1335),
    # mixer centre
    "crossfader": (704, 1281, 910, 1344),
    # top panel: mic, FX and output sections
    "talkover": (470, 643, 533, 690),
    "on-air": (470, 737, 533, 783),
    "fx-value-a": (597, 498, 693, 594),
    "fx-value-b": (706, 498, 802, 594),
    "fx-value-c": (813, 498, 909, 594),
    "fx-value-d": (921, 498, 1017, 594),
    "fx-button-a": (614, 606, 676, 649),
    "fx-button-b": (723, 606, 785, 649),
    "fx-button-c": (830, 606, 894, 649),
    "fx-button-d": (938, 606, 1001, 649),
    "analog-input-a": (722, 712, 785, 755),
    "analog-input-b": (830, 712, 894, 755),
    "phones-split": (1084, 521, 1145, 565),
    "phones-mix": (1207, 647, 1310, 750),
}

# Second independent trace: 4x zoom crops read with a 5 px grid.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "d1-jog": (383, 1020, 602, 1236),
    "d1-play-toggle": (506, 1274, 587, 1337),
    "d1-back-to-top": (724, 975, 787, 1017),
    "fx-value-a": (595, 496, 696, 591),
    "talkover": (470, 642, 532, 689),
    "phones-mix": (1212, 648, 1314, 749),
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
        (ax, ay), (bx, by) = _centre(_PX[cid]), _centre(px2)
        worst = max(worst, ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
    return round(worst, 1)


def _at(cid: str) -> tuple[float, float, float, float]:
    try:
        return _mm_box(_PX[cid])
    except KeyError as e:
        raise SystemExit(f"[ERROR] missing _PX entry for {cid!r}") from e


# Row: (id, fig, type, label, does, section, wire kind, wire id)
_Row = tuple[str, str, str, str, str, str, str, int]


def _deck_rows(deck: int) -> list[_Row]:
    p, ch, side = f"d{deck}", f"ch{deck}", "A" if deck == 1 else "B"
    w = {
        1: {
            "search_back": 0,
            "search_fwd": 1,
            "bend_minus": 2,
            "bend_plus": 3,
            "low_cut": 12,
            "mid_cut": 13,
            "high_cut": 14,
            "back_to_top": 4,
            "loop_in": 15,
            "loop_out": 5,
            "sync": 16,
            "scratch": 17,
            "cue": 18,
            "play": 19,
            "low": 3,
            "mid": 4,
            "high": 5,
            "gain": 6,
            "jog": 19,
            "pitch": 11,
            "volume": 0,
        },
        2: {
            "search_back": 6,
            "search_fwd": 7,
            "bend_minus": 8,
            "bend_plus": 9,
            "low_cut": 20,
            "mid_cut": 21,
            "high_cut": 22,
            "back_to_top": 10,
            "loop_in": 23,
            "loop_out": 11,
            "sync": 24,
            "scratch": 25,
            "cue": 26,
            "play": 27,
            "low": 7,
            "mid": 8,
            "high": 9,
            "gain": 10,
            "jog": 18,
            "pitch": 12,
            "volume": 2,
        },
    }[deck]
    return [
        (f"{p}-play-toggle", "25", "button", "PLAY/PAUSE", f"Start or pause deck {side}", "deck", "note", w["play"]),
        (f"{p}-cue", "24", "button", "CUE", f"Set or jump to the cue point on deck {side}", "deck", "note", w["cue"]),
        (
            f"{p}-sync-toggle",
            "21",
            "button",
            "SYNC SLAVE",
            f"Match deck {side} tempo to the other deck",
            "deck",
            "note",
            w["sync"],
        ),
        (
            f"{p}-loop-in",
            "19",
            "button",
            "LOOP IN/END",
            f"Set the loop start, then its end, on deck {side}",
            "deck",
            "note",
            w["loop_in"],
        ),
        (f"{p}-loop-out", "20", "button", "LOOP OUT", f"Leave the loop on deck {side}", "deck", "note", w["loop_out"]),
        (
            f"{p}-back-to-top",
            "18",
            "button",
            "BACK TO TOP",
            f"Return deck {side} to the start of the track (hint)",
            "deck",
            "note",
            w["back_to_top"],
        ),
        (
            f"{p}-scratch",
            "22",
            "button",
            "SCRATCH",
            f"Let the wheel scratch during playback on deck {side} (hint)",
            "deck",
            "note",
            w["scratch"],
        ),
        (
            f"{p}-search-back",
            "28",
            "button",
            "SEARCH <<",
            f"Search backward in the track on deck {side} (hint)",
            "deck",
            "note",
            w["search_back"],
        ),
        (
            f"{p}-search-fwd",
            "28",
            "button",
            "SEARCH >>",
            f"Search forward in the track on deck {side} (hint)",
            "deck",
            "note",
            w["search_fwd"],
        ),
        (
            f"{p}-tempo-nudge-minus",
            "26",
            "button",
            "BEND -",
            f"Momentary tempo decrease on deck {side}",
            "deck",
            "note",
            w["bend_minus"],
        ),
        (
            f"{p}-tempo-nudge-plus",
            "26",
            "button",
            "BEND +",
            f"Momentary tempo increase on deck {side}",
            "deck",
            "note",
            w["bend_plus"],
        ),
        (
            f"{p}-jog",
            "29",
            "jog",
            "PITCH BEND/CUE SEARCH",
            f"Bend tempo while playing or search while paused on deck {side}",
            "deck",
            "cc",
            w["jog"],
        ),
        (f"{p}-pitch", "27", "fader", "PITCH", f"Tempo fader for deck {side}", "deck", "cc", w["pitch"]),
        (f"{ch}-fader", "23", "fader", f"VOLUME {side}", f"Channel volume for deck {side}", "mixer", "cc", w["volume"]),
        (f"{ch}-trim", "16", "knob", f"GAIN {side}", f"Input gain for deck {side}", "mixer", "cc", w["gain"]),
        (f"{ch}-eq-high", "17", "knob", f"HIGH {side}", f"High EQ for deck {side}", "mixer", "cc", w["high"]),
        (f"{ch}-eq-mid", "17", "knob", f"MID {side}", f"Mid EQ for deck {side}", "mixer", "cc", w["mid"]),
        (f"{ch}-eq-low", "17", "knob", f"LOW {side}", f"Low EQ for deck {side}", "mixer", "cc", w["low"]),
        (
            f"{ch}-eq-high-cut",
            "17",
            "button",
            f"HIGH CUT {side}",
            f"Kill the highs on deck {side} (hint)",
            "mixer",
            "note",
            w["high_cut"],
        ),
        (
            f"{ch}-eq-mid-cut",
            "17",
            "button",
            f"MID CUT {side}",
            f"Kill the mids on deck {side} (hint)",
            "mixer",
            "note",
            w["mid_cut"],
        ),
        (
            f"{ch}-eq-low-cut",
            "17",
            "button",
            f"LOW CUT {side}",
            f"Kill the lows on deck {side} (hint)",
            "mixer",
            "note",
            w["low_cut"],
        ),
    ]


_GLOBAL_ROWS: list[_Row] = [
    ("crossfader", "15", "crossfader", "CROSSFADER", "Blend deck A and deck B", "mixer", "cc", 1),
    ("phones-mix", "11", "knob", "PFL MIX", "Headphone blend between deck A and deck B", "mixer", "cc", 17),
    ("phones-split", "12", "button", "PHONES SPLIT", "Deck A left ear, deck B right ear (hint)", "mixer", "note", 28),
    ("talkover", "4", "button", "TALKOVER", "Duck the master under the microphone (hint)", "mixer", "note", 29),
    ("on-air", "5", "button", "ON AIR", "Route the microphone to the master (hint)", "mixer", "note", 30),
    (
        "analog-input-a",
        "8",
        "button",
        "ANALOG INPUT A",
        "Play the phono or mic input on deck A (hint)",
        "mixer",
        "note",
        35,
    ),
    ("analog-input-b", "8", "button", "ANALOG INPUT B", "Play the line input on deck B (hint)", "mixer", "note", 36),
    ("fx-value-a", "6", "knob", "FX VALUE A", "Effect parameter A (hint)", "effect", "cc", 13),
    ("fx-value-b", "6", "knob", "FX VALUE B", "Effect parameter B (hint)", "effect", "cc", 14),
    ("fx-value-c", "6", "knob", "FX VALUE C", "Effect parameter C (hint)", "effect", "cc", 15),
    ("fx-value-d", "6", "knob", "FX VALUE D", "Effect parameter D (hint)", "effect", "cc", 16),
    ("fx-button-a", "7", "button", "FX A", "Effect switch A (hint)", "effect", "note", 31),
    ("fx-button-b", "7", "button", "FX B", "Effect switch B (hint)", "effect", "note", 32),
    ("fx-button-c", "7", "button", "FX C", "Effect switch C (hint)", "effect", "note", 33),
    ("fx-button-d", "7", "button", "FX D", "Effect switch D (hint)", "effect", "note", 34),
]


def _controls() -> list[Control]:
    controls: list[Control] = []
    for cid, fig, typ, label, does, section, kind, num in [*_deck_rows(1), *_deck_rows(2), *_GLOBAL_ROWS]:
        x, y, w, h = _at(cid)
        controls.append(Control(cid, fig, typ, label, does, x, y, w, h, section, Wire(CH, kind, num)))
    known = {c.id for c in controls}
    missing = sorted(known - set(_PX))
    extra = sorted(set(_PX) - known)
    if missing or extra:
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing} extra={extra}")
    if len(known) != len(controls):
        raise SystemExit("[ERROR] duplicate control ids")
    return controls


def _snap_half(v: float) -> float:
    return round(v * 2) / 2


def _aligned_groups(values: dict[str, float], tol_mm: float = 1.5) -> dict[str, float]:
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
    spread = repeat_spread_mm()
    if spread != REPEAT_SPREAD_MM:
        raise SystemExit(f"[ERROR] REPEAT_SPREAD_MM {REPEAT_SPREAD_MM} but traces give {spread}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": (
                "Behringer B-CONTROL DEEJAY BCD2000 user manual (EN) section 3.1 Control surface, Fig. 3.1, page 8"
            ),
            "source_url": SOURCE_URL,
            "source_pdf_sha256": SOURCE_PDF_SHA256,
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "provenance": "Behringer BCD2000_P0234_M_EN.pdf, behringer.com asset via web.archive.org",
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Manual trace on 200 dpi page render with 10 px grid zoom crops; housing width from "
                "the widest outline row. Knob: outer ring. Button: outer body. Jog: outer platter "
                "ring. Fader: slot travel with cap."
            ),
            "repeat_spread_mm": spread,
            "repeat_controls": sorted(_PX_REPEAT),
            "repeat_pass": ["primary trace", "second independent 4x zoom trace"],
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
            raise SystemExit(f"[ERROR] {c.id} outside panel: {(c.x, c.y, c.w, c.h)}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "display_name": DISPLAY_NAME,
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": (
                "Behringer B-CONTROL DEEJAY BCD2000 user manual (EN) chapter 8 Specifications, "
                "Dimensions/Weight: (W x H x D) 330 mm x 100 mm x 300 mm"
            ),
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/behringer-bcd2000.ts",
            "positions": (
                "measured trace of manual section 3.1 Fig. 3.1; "
                f"reference: tools/deck-diagrams/devices/{DEVICE}/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "MIC LEVEL, MIC EQ HIGH/LOW, MASTER and PHONES knobs: analog controls with no chapter 6 MIDI wire",
            "CLIP and POWER ON LEDs",
            "front headphone jack and rear panel connectors",
        ],
        "controls": [asdict(c) for c in controls],
    }


if __name__ == "__main__":
    reference = build_reference()
    REFERENCE_OUT.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")
    doc = build()
    PANEL_OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    n = len(doc["controls"])  # type: ignore[arg-type]
    print(f"[OK] wrote {REFERENCE_OUT.name} and {PANEL_OUT.name} ({n} controls)")
