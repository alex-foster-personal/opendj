"""Model for the DDJ-REV7 panel builder: records, positions and control helpers.

Split out of build_rev7_panel.py, which re-exports every name here: the panel constants, the
Wire and Control records, the measured `_POS` table and the `_at`/`_wire`/`_ctl` helpers.
Moved verbatim; build_rev7_panel.py is still the entry point.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PANEL_W_MM = 732.0
PANEL_D_MM = 382.2
OUT = Path(__file__).resolve().parents[1] / "devices" / "ddj-rev7" / "panel.json"

GLOBAL_CH = 7
FX_CH = {1: 5, 2: 6}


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


# Measured layout (mm), generated from devices/ddj-rev7/panel.reference.json by the trace
# pipeline and normalised for the renderer. One entry per control id.
_POS: dict[str, tuple[float, float, float, float]] = {
    "d1-tempo": (18.5, 15.5, 128.0, 26.0),
    "d1-tempo-range": (18.0, 51.0, 12.0, 12.0),
    "d1-tempo-reset": (76.5, 51.5, 10.0, 10.0),
    "d1-key-lock": (104.0, 51.5, 11.0, 11.0),
    "d1-sync": (134.0, 51.5, 11.0, 11.0),
    "d1-auto-loop": (20.0, 79.0, 34.0, 11.0),
    "d1-loop-half": (71.5, 79.0, 18.0, 11.0),
    "d1-loop-double": (90.0, 79.0, 18.0, 11.0),
    "d1-slip": (136.0, 79.0, 16.0, 11.0),
    "d1-censor": (155.5, 79.0, 16.0, 11.0),
    "d1-key-minus": (187.0, 79.0, 16.0, 11.0),
    "d1-key-plus": (206.0, 79.0, 16.0, 11.0),
    "d1-instant-scratch": (20.0, 104.0, 34.0, 9.0),
    "d1-slot-1": (72.0, 105.5, 20.0, 8.0),
    "d1-slot-2": (98.0, 104.0, 20.0, 9.0),
    "d1-slot-3": (124.0, 104.0, 20.0, 9.0),
    "d1-slot-4": (150.0, 104.0, 20.0, 9.0),
    "d1-hot-cue": (189.0, 104.0, 14.0, 9.0),
    "d1-scratch-bank": (206.0, 104.0, 16.0, 9.0),
    "d1-back": (188.5, 51.5, 13.0, 11.0),
    "d1-load": (204.0, 47.5, 20.0, 16.0),
    "d1-browse": (192.0, 11.5, 27.0, 27.0),
    "d1-stop-time": (199.5, 135.5, 13.0, 13.0),
    "d1-jog": (18.5, 133.5, 206.0, 209.0),
    "d1-start-stop": (194.5, 326.0, 31.0, 32.0),
    "d1-pitch-bend-minus": (20.0, 349.5, 14.0, 9.0),
    "d1-pitch-bend-plus": (37.5, 349.5, 15.0, 9.0),
    "d1-33": (153.0, 349.5, 15.0, 9.0),
    "d1-45": (170.0, 349.5, 15.0, 9.0),
    "d1-hot-cue-mode": (243.5, 161.5, 26.0, 6.0),
    "d1-roll-mode": (274.0, 161.5, 25.0, 6.0),
    "d1-saved-loop-mode": (304.0, 161.5, 25.0, 6.0),
    "d1-sampler-mode": (334.0, 161.5, 25.0, 6.0),
    "d1-pad-1": (244.0, 179.0, 25.0, 21.0),
    "d1-pad-2": (274.0, 179.0, 25.0, 21.0),
    "d1-pad-3": (304.0, 179.0, 25.0, 21.0),
    "d1-pad-4": (334.0, 179.0, 25.0, 21.0),
    "d1-pad-5": (244.0, 205.0, 25.0, 21.0),
    "d1-pad-6": (274.0, 205.0, 25.0, 21.0),
    "d1-pad-7": (304.0, 205.0, 25.0, 21.0),
    "d1-pad-8": (334.0, 205.0, 25.0, 21.0),
    "d1-param-prev": (243.5, 139.0, 13.0, 10.0),
    "d1-param-next": (256.5, 139.0, 13.0, 10.0),
    "d1-silent-cue": (275.5, 138.5, 9.0, 9.0),
    "d2-tempo": (509.5, 15.5, 125.0, 26.0),
    "d2-tempo-range": (507.5, 51.0, 12.0, 12.0),
    "d2-tempo-reset": (567.0, 51.5, 10.0, 10.0),
    "d2-key-lock": (594.0, 51.5, 11.0, 11.0),
    "d2-sync": (624.0, 51.5, 11.0, 11.0),
    "d2-auto-loop": (508.5, 79.0, 36.0, 11.0),
    "d2-loop-half": (562.0, 79.0, 18.0, 11.0),
    "d2-loop-double": (581.0, 79.0, 16.0, 11.0),
    "d2-slip": (626.0, 79.0, 16.0, 10.0),
    "d2-censor": (645.0, 78.5, 16.0, 12.0),
    "d2-key-minus": (678.5, 79.0, 16.0, 11.0),
    "d2-key-plus": (695.5, 79.0, 18.0, 11.0),
    "d2-instant-scratch": (509.5, 104.0, 34.0, 9.0),
    "d2-slot-1": (562.0, 104.0, 20.0, 9.0),
    "d2-slot-2": (588.0, 104.0, 20.0, 9.0),
    "d2-slot-3": (614.0, 104.0, 20.0, 9.0),
    "d2-slot-4": (640.0, 104.0, 20.0, 9.0),
    "d2-hot-cue": (679.0, 104.0, 15.0, 9.0),
    "d2-scratch-bank": (695.5, 104.0, 16.0, 9.0),
    "d2-back": (678.5, 51.5, 13.0, 11.0),
    "d2-load": (693.5, 47.5, 21.0, 16.0),
    "d2-browse": (683.0, 12.5, 25.0, 25.0),
    "d2-stop-time": (689.5, 135.5, 13.0, 13.0),
    "d2-jog": (509.0, 134.5, 204.0, 208.0),
    "d2-start-stop": (684.0, 326.0, 32.0, 32.0),
    "d2-pitch-bend-minus": (509.5, 349.5, 15.0, 9.0),
    "d2-pitch-bend-plus": (528.0, 349.5, 15.0, 9.0),
    "d2-33": (643.5, 349.5, 14.0, 9.0),
    "d2-45": (659.5, 349.5, 15.0, 9.0),
    "d2-hot-cue-mode": (373.0, 161.5, 25.0, 6.0),
    "d2-roll-mode": (402.5, 161.5, 26.0, 6.0),
    "d2-saved-loop-mode": (433.0, 161.5, 25.0, 6.0),
    "d2-sampler-mode": (463.0, 161.5, 25.0, 6.0),
    "d2-pad-1": (373.0, 179.0, 25.0, 21.0),
    "d2-pad-2": (403.0, 179.0, 25.0, 21.0),
    "d2-pad-3": (433.0, 179.0, 25.0, 21.0),
    "d2-pad-4": (463.0, 179.0, 25.0, 21.0),
    "d2-pad-5": (373.0, 205.0, 25.0, 21.0),
    "d2-pad-6": (403.0, 205.0, 25.0, 21.0),
    "d2-pad-7": (433.0, 205.0, 25.0, 21.0),
    "d2-pad-8": (463.0, 205.0, 25.0, 21.0),
    "d2-silent-cue": (447.5, 138.5, 9.0, 9.0),
    "d2-param-prev": (464.0, 139.0, 12.0, 10.0),
    "d2-param-next": (476.0, 139.0, 14.0, 10.0),
    "ch1-input-select": (257.0, 21.5, 10.0, 8.0),
    "ch1-trim": (256.5, 44.5, 13.0, 13.0),
    "ch1-filter": (253.0, 66.5, 20.0, 20.0),
    "ch1-hi": (296.5, 19.5, 12.0, 12.0),
    "ch1-mid": (296.5, 45.0, 12.0, 12.0),
    "ch1-low": (296.5, 69.5, 12.0, 12.0),
    "ch1-ch-fader": (313.5, 253.5, 22.0, 46.0),
    "ch2-input-select": (465.0, 21.5, 10.0, 8.0),
    "ch2-trim": (462.5, 44.5, 13.0, 13.0),
    "ch2-filter": (459.0, 66.5, 20.0, 20.0),
    "ch2-hi": (422.5, 19.5, 12.0, 12.0),
    "ch2-mid": (422.5, 45.0, 12.0, 12.0),
    "ch2-low": (421.5, 68.5, 13.0, 14.0),
    "ch2-ch-fader": (395.0, 253.5, 24.0, 46.0),
    "booth": (338.0, 18.0, 15.0, 16.0),
    "master": (379.5, 19.5, 12.0, 12.0),
    "shift": (359.0, 141.0, 15.0, 8.0),
    "crossfader": (343.0, 332.5, 49.0, 22.0),
    "sampler-volume": (248.0, 240.5, 9.0, 9.0),
    "phones-level": (447.5, 240.5, 9.0, 9.0),
    "phones-mix": (471.5, 240.5, 9.0, 9.0),
    "phones-cue-fader": (467.5, 262.5, 24.0, 13.0),
    "fx-echo": (243.5, 105.5, 10.0, 8.0),
    "fx-spin": (257.0, 105.5, 10.0, 8.0),
    "fx-flanger": (272.5, 105.5, 10.0, 8.0),
    "fx-reverb": (449.5, 105.5, 10.0, 8.0),
    "fx-brake": (465.0, 105.5, 10.0, 8.0),
    "fx-duck-down": (478.5, 105.5, 10.0, 8.0),
    "fx-tap": (358.5, 82.0, 16.0, 11.0),
    "beat-prev": (338.5, 82.0, 16.0, 11.0),
    "beat-next": (377.0, 82.0, 17.0, 11.0),
    "level-depth": (358.5, 111.0, 18.0, 18.0),
    "fx-lever-1": (301.5, 108.0, 30.0, 23.0),
    "fx-lever-2": (401.5, 108.0, 31.0, 23.0),
    "smooth-echo": (248.0, 268.0, 12.0, 8.0),
}

# ----------------------------------------------------------------- helpers


def _at(cid: str) -> tuple[float, float, float, float]:
    try:
        x, y, w, h = _POS[cid]
    except KeyError as e:
        raise SystemExit(f"[ERROR] missing _POS entry for {cid!r}") from e
    return round(x, 1), round(y, 1), w, h


def _wire(ch: int, kind: str, num: int | None) -> Wire | None:
    return None if num is None else Wire(ch, kind, num)


def _ctl(
    cid: str,
    fig: str,
    typ: str,
    label: str,
    does: str,
    section: str,
    midi: Wire,
    shift: Wire | None = None,
) -> Control:
    x, y, w, h = _at(cid)
    return Control(cid, fig, typ, label, does, x, y, w, h, section, midi, shift)
