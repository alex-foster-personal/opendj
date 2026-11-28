"""Denon PRIME 4+ panel builder: control catalogue and placeholder wires."""

from __future__ import annotations

from dataclasses import replace

from build_denon_prime4_plus_panel_trace import (  # noqa: E402
    PLACEHOLDER_CH,
    Control,
    Wire,
    _PX,
    _PX_REPEAT,
)

# ----------------------------------------------------------------- controls (no wires yet)

# (id suffix, fig, type, label, does, section)
_DECK_ROWS: list[tuple[str, str, str, str, str, str]] = [
    (
        "auto-loop",
        "45",
        "encoder",
        "AUTO LOOP",
        "Turn to set the auto loop size, press to start or stop it; with SHIFT, move the loop",
        "deck",
    ),
    ("loop-in", "46", "button", "LOOP IN", "Set the loop in point", "deck"),
    ("loop-out", "46", "button", "LOOP OUT", "Set the loop out point", "deck"),
    ("slip", "37", "button", "SLIP", "Toggle slip mode", "deck"),
    ("censor", "38", "button", "CENSOR", "Hold to play reversed and snap back; with SHIFT, reverse playback", "deck"),
    ("vinyl", "30", "button", "VINYL", "Toggle vinyl mode on the platter", "deck"),
    ("key-lock", "31", "button", "KEY LOCK", "Toggle key lock; hold for key sync; with SHIFT, reset the key", "deck"),
    ("jog", "22", "jog", "PLATTER", "Scratch or nudge the track (platter display in the centre)", "deck"),
    ("pitch", "32", "fader", "PITCH", "Tempo fader", "deck"),
    (
        "pitch-bend-minus",
        "33",
        "button",
        "PITCH BEND -",
        "Hold to slow the track; with SHIFT, set the pitch range",
        "deck",
    ),
    (
        "pitch-bend-plus",
        "33",
        "button",
        "PITCH BEND +",
        "Hold to speed the track; with SHIFT, set the pitch range",
        "deck",
    ),
    ("track-prev", "25", "button", "TRACK SKIP <", "Previous track; with SHIFT, search backward", "deck"),
    ("track-next", "25", "button", "TRACK SKIP >", "Next track; with SHIFT, search forward", "deck"),
    (
        "beat-jump-back",
        "26",
        "button",
        "BEAT JUMP <",
        "Jump back by the beat jump size; with SHIFT, change the size",
        "deck",
    ),
    (
        "beat-jump-fwd",
        "26",
        "button",
        "BEAT JUMP >",
        "Jump forward by the beat jump size; with SHIFT, change the size",
        "deck",
    ),
    ("sync", "27", "button", "SYNC", "Toggle sync", "deck"),
    ("cue", "28", "button", "CUE", "Return to the cue point, or set it while paused", "deck"),
    ("play", "29", "button", "PLAY/PAUSE", "Start or pause the deck; with SHIFT, stutter play", "deck"),
    ("hot-cue", "40", "button", "HOT CUE", "Pad mode: hot cues; press again for stems", "performance"),
    ("loop", "41", "button", "LOOP", "Pad mode: manual loop; press again for auto loop", "performance"),
    ("roll", "42", "button", "ROLL", "Pad mode: roll; with SHIFT, sampler", "performance"),
    ("slicer", "43", "button", "SLICER", "Pad mode: slicer; press again for slicer loop", "performance"),
    ("shift", "34", "button", "SHIFT", "Hold for each control's second function", "deck"),
    ("edit-grid", "35", "button", "EDIT GRID", "Hold to edit the beat grid; with SHIFT, reset it", "deck"),
    ("grid-prev", "36", "button", "GRID <", "Move the downbeat marker back; with SHIFT, halve the tempo", "deck"),
    ("grid-next", "36", "button", "GRID >", "Move the downbeat marker forward; with SHIFT, double the tempo", "deck"),
    ("param-prev", "44", "button", "PARAMETER <", "Pad-mode parameter down", "performance"),
    ("param-next", "44", "button", "PARAMETER >", "Pad-mode parameter up", "performance"),
]

_DECK_SELECT = {1: ("deck-1", "deck-3", "DECK 1", "DECK 3"), 2: ("deck-2", "deck-4", "DECK 2", "DECK 4")}


def _deck(deck: int) -> list[Control]:
    out: list[Control] = []
    a, b, la, lb = _DECK_SELECT[deck]
    out.append(
        Control(
            f"d{deck}-{a}",
            "24",
            "button",
            la,
            f"Give this side {la.lower()} (deck {deck} side)",
            0,
            0,
            0,
            0,
            "deck",
            _NO_WIRE,
        )
    )
    out.append(
        Control(
            f"d{deck}-{b}",
            "24",
            "button",
            lb,
            f"Give this side {lb.lower()}; with SHIFT, toggle 2- or 4-deck mode (deck {deck} side)",
            0,
            0,
            0,
            0,
            "deck",
            _NO_WIRE,
        )
    )
    for suffix, fig, typ, label, does, section in _DECK_ROWS:
        out.append(
            Control(f"d{deck}-{suffix}", fig, typ, label, f"{does} (deck {deck})", 0, 0, 0, 0, section, _NO_WIRE)
        )
    out.extend(
        Control(
            f"d{deck}-pad-{pad}",
            "39",
            "pad",
            f"PAD {pad}",
            f"Performance pad {pad}; its function follows the pad mode (deck {deck})",
            0,
            0,
            0,
            0,
            "performance",
            _NO_WIRE,
        )
        for pad in range(1, 9)
    )
    return out


def _channel(ch: int) -> list[Control]:
    rows: list[tuple[str, str, str, str, str]] = [
        ("fx-1", "8", "button", "FX 1", "Route this channel to the FX 1 module"),
        ("fx-2", "8", "button", "FX 2", "Route this channel to the FX 2 module"),
        ("level", "9", "knob", "LEVEL", "Channel gain (pre-fader, pre-EQ)"),
        ("high", "11", "knob", "HIGH", "EQ high band"),
        ("mid", "11", "knob", "MID", "EQ mid band"),
        ("low", "11", "knob", "LOW", "EQ low band"),
        ("sweep-fx", "12", "knob", "SWEEP FX", "Amount of the selected sweep effect"),
        ("cue", "13", "button", "CUE", "Headphone cue for this channel"),
        ("fader", "14", "fader", "CH FADER", "Channel volume"),
        ("xf-assign", "15", "button", "CROSSFADER ASSIGN", "Slide switch: L, Thru or R"),
    ]
    return [
        Control(f"ch{ch}-{s}", fig, typ, label, f"{does} (channel {ch})", 0, 0, 0, 0, "mixer", _NO_WIRE)
        for s, fig, typ, label, does in rows
    ]


def _globals() -> list[Control]:
    rows: list[tuple[str, str, str, str, str, str]] = [
        (
            "browse",
            "2",
            "encoder",
            "BROWSE",
            "Turn to scroll the library, press to select or load; with SHIFT, send to Prepare",
            "browse",
        ),
        ("back", "3", "button", "BACK", "Previous window in the library", "browse"),
        ("fwd", "4", "button", "FWD", "Next window in the library; with SHIFT, toggle quantize", "browse"),
        (
            "load-1",
            "5",
            "button",
            "LOAD <",
            "Load the selected track to deck 1 or 3; double-press to instant double",
            "browse",
        ),
        (
            "load-2",
            "6",
            "button",
            "LOAD >",
            "Load the selected track to deck 2 or 4; double-press to instant double",
            "browse",
        ),
        ("view", "7", "button", "VIEW", "Cycle library and performance views; hold for the control centre", "browse"),
        ("phones-mix", "18", "knob", "PHONES MIX", "Headphone mix between cue and master", "mixer"),
        ("phones-level", "19", "knob", "PHONES LEVEL", "Headphone volume", "mixer"),
        ("split-cue", "20", "button", "SPLIT CUE", "Split cue and master across the headphone channels", "mixer"),
        ("sweep-filter", "21", "button", "FILTER", "Sweep FX: filter", "effect"),
        ("sweep-echo", "21", "button", "ECHO", "Sweep FX: echo", "effect"),
        ("sweep-wash", "21", "button", "WASH OUT", "Sweep FX: wash out", "effect"),
        ("sweep-noise", "21", "button", "NOISE", "Sweep FX: noise", "effect"),
        ("crossfader", "16", "crossfader", "CROSSFADER", "Blend the channels assigned left and right", "mixer"),
        ("master-level", "61", "knob", "MASTER LEVEL", "Master output level", "mixer"),
        ("zone-assign", "62", "button", "ZONE ASSIGN", "Send deck 4 to the zone outputs as a zone playlist", "mixer"),
        ("zone-level", "63", "knob", "ZONE LEVEL", "Zone output level", "mixer"),
        ("zone-low", "64", "knob", "ZONE LOW", "Zone EQ low band", "mixer"),
        ("zone-high", "64", "knob", "ZONE HIGH", "Zone EQ high band", "mixer"),
        ("booth-level", "65", "knob", "BOOTH LEVEL", "Booth output level", "mixer"),
        ("booth-low", "66", "knob", "BOOTH LOW", "Booth EQ low band", "mixer"),
        ("booth-high", "66", "knob", "BOOTH HIGH", "Booth EQ high band", "mixer"),
        ("eject", "69", "button", "EJECT", "Open the source menu to eject media", "browse"),
        ("mic1-on", "55", "button", "MIC 1 ON/OFF", "Microphone 1 on or off", "mixer"),
        ("mic1-level", "56", "knob", "MIC 1 LEVEL", "Microphone 1 level", "mixer"),
        ("mic1-low", "57", "knob", "MIC 1 LOW", "Microphone 1 EQ low", "mixer"),
        ("mic1-mid", "57", "knob", "MIC 1 MID", "Microphone 1 EQ mid", "mixer"),
        ("mic1-high", "57", "knob", "MIC 1 HIGH", "Microphone 1 EQ high", "mixer"),
        ("mic1-echo-on", "58", "button", "MIC 1 ECHO", "Echo on microphone 1 on or off", "mixer"),
        ("talkover", "60", "button", "TALKOVER", "Duck the main mix while speaking", "mixer"),
        ("mic2-on", "55", "button", "MIC 2 ON/OFF", "Microphone 2 on or off", "mixer"),
        ("mic2-level", "56", "knob", "MIC 2 LEVEL", "Microphone 2 level", "mixer"),
        ("mic2-low", "57", "knob", "MIC 2 LOW", "Microphone 2 EQ low", "mixer"),
        ("mic2-high", "57", "knob", "MIC 2 HIGH", "Microphone 2 EQ high", "mixer"),
        ("echo-level", "59", "knob", "ECHO LEVEL", "Microphone echo amount", "mixer"),
        ("mic2-echo-on", "58", "button", "MIC 2 ECHO", "Echo on microphone 2 on or off", "mixer"),
    ]
    out = [
        Control(cid, fig, typ, label, does, 0, 0, 0, 0, section, _NO_WIRE)
        for cid, fig, typ, label, does, section in rows
    ]
    for n in (1, 2):
        out += [
            Control(
                f"fx{n}-select",
                "48",
                "knob",
                "FX SELECT",
                f"Select the active effect (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
            Control(
                f"fx{n}-param",
                "50",
                "knob",
                "FX PARAMETER",
                f"Effect parameter (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
            Control(
                f"fx{n}-freq",
                "52",
                "knob",
                "FX FREQUENCY",
                f"Frequency band the effect hits (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
            Control(
                f"fx{n}-wet-dry",
                "53",
                "knob",
                "FX WET/DRY",
                f"Effect wet/dry mix (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
            Control(f"fx{n}-on", "47", "button", "FX ON", f"Effect on or off (FX {n})", 0, 0, 0, 0, "effect", _NO_WIRE),
            Control(
                f"fx{n}-param-btn",
                "49",
                "button",
                "PARAM",
                f"Reset the effect parameter to its default (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
            Control(
                f"fx{n}-reset",
                "51",
                "button",
                "RESET",
                f"Reset the FX frequency to centre; with SHIFT, reset the effect (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
            Control(
                f"fx{n}-beats-prev",
                "54",
                "button",
                "BEATS <",
                f"Shorter effect beat (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
            Control(
                f"fx{n}-beats-next",
                "54",
                "button",
                "BEATS >",
                f"Longer effect beat (FX {n})",
                0,
                0,
                0,
                0,
                "effect",
                _NO_WIRE,
            ),
        ]
    return out


_NO_WIRE = Wire(PLACEHOLDER_CH, "note", 0)  # replaced by _assign_placeholder_wires
_NOTE_TYPES = {"button", "pad"}


def _assign_placeholder_wires(controls: list[Control]) -> list[Control]:
    """Sequential placeholder wires on channel 16: notes for buttons and pads, CCs for the rest.
    The order is the layout order, so the map's hint table is reproducible from this file."""
    note = cc = 0
    out: list[Control] = []
    for c in controls:
        if c.type in _NOTE_TYPES:
            out.append(replace(c, midi=Wire(PLACEHOLDER_CH, "note", note)))
            note += 1
        else:
            out.append(replace(c, midi=Wire(PLACEHOLDER_CH, "cc", cc)))
            cc += 1
    if note > 128 or cc > 128:
        raise SystemExit(f"[ERROR] placeholder wires overflow channel 16: notes {note}, ccs {cc}")
    return out


def _controls() -> list[Control]:
    base = [*_deck(1), *_deck(2), *_channel(3), *_channel(1), *_channel(2), *_channel(4), *_globals()]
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
    return _assign_placeholder_wires(base)
