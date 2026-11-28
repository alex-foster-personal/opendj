"""Build the Hercules DJ Console Mk2 practice-replica panel pair (ADR-0137, issue #10919).

Traces the top-face figure in the Hercules DJ Console Mk2 Operation Manual section 4.3
(page 5/24, 746 x 1032 page render from the manualshelf mirror; the original PDF is no
longer served). Wire identities follow
apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-console-mk2.ts.

Run: uv run --locked python tools/deck-diagrams/scripts/build_hercules_dj_console_mk2_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 235.0
PANEL_D_MM = 200.0
DEVICE = "hercules-dj-console-mk2"
MAP_CONST = "HERCULES_DJ_CONSOLE_MK2_MAP"
OUT_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE
PANEL_OUT = OUT_DIR / "panel.json"
REFERENCE_OUT = OUT_DIR / "panel.reference.json"

SOURCE_IMAGE_SHA256 = "bc976ded67358196ec80c5cf201f64c3128e7efcc347bdcc8198e96499308c75"
IMAGE_PX = (746, 1032)
PLATE_PX = {"x0": 59, "x1": 589, "y0": 223, "y1": 635}
PLATE_W_PX = PLATE_PX["x1"] - PLATE_PX["x0"] + 1
MM_PER_PX_X = round(PANEL_W_MM / PLATE_W_PX, 5)
MM_PER_PX_Y = MM_PER_PX_X
REPEAT_SPREAD_MM = 1.0
TRACE_DATE = "Tue 24 Nov 2026"
TRACE_ISSUE = "#10919"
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


# Absolute inclusive pixel boxes on the 746 x 1032 page render. Deck 2 is traced on its own:
# the drawing is near-symmetric about x = 324 but drifts by up to 4 px.
_PX: dict[str, tuple[int, int, int, int]] = {
    "ch1-eq-high": (82, 253, 117, 288),
    "ch1-eq-mid": (82, 324, 117, 358),
    "ch1-eq-low": (82, 394, 117, 430),
    "d1-pitch": (139, 253, 175, 288),
    "d1-source": (144, 317, 168, 342),
    "d1-tempo-nudge-minus": (133, 390, 155, 432),
    "d1-tempo-nudge-plus": (156, 390, 177, 432),
    "ch1-fader": (206, 281, 219, 426),
    "d1-fx-3": (205, 248, 230, 273),
    "d1-fx-2": (235, 248, 260, 273),
    "d1-fx-1": (265, 257, 290, 283),
    "d1-fx-select": (293, 275, 315, 300),
    "d1-master-tempo": (244, 340, 266, 365),
    "d1-mouse": (259, 383, 313, 429),
    "d1-prev": (72, 452, 99, 475),
    "d1-next": (100, 452, 127, 475),
    "d1-cue": (82, 498, 122, 563),
    "d1-play-toggle": (93, 556, 152, 617),
    "d1-jog": (137, 447, 282, 591),
    "d1-sync-toggle": (277, 446, 306, 476),
    "ch2-eq-high": (528, 254, 563, 289),
    "ch2-eq-mid": (528, 324, 563, 359),
    "ch2-eq-low": (528, 395, 563, 430),
    "d2-pitch": (471, 254, 507, 289),
    "d2-source": (477, 317, 502, 342),
    "d2-tempo-nudge-minus": (468, 391, 490, 433),
    "d2-tempo-nudge-plus": (491, 391, 512, 433),
    "ch2-fader": (427, 281, 440, 425),
    "d2-fx-1": (355, 254, 380, 279),
    "d2-fx-2": (385, 251, 410, 276),
    "d2-fx-3": (415, 251, 440, 276),
    "d2-fx-select": (331, 274, 353, 299),
    "d2-master-tempo": (378, 341, 401, 365),
    "d2-mouse": (332, 383, 387, 429),
    "d2-prev": (518, 452, 546, 474),
    "d2-next": (547, 452, 574, 474),
    "d2-cue": (523, 498, 563, 563),
    "d2-play-toggle": (494, 557, 552, 618),
    "d2-jog": (363, 447, 507, 591),
    "d2-sync-toggle": (339, 446, 369, 476),
    "ministick": (285, 316, 359, 389),
    "crossfader": (250, 597, 395, 613),
    # Front-face Headphones Selection rotary (manual section 4.4), placed on the front edge
    # strip below the crossfader for teaching; one box per detent.
    "ch1-ch-cue": (262, 619, 285, 631),
    "ch2-ch-cue": (294, 619, 317, 631),
    "phones-mix": (330, 619, 353, 631),
    "phones-split": (362, 619, 385, 631),
}

# Second independent pass on a 2x crop with a 10 px grid.
_PX_REPEAT: dict[str, tuple[int, int, int, int]] = {
    "ch1-eq-high": (81, 254, 117, 289),
    "d1-jog": (138, 445, 283, 590),
    "d1-play-toggle": (92, 555, 152, 617),
    "crossfader": (250, 598, 395, 612),
    "d2-jog": (364, 445, 509, 590),
    "ch2-eq-high": (529, 254, 565, 289),
    "ministick": (285, 315, 359, 390),
    "d1-prev": (72, 452, 99, 474),
    "d2-sync-toggle": (340, 445, 370, 476),
    "d1-mouse": (258, 381, 312, 427),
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


def _control(cid: str, fig: str, typ: str, label: str, does: str, section: str, wire_id: int) -> Control:
    x, y, w, h = _at(cid)
    return Control(cid, fig, typ, label, does, x, y, w, h, section, Wire(CH, "cc", wire_id), None)


def _deck(deck: int) -> list[Control]:
    p = f"d{deck}"
    one = deck == 1
    rows: list[tuple[str, str, str, str, str, str, int]] = [
        (
            f"{p}-play-toggle",
            "12",
            "button",
            "PLAY/PAUSE",
            f"Start or pause deck {deck}",
            "deck",
            0x08 if one else 0x02,
        ),
        (
            f"{p}-cue",
            "12",
            "button",
            "CUE",
            f"Set or play from the cue point on deck {deck}",
            "deck",
            0x09 if one else 0x03,
        ),
        (
            f"{p}-sync-toggle",
            "11",
            "button",
            "AUTO BEAT",
            f"Auto-synchronise deck {deck} with the other deck",
            "deck",
            0x0A if one else 0x04,
        ),
        (
            f"{p}-tempo-nudge-minus",
            "7",
            "button",
            "PITCH BEND -",
            f"Momentary slow-down on deck {deck}",
            "deck",
            0x14 if one else 0x18,
        ),
        (
            f"{p}-tempo-nudge-plus",
            "7",
            "button",
            "PITCH BEND +",
            f"Momentary speed-up on deck {deck}",
            "deck",
            0x13 if one else 0x17,
        ),
        (f"{p}-jog", "9", "jog", "JOG", f"Scratch or nudge deck {deck}", "deck", 0x36 if one else 0x37),
        (
            f"{p}-pitch",
            "2",
            "knob",
            "PITCH",
            f"Relative pitch knob on deck {deck} (hint only in map)",
            "deck",
            0x34 if one else 0x35,
        ),
        (
            f"{p}-master-tempo",
            "2",
            "button",
            "MASTER TEMPO",
            f"Keep key while changing speed on deck {deck} (hint)",
            "deck",
            0x16 if one else 0x1A,
        ),
        (
            f"{p}-source",
            "6",
            "button",
            "AUDIO SOURCE",
            f"Toggle computer vs line input on deck {deck} (hint)",
            "deck",
            0x1D if one else 0x1E,
        ),
        (
            f"{p}-prev",
            "8",
            "button",
            "TRACK PREV",
            f"Previous track or rewind on deck {deck} (hint)",
            "browse",
            0x0B if one else 0x05,
        ),
        (
            f"{p}-next",
            "8",
            "button",
            "TRACK NEXT",
            f"Next track or fast forward on deck {deck} (hint)",
            "browse",
            0x0C if one else 0x06,
        ),
        (
            f"{p}-mouse",
            "4",
            "button",
            "MOUSE",
            f"Ministick mouse button for deck {deck} side (hint)",
            "browse",
            0x1B if one else 0x1C,
        ),
        (
            f"{p}-fx-select",
            "3",
            "button",
            "FX / CUE / LOOP",
            f"Cycle the Fx, Cue and Loop modes of deck {deck} (hint)",
            "effect",
            0x07 if one else 0x01,
        ),
        (
            f"{p}-fx-1",
            "3",
            "button",
            "1",
            f"Effect, cue or loop slot 1 on deck {deck} (hint)",
            "effect",
            0x0F if one else 0x10,
        ),
        (
            f"{p}-fx-2",
            "3",
            "button",
            "2",
            f"Effect, cue or loop slot 2 on deck {deck} (hint)",
            "effect",
            0x0E if one else 0x11,
        ),
        (
            f"{p}-fx-3",
            "3",
            "button",
            "3",
            f"Effect, cue or loop slot 3 on deck {deck} (hint)",
            "effect",
            0x0D if one else 0x12,
        ),
    ]
    return [_control(*row) for row in rows]


def _mixer() -> list[Control]:
    rows: list[tuple[str, str, str, str, str, str, int]] = [
        ("ch1-fader", "2", "fader", "VOLUME A", "Channel volume deck 1", "mixer", 0x32),
        ("ch2-fader", "2", "fader", "VOLUME B", "Channel volume deck 2", "mixer", 0x33),
        ("ch1-eq-high", "1", "knob", "TREBLE A", "High EQ deck 1", "mixer", 0x30),
        ("ch1-eq-mid", "1", "knob", "MEDIUM A", "Mid EQ deck 1", "mixer", 0x2F),
        ("ch1-eq-low", "1", "knob", "BASS A", "Low EQ deck 1", "mixer", 0x2E),
        ("ch2-eq-high", "1", "knob", "TREBLE B", "High EQ deck 2", "mixer", 0x2D),
        ("ch2-eq-mid", "1", "knob", "MEDIUM B", "Mid EQ deck 2", "mixer", 0x2C),
        ("ch2-eq-low", "1", "knob", "BASS B", "Low EQ deck 2", "mixer", 0x2B),
        ("crossfader", "10", "crossfader", "CROSSFADER", "Blend deck A and deck B", "mixer", 0x31),
        ("ch1-ch-cue", "front", "button", "PHONES DECK A", "Headphones hear deck A (front selector)", "mixer", 0x21),
        ("ch2-ch-cue", "front", "button", "PHONES DECK B", "Headphones hear deck B (front selector)", "mixer", 0x22),
        (
            "phones-mix",
            "front",
            "button",
            "PHONES MIX",
            "Headphones hear the mix (front selector, hint)",
            "mixer",
            0x24,
        ),
        (
            "phones-split",
            "front",
            "button",
            "PHONES SPLIT",
            "Headphones split cue and mix (front selector, hint)",
            "mixer",
            0x23,
        ),
        ("ministick", "4", "knob", "MINISTICK", "Mouse emulation or track selection, X axis (hint)", "browse", 0x28),
    ]
    return [_control(*row) for row in rows]


def _snap_half(v: float) -> float:
    return round(v * 2) / 2


def _aligned_groups(values: dict[str, float], tol_mm: float = 1.0) -> dict[str, float]:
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
    controls = [*_deck(1), *_deck(2), *_mixer()]
    known = {c.id for c in controls}
    missing = sorted(known - set(_PX))
    extra = sorted(set(_PX) - known)
    if missing or extra:
        raise SystemExit(f"[ERROR] _PX mismatch: missing={missing} extra={extra}")
    dupes = sorted({c.id for c in controls if [x.id for x in controls].count(c.id) > 1})
    if dupes:
        raise SystemExit(f"[ERROR] duplicate ids: {dupes}")
    return controls


def build_reference() -> dict[str, object]:
    spread = repeat_spread_mm()
    if spread != REPEAT_SPREAD_MM:
        raise SystemExit(f"[ERROR] REPEAT_SPREAD_MM {REPEAT_SPREAD_MM} but traces give {spread}")
    raw = _controls()
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE,
        "units": "mm",
        "measured": True,
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "trace": {
            "source": "Hercules DJ Console Mk2 Operation Manual section 4.3 The top face, page 5/24",
            "source_pdf_sha256": None,
            "source_pdf_note": "original manufacturer PDF no longer served; traced from the mirror page render",
            "source_image_sha256": SOURCE_IMAGE_SHA256,
            "provenance": (
                "Hercules DJ Console MK2 Operation Manual (ENG), manualshelf.com mirror operation-manual-english page 5"
            ),
            "image_px": list(IMAGE_PX),
            "panel_px": dict(PLATE_PX),
            "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
            "method": (
                "Manual trace on a 3x crop with a 10 px grid, edges spot-checked by pixel scan. "
                "Knob: outer ring. Button: outer body. Jog: platter ring. Fader slot: travel with end caps. "
                "Front-face headphone selector detents placed on the front edge strip."
            ),
            "repeat_spread_mm": spread,
            "repeat_controls": sorted(_PX_REPEAT),
            "repeat_pass": ["primary 3x crop trace", "second independent 2x crop trace"],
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
            for c in raw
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
        "display_name": "2-channel computer DJ console",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": (
                "Hercules DJ Console Mk2 product sheet, Technical specifications: "
                "Portable DJ Mixer 235x200x65mm; top face per Operation Manual section 4.3"
            ),
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-console-mk2.ts",
            "positions": (
                "measured trace of manual section 4.3 top face; "
                f"reference: tools/deck-diagrams/devices/{DEVICE}/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "Fx, Cue and Loop mode LEDs and the audio source LED (item 5, output only)",
            "Ministick Y axis (hint 0x39) shares the ministick body; the panel wires the X axis",
            "Headphones Selection is a front-face rotary; its four detents sit on the front edge for teaching",
            "Microphone talkover, headphone volume and rear jacks have no section 7 MIDI wire",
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
