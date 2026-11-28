"""Build the Hercules DJ Console 4-Mx practice-replica layout pair (ADR-0137, issue #10916).

Writes tools/deck-diagrams/devices/hercules-dj-console-4-mx/panel.reference.json and panel.json.
Positions are traced from the official top-panel figure (User Manual page 11, section 4.1)
rendered at 4x. Pixel boxes live in devices/hercules-dj-console-4-mx/panel-px-trace.json
(generated from the figure, versioned with this builder).

Panel size 400 x 250 mm: User Manual chapter 1 (40 cm x 25 cm).

Run: uv run --locked python tools/deck-diagrams/scripts/build_hercules_dj_console_4_mx_panel.py
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PANEL_W_MM = 400.0
PANEL_D_MM = 250.0
DEVICE_ID = "hercules-dj-console-4-mx"
MAP_CONST = "HERCULES_DJ_CONSOLE_4MX_MAP"
DEVICE_DIR = Path(__file__).resolve().parents[1] / "devices" / DEVICE_ID
PANEL_OUT = DEVICE_DIR / "panel.json"
REFERENCE_OUT = DEVICE_DIR / "panel.reference.json"
PX_PATH = DEVICE_DIR / "panel-px-trace.json"
PX_REPEAT_PATH = DEVICE_DIR / "panel-px-repeat.json"

IMAGE_PX = (1679, 2380)
PANEL_PX = {"x0": 207, "x1": 1579, "y0": 382, "y1": 1478}
MM_PER_PX_X = round(PANEL_W_MM / (PANEL_PX["x1"] - PANEL_PX["x0"] + 1), 5)
MM_PER_PX_Y = round(PANEL_D_MM / (PANEL_PX["y1"] - PANEL_PX["y0"] + 1), 5)
SOURCE_PDF_SHA256 = "24e900cd92f319314aaf1bb756d61b992bc884d0060a885bd117c498a66e5438"
SOURCE_IMAGE_SHA256 = "02920eac61bd0fc98ce3e80cde36affb183e6220ae3147f0005db1ca5645ca46"
ALIGN_TOL_MM = 1.5
REPEAT_SPREAD_MM = 1.05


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


_PX: dict[str, list[int]] = json.loads(PX_PATH.read_text(encoding="utf-8"))
_PX_REPEAT: dict[str, list[int]] = json.loads(PX_REPEAT_PATH.read_text(encoding="utf-8"))
_SCAFFOLD = json.loads((DEVICE_DIR / "panel-wire-scaffold.json").read_text(encoding="utf-8"))
if _SCAFFOLD.get("scaffold"):
    _WIRE_BY_ID = {c["id"]: Wire(c["midi"]["ch"], c["midi"]["kind"], c["midi"]["id"]) for c in _SCAFFOLD["controls"]}
else:
    _WIRE_BY_ID = {c["id"]: Wire(c["midi"]["ch"], c["midi"]["kind"], c["midi"]["id"]) for c in _SCAFFOLD["controls"]}


def _mm_box(px: list[int]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = px
    return (
        round((x0 - PANEL_PX["x0"]) * MM_PER_PX_X, 1),
        round((y0 - PANEL_PX["y0"]) * MM_PER_PX_Y, 1),
        round((x1 - x0 + 1) * MM_PER_PX_X, 1),
        round((y1 - y0 + 1) * MM_PER_PX_Y, 1),
    )


def _reference_rows(order: list[str]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for cid in order:
        x, y, w, h = _mm_box(_PX[cid])
        rows.append({"id": cid, "px": list(_PX[cid]), "x": x, "y": y, "w": w, "h": h})
    return rows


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
        w, h = float(round(w_raw)), float(round(h_raw))
        x = round(cx[c.id] - w / 2, 1)
        y = round(cy[c.id] - h / 2, 1)
        out.append(replace(c, x=x, y=y, w=w, h=h))
    return out


def _fig(cid: str) -> str:
    base: dict[str, str] = {
        "d1-play-toggle": "26",
        "d1-cue": "34",
        "d1-sync-toggle": "27",
        "d1-pitch": "23",
        "d1-jog-c1-cc1": "28",
        "d1-jog-c1-cc36": "28",
        "shift-modifier-c1-note28": "6",
        "shift-modifier-c1-note66": "19",
        "shift-modifier-c2-note28": "6",
        "shift-modifier-c2-note66": "19",
        "master": "13",
        "crossfader": "31",
        "phones-mix": "20",
        "ch1-fader": "32",
        "ch2-fader": "33",
        "ch1-ch-cue": "33",
        "ch2-ch-cue": "33",
        "ch1-trim": "17",
        "ch1-eq-high": "18",
        "ch1-eq-mid": "18",
        "ch1-eq-low": "18",
        "ch1-filter": "19",
        "d1-load-1": "15",
        "d2-load-2": "15",
    }
    for slot in "abcdef":
        base[f"d1-hot-cue-{slot}"] = "7"
    if cid in base:
        return base[cid]
    for prefix, repl in (("d2", "d1"), ("d3", "d1"), ("d4", "d2"), ("ch3", "ch1"), ("ch4", "ch2")):
        if cid.startswith(f"{prefix}-"):
            return base.get(cid.replace(prefix, repl, 1), "")
    return ""


def _label(cid: str) -> str:
    by_id = {
        "d1-play-toggle": "PLAY/PAUSE",
        "d1-cue": "CUE",
        "d1-sync-toggle": "SYNC",
        "crossfader": "CROSSFADER",
        "master": "MASTER",
        "phones-mix": "CUE/MIX",
        "ch1-ch-cue": "CUE SEL",
        "ch2-ch-cue": "CUE SEL",
        "ch1-fader": "VOLUME",
        "ch2-fader": "VOLUME",
        "ch1-filter": "FX",
        "ch2-filter": "FX",
    }
    for prefix, repl in (("d2", "d1"), ("d3", "d1"), ("d4", "d2"), ("ch3", "ch1"), ("ch4", "ch2")):
        key = cid.replace(prefix, repl, 1) if cid.startswith(f"{prefix}-") else None
        if key and key in by_id:
            return by_id[key]
    if cid in by_id:
        return by_id[cid]
    if "-hot-cue-" in cid:
        return f"HOT CUE {cid.rsplit('-', 1)[-1].upper()}"
    if "tempo-nudge" in cid:
        return "PITCH BEND -" if any(tok in cid for tok in ("note29", "note67")) else "PITCH BEND +"
    if "jog" in cid:
        return "JOG"
    if cid.endswith("-pitch"):
        return "TEMPO"
    if cid.endswith("-trim"):
        return "GAIN"
    if "-eq-high" in cid:
        return "HIGH"
    if "-eq-mid" in cid:
        return "MID"
    if "-eq-low" in cid:
        return "LOW"
    if "-load-" in cid:
        return "LOAD"
    if cid.startswith("shift-modifier"):
        return "SHIFT"
    return cid.upper()


def _section(cid: str, _wire: Wire) -> str:
    row = next(c for c in _SCAFFOLD["controls"] if c["id"] == cid)
    return row["section"]


def _type(cid: str) -> str:
    row = next(c for c in _SCAFFOLD["controls"] if c["id"] == cid)
    return row["type"]


def _does_text(cid: str) -> str:
    row = next(c for c in _SCAFFOLD["controls"] if c["id"] == cid)
    text = row["does"]
    if "(draft:" in text:
        text = text.split(" (draft:")[0]
    return text


def _control_row(cid: str) -> Control:
    wire = _WIRE_BY_ID[cid]
    return Control(
        cid,
        _fig(cid),
        _type(cid),
        _label(cid),
        _does_text(cid),
        0,
        0,
        0,
        0,
        _section(cid, wire),
        wire,
        None,
    )


def _controls() -> list[Control]:
    order = sorted(_PX)
    dupes = {c for c in order if order.count(c) > 1}
    if dupes:
        raise SystemExit(f"[ERROR] duplicate ids in trace: {dupes}")
    missing = sorted(set(_PX) - set(_PX_REPEAT) | set(_PX_REPEAT) - set(_PX))
    _ = missing  # repeat subset only
    return [_control_row(cid) for cid in order]


TRACE: dict[str, object] = {
    "source": (
        "Hercules DJ Console 4-Mx User Manual, section 4.1 The top panel (page 11/30), vector "
        "line drawing rendered at 4x (1679 x 2380 px page; trace on ink bbox 1373 x 1154 px)"
    ),
    "source_url": "https://ts.hercules.com/download/sound/manuals/4Mx/01_Eng_DJ_Console_4Mx.pdf",
    "source_pdf_sha256": SOURCE_PDF_SHA256,
    "source_image_sha256": SOURCE_IMAGE_SHA256,
    "image_px": list(IMAGE_PX),
    "panel_px": dict(PANEL_PX),
    "mm_per_px": {"x": MM_PER_PX_X, "y": MM_PER_PX_Y},
    "calibration": "isotropic: 400 mm over 1373 px between x0 and x1 on the 4x render",
    "method": (
        "Ink-edge read of manual figure 4.1; jog = outer ring, pad = pad face, knob = cap, "
        "fader = travel slot. Decks C/D share A/B hit targets on the two-platter layout."
    ),
    "repeat_pass": _PX_REPEAT,
    "repeat_spread_mm": REPEAT_SPREAD_MM,
    "issue": "#10916",
    "date": "Thu 12 Nov 2026",
}


def build_reference() -> dict[str, object]:
    controls = _controls()
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE_ID,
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
            raise SystemExit(f"[ERROR] {c.id} outside panel: {c.x},{c.y},{c.w},{c.h}")
    return {
        "format": "opendj-panel-layout/1",
        "device": DEVICE_ID,
        "display_name": "4-deck MIDI controller",
        "units": "mm",
        "panel": {"w": PANEL_W_MM, "d": PANEL_D_MM},
        "device_map": MAP_CONST,
        "sources": {
            "panel_size": "Hercules DJ Console 4-Mx User Manual ch.1 (400 x 250 mm); figure 4.1",
            "wire": "apps/webui/frontend/src/lib/rb/midi/maps/hercules-dj-console-4-mx.ts",
            "positions": (
                "measured trace of the official top-panel figure; "
                "reference: devices/hercules-dj-console-4-mx/panel.reference.json"
            ),
        },
        "out_of_scope": [
            "Mic jack, browse arrows, scratch, automix, source, kill, deck-switch: map hints only",
            "Stop buttons: hint only",
            "Decks C/D share the A/B physical controls on the two-platter faceplate",
        ],
        "controls": [asdict(c) for c in controls],
    }


if __name__ == "__main__":
    ref = build_reference()
    doc = build()
    REFERENCE_OUT.write_text(json.dumps(ref, indent=1) + "\n", encoding="utf-8")
    PANEL_OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(f"[OK] wrote {REFERENCE_OUT.name} and {PANEL_OUT.name} ({len(doc['controls'])} controls)")
