"""The AGENT-05 verb table: one entry per command on the AGENT-03 bus.

The table is the single source both the argv parser and the ``do`` script
parser build commands from. It is checked against the TypeScript union that
actually validates a command, so it cannot drift silently:
``tests/opendj_cli/test_bus_parity.py`` re-reads
``apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts`` and fails if a
command type exists there with no verb here, if a verb names a command type
that is not there, or if a verb would emit a field the wire validator rejects
(``_exactKeys`` refuses unknown fields, so an invented key is a runtime red).

Verb ids are seeded from ``QuickDrawActionId``
(``apps/webui/frontend/src/lib/rb/quick-draw-catalog.ts``): every quick-draw
action names the verb that reaches the same command, and the parity test
enforces that too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from apps.opendj_cli.kinds import (
    DECK_VALUES,
    LAYOUT_REGION_BOUNDS,
    Arg,
    any_text_value,
    arg,
    auto_gain_offset_value,
    beat_jump_beats_value,
    beat_jump_size_value,
    bool_value,
    deck_or_all_value,
    deck_or_master_value,
    deck_value,
    dial_value,
    enum_value,
    false_only_value,
    fraction_enum_value,
    grid_edit_value,
    head_delay_ms_value,
    int_enum_value,
    int_value,
    json_object_value,
    layout_px_value,
    loop_value,
    master_delay_ms_value,
    non_negative_int_value,
    nonzero_int_value,
    number_enum_value,
    number_value,
    positive_int_value,
    positive_number_value,
    quantize_grid_value,
    related_bpm_percent_value,
    rescue_decks_value,
    reset_parts_value,
    roll_beats_value,
    sampler_ref_value,
    sampler_settings_value,
    sampler_unit_db_value,
    sampler_unit_index_value,
    sampler_vector_value,
    text_value,
    unit_value,
)

STEM_VALUES: tuple[str, ...] = ("vocal", "instrumental", "drums", "bass", "other")
BAND_VALUES: tuple[str, ...] = ("low", "mid", "high")
SLOT_VALUES: tuple[str, ...] = tuple("ABCDEFGH")
ASSIGN_VALUES: tuple[str, ...] = ("A", "B", "THRU")
EDGE_VALUES: tuple[str, ...] = ("top", "left", "right", "bottom")
# PERFDRAWER-12580: top-bar drawers drawer_open / drawer_close reach (the JOBS drawer).
# MIXUX-15653: "levels" is the Levels modal (per channel auto gain, R/M meter calibration).
DRAWER_VALUES: tuple[str, ...] = ("jobs", "levels")
PANEL_VALUES: tuple[str, ...] = ("next", "recommended")
VOTE_VALUES: tuple[str, ...] = ("bad", "good", "great")
SYNC_MODE_VALUES: tuple[str, ...] = ("beat", "bar")
DECK_MOVE_MODE_VALUES: tuple[str, ...] = ("move", "copy")
OUTPUT_MODE_VALUES: tuple[str, ...] = ("practice", "two_outputs", "split_cable")
HEADPHONE_ALIGNMENT_MODE_VALUES: tuple[str, ...] = ("headphones_only", "delay_all", "hybrid")
CALIBRATION_PROBE_VALUES: tuple[str, ...] = ("chirp", "click_train")
BOOTH_SIGNAL_MODE_VALUES: tuple[str, ...] = ("off", "follows_master", "independent")
MIDI_TAKEOVER_MODE_VALUES: tuple[str, ...] = ("pickup", "jump")
PITCH_RANGE_VALUES: tuple[int, ...] = (6, 10, 16, 100)
KEY_NUDGE_VALUES: tuple[int, ...] = (-1, 1)
# SAMPLER: edge sampler (private-path-redacted section 10); twin of sampler-ipc-guards.ts.
SAMPLER_EDGE_VALUES: tuple[str, ...] = ("L", "R")
SAMPLER_FILTER_VALUES: tuple[str, ...] = ("broken", "remixes", "vocals", "offline", "compatible")
KEY_SYNC_MODE_VALUES: tuple[str, ...] = ("exact", "relative", "compatible")
QUANTIZE_GRID_VALUES: tuple[int, ...] = (1, 4, 8)
BEAT_JUMP_SIZE_VALUES: tuple[float, ...] = (0.5, 1, 2, 4, 8, 16, 32, 64)
PAD_MODE_VALUES: tuple[str, ...] = (
    "hot-cue",
    "beat-loop",
    "beat-jump",
    "sampler",
    "pad-fx-1",
    "pad-fx-2",
    "key-shift",
    "keyboard",
)
ANALYSIS_SOURCE_FEATURES: tuple[str, ...] = (
    "beatgrid",
    "key",
    "waveform",
    "loudness",
    "vocal",
    "phrase",
)
ANALYSIS_SOURCE_VALUES: tuple[str, ...] = ("rekordbox", "own")
WAVEFORM_SEEK_SNAP_VALUES: tuple[str, ...] = ("downbeat", "beat", "exact")
COLOR_FX_EFFECT_VALUES: tuple[str, ...] = ("filter", "space", "echo", "crush", "next")
COLOR_FX_ECHO_BEAT_VALUES: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0)
ECHO_OUT_BEAT_VALUES: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0)
# Keep in sync with BEAT_FX_EFFECT_NAMES in apps/webui/frontend/src/lib/rb/fx/beat-fx-effects/index.ts.
BEAT_FX_EFFECT_VALUES: tuple[str, ...] = (
    "delay",
    "echo",
    "pingpong",
    "spiral",
    "helix",
    "reverse_delay",
    "multitap",
    "tape",
    "filter",
    "roll",
    "crush",
    "reverb",
)
BEAT_FX_TARGET_VALUES: tuple[str, ...] = ("1", "2", "3", "4", "master")
BEAT_FX_BEAT_VALUES: tuple[float, ...] = (
    1 / 16,
    1 / 8,
    1 / 4,
    1 / 2,
    0.75,
    1,
    2,
    4,
    8,
    16,
)
# Keep in sync with TRIPLET_CYCLE_BEATS in apps/webui/frontend/src/lib/rb/mod-fx-lfo.ts (issue #10016).
BEAT_FX_TRIPLET_BEAT_VALUES: tuple[float, ...] = (1 / 12, 1 / 6, 1 / 3, 2 / 3, 4 / 3, 8 / 3, 4)
# Keep in sync with BEAT_FX_RELEASE_KINDS in apps/webui/frontend/src/lib/rb/beat-fx.ts.
BEAT_FX_RELEASE_KIND_VALUES: tuple[str, ...] = ("echo",)
WAVEFORM_DESIGN_VALUES: tuple[str, ...] = ("auto", "tri-band", "mono", "line", "blocks", "rgb")
WAVE_HEIGHT_VALUES: tuple[str, ...] = ("full", "half")
DECK_NUMBER_ART_VALUES: tuple[str, ...] = ("off", "halo", "glow", "tinted")
DIAL_DIGIT_VALUES: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7, 8, 9)
DIAL_QUEUE_AT_VALUES: tuple[str, ...] = ("now", "beat", "bar", "phrase")
#: WAVEQS-8348e: mirrors WAVEFORM_OVERLAYS in src/lib/rb/waveform-overlay-command.ts.
WAVEFORM_OVERLAY_VALUES: tuple[str, ...] = (
    "sections",
    "lyrics",
    "lyrics_scrub",
    "jog_radial",
    "hot_cues",
    "memory_cues",
    "loop_cues",
    "vocal_lane",
    "click_beats",
    "click_phrases",
    "grid_lines",
)
#: issue #10244: mirrors WAVE_GRID_LINES_VALUES in src/lib/rb/wave-grid-lines.ts.
WAVE_GRID_LINES_VALUES: tuple[str, ...] = ("beats_bars", "bars", "off")
WAVE_ZOOM_VALUES: tuple[str, ...] = ("4", "8", "16", "32", "64", "whole")
WAVE_ZOOM_DIRECTION_VALUES: tuple[str, ...] = ("in", "out")
WAVE_ZOOM_PLAYHEAD_VALUES: tuple[str, ...] = ("elastic", "center")
AUTOPLAY_VERDICT_VALUES: tuple[str, ...] = (
    "good",
    "meh",
    "bad",
)  # keep in sync with VERDICTS in lib/rb/autoplay-why.ts
# TOPVIEW-01..03: mirrors PERF_VIEWS in apps/webui/frontend/src/lib/rb/topbar-view-prefs.ts.
TRANSITION_INTENT_VALUES: tuple[str, ...] = ("smooth", "energy_up", "wind_down", "showy", "vocals_clean")
PERF_VIEW_VALUES: tuple[str, ...] = ("waveform", "list", "phase-scope", "phase-meter")
DECK_LAYOUT_VALUES: tuple[str, ...] = ("two-deck", "four-deck")
GIG_LEAVE_CHOICE_VALUES: tuple[str, ...] = ("return", "go", "keep")
UI_SKIN_VALUES: tuple[str, ...] = ("default", "mono-dev", "light", "green-room", "practice-ddj-flx4")
WAVE_PALETTE_VALUES: tuple[str, ...] = ("auto", "rekordbox", "legacy", "mono", "blue")
WAVE_SPLIT_MASTER_VALUES: tuple[str, ...] = ("auto", "on", "off")
# Issue #10199: mirrors LAYOUT_SURFACES / PERFORMANCE_LAYOUTS / LIBRARY_LAYOUTS in skin-layout.ts.
LAYOUT_SURFACE_VALUES: tuple[str, ...] = ("performance", "library")
_PERFORMANCE_LAYOUT_VALUES: tuple[str, ...] = ("deck-grid", "replica-desk", "library-first")
_LIBRARY_LAYOUT_VALUES: tuple[str, ...] = ("crate-desk", "three-panel")
LAYOUT_PRESET_VALUES: tuple[str, ...] = ("auto", *_PERFORMANCE_LAYOUT_VALUES, *_LIBRARY_LAYOUT_VALUES)
LAYOUT_REGION_VALUES: tuple[str, ...] = tuple(LAYOUT_REGION_BOUNDS)
# Issue #10263: mirrors SectionJumpDirection in apps/webui/frontend/src/lib/rb/section-jump.ts.
SECTION_JUMP_DIRECTION_VALUES: tuple[str, ...] = ("next", "previous")
# Issue #10113: TALK OVER modes and levels (mic-channel.ts).
MIC_TALKOVER_MODE_VALUES: tuple[str, ...] = ("normal", "advanced")
MIC_TALKOVER_LEVEL_DB_VALUES: tuple[int, ...] = (-6, -12, -18, -24)
# Issue #10098: master attenuator values in dB (master-attenuator.ts).
MASTER_ATTENUATOR_DB_VALUES: tuple[int, ...] = (0, -6, -12)
# Issue #10108: TRIM range values in dB (trim-law.ts).
TRIM_RANGE_DB_VALUES: tuple[int, ...] = (6, 9)
#: Issue #9434 / epic #9371: mixer column layout (rendering in MX-2/MX-3).
MIXER_PLACEMENT_VALUES: tuple[str, ...] = ("center", "sides")
#: Issue #14912: mirrors SamplerReveal in apps/webui/frontend/src/lib/player/sampler/sampler-reveal.ts.
SAMPLER_REVEAL_VALUES: tuple[str, ...] = ("hover", "hold_option")
MIXER_DECK_PAIR_VALUES: tuple[str, ...] = ("1-3", "2-4")
#: Issue #10119: Mixer Mode, mirrors MixerMode in apps/webui/frontend/src/lib/rb/mixer-mode.ts.
MIXER_MODE_VALUES: tuple[str, ...] = ("internal", "external")
#: OJ-13717: transition preset ids, in TRANSITION_PRESETS order (transition-presets.ts).
TRANSITION_PRESET_VALUES: tuple[str, ...] = ("bass-swap-8", "filter-out-16", "fader-blend-16")

# The command types AGENT-03 will ramp. An ordering that carries a target must
# be one of these, mirroring the guard in the page's own ramp executor
# (apps/webui/frontend/src/lib/rb/agent-orders.ts). AGENT-24 added crossfader
# and tempo (the canon AutoDJ doc's first gap); tempo travels as a ratio.
# Request deadlines for a tempo ramp on its own clock deck are sized from the
# slowest effective tempo that ramp can reach, not the tempo at dispatch alone.
RAMPABLE_TYPES: frozenset[str] = frozenset(
    {"eq", "fader", "trim", "filter", "stem_gain", "stem_fx_send", "crossfader", "tempo"}
)


def _ui_pref_value(key: str, raw: str) -> bool | int | float | str:
    """Issue #10204: true/false as a bool, a numeral as a number, else the text; the page checks it against the entry."""
    if raw == "":
        raise ValueError(f"{key} must not be empty")
    if raw in ("true", "false"):
        return raw == "true"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        number = float(raw)
    except ValueError:
        return raw
    return number if number == number and number not in (float("inf"), float("-inf")) else raw


def _stable_ids_value(key: str, raw: str) -> list[str]:
    """Comma-separated track ids for one bus command; an empty id is refused."""
    ids = [part.strip() for part in raw.split(",")]
    if not ids or any(part == "" for part in ids):
        raise ValueError(f"{key} must be comma-separated non-empty ids, got {raw!r}")
    return ids


_DECK = arg("deck", "deck", deck_value, "1-4")
_ENABLED = arg("enabled", "bool", bool_value, "true|false")
# Issue #10111: the mic verb takes enabled and/or level.
_OPTIONAL_ENABLED_MIC = arg("enabled", "bool", bool_value, "true|false", optional=True)

OJ_DECISION_VALUES: tuple[str, ...] = ("approve", "decline")
OJ_VIEW_VALUES: tuple[str, ...] = ("closed", "icon", "popover", "panel")
OJ_PLACE_TARGETS: tuple[str, ...] = ("icon", "popover")
_SLOT = arg("slot", "enum", enum_value(SLOT_VALUES), "A-H")
_BAND = arg("band", "enum", enum_value(BAND_VALUES), "low|mid|high")
_STEM = arg("stem", "enum", enum_value(STEM_VALUES), "vocal|instrumental|drums|bass|other")
_UNIT = arg("value", "unit", unit_value, "0..1")
# DIALCLOCK-8341: a bipolar dial also takes a clock time (3pm, 3 o'clock, 15:00; 12 = centre).
_DIAL = arg("value", "dial", dial_value, "0..1|clock")


@dataclass(frozen=True)
class Expectation:
    """A mirror expectation that names no command field.

    ``expect=None`` used to carry BOTH of these, which is why ``unload`` was
    unconfirmable: the CLI read "the path must be present and not null" out of
    an absent expectation, while the production mirror answers an unload by
    setting the deck title to null (``_emptyDeckState`` in
    ``apps/webui/frontend/src/lib/player/state.svelte.ts``). One sentinel for
    two opposite outcomes cannot be right for both, so each says its own name.
    """

    label: str

    def __repr__(self) -> str:
        return self.label


PRESENT = Expectation("present and not null")
NULL = Expectation("null")


#: LAUNCH-MON16: app mode ids the start menu opens, in its order (Practice, Gig, Library, Player).
START_MENU_MODE_VALUES = ("library-management", "performance", "library", "music-player")
#: view_open (OJ3): the places OJ and agents can take the user, and the app modes a mode jump names.
VIEW_OPEN_PLACES: tuple[str, ...] = ("playlist", "set", "track", "deck", "mode", "skills")
VIEW_OPEN_MODES: tuple[str, ...] = START_MENU_MODE_VALUES


@dataclass(frozen=True)
class Observe:
    """Where the truth for one verb lives in the UI mirror.

    ``path`` segments are formatted with the built command, so ``{deck}`` and
    ``{band}`` index the right strip. ``expect`` names the command field the
    mirror must agree with, or is one of the :class:`Expectation` sentinels
    (``PRESENT`` / ``NULL``) when the outcome is not a value the command
    carries.
    """

    path: tuple[str, ...]
    expect: str | Expectation
    tolerance: float | None = None


@dataclass(frozen=True)
class Verb:
    """One CLI verb and the bus command it builds."""

    name: str
    command_type: str
    args: tuple[Arg, ...]
    fixed: tuple[tuple[str, Any], ...] = ()
    quick_draws: tuple[str, ...] = ()
    observes: tuple[Observe, ...] = ()
    note: str = ""
    # Groups of keys of which exactly one must be given (SAMPLER: slot_id vs ref).
    exactly_one: tuple[tuple[str, ...], ...] = ()
    # Keys of which at least one must be given (SAMPLER: a slot update names what it changes).
    at_least_one: tuple[str, ...] = ()
    # Groups of keys of which at most one may be given (SAMPLER: a unit load's stable_id vs path).
    at_most_one: tuple[tuple[str, ...], ...] = ()

    def check(self, values: Mapping[str, Any]) -> None:
        """Raise ValueError when an ``exactly_one``, ``at_most_one`` or ``at_least_one`` group is not met."""
        for group in self.exactly_one:
            given = [key for key in group if key in values]
            if len(given) != 1:
                raise ValueError(f"{self.name} needs exactly one of {' or '.join(group)}, got {len(given)}")
        for group in self.at_most_one:
            if sum(key in values for key in group) > 1:
                raise ValueError(f"{self.name} takes at most one of {' or '.join(group)}")
        if self.at_least_one and not any(key in values for key in self.at_least_one):
            raise ValueError(f"{self.name} needs at least one of {', '.join(self.at_least_one)}")

    def build(self, values: Mapping[str, Any]) -> dict[str, Any]:
        command: dict[str, Any] = {"type": self.command_type}
        command.update(self.fixed)
        for argument in self.args:
            if argument.key in values:
                command[argument.key] = values[argument.key]
        return command

    def usage(self) -> str:
        return " ".join(argument.signature for argument in self.args)


def _deck_playing(key: str = "playing") -> tuple[Observe, ...]:
    return (Observe(("decks", "{deck}", key), key),)


def _mixer(channel_key: str, expect: str) -> tuple[Observe, ...]:
    return (Observe(("mixer", "channels", "{deck}", channel_key), expect, 1e-6),)


_VERBS: tuple[Verb, ...] = (
    # ----- transport ----------------------------------------------------
    Verb(
        "load",
        "load",
        (
            _DECK,
            arg("stable_id", "text", text_value),
            arg(
                "replace_playing",
                "bool",
                bool_value,
                "true|false: stop a playing deck and replace its track",
                optional=True,
            ),
        ),
        quick_draws=("load",),
        observes=(Observe(("decks", "{deck}", "stable_id"), "stable_id"),),
        note="AGENT-8332/54: onto a playing deck the load is refused (verdict blocked, exit 6). "
        "replace_playing=true stops the deck and loads; send it only when the user's request "
        "implies replacing a playing deck, otherwise check in with them first.",
    ),
    Verb(
        "load_play_intent",
        "load_play_intent",
        (
            _DECK,
            arg("generation", "int", positive_int_value),
            arg("desired_play", "bool", bool_value, "true|false"),
        ),
    ),
    Verb(
        "unload",
        "unload",
        (_DECK,),
        quick_draws=("unload",),
        observes=(
            Observe(("decks", "{deck}", "title"), NULL),
            Observe(("decks", "{deck}", "stable_id"), NULL),
        ),
    ),
    Verb("play", "play", (_DECK,), fixed=(("playing", True),), quick_draws=("play.toggle",), observes=_deck_playing()),
    Verb(
        "play_quantized",
        "play",
        (_DECK,),
        fixed=(("playing", True), ("quantize", True)),
        observes=(Observe(("decks", "{deck}", "quantized_launch_armed"), PRESENT),),
    ),
    Verb("pause", "play", (_DECK,), fixed=(("playing", False),), observes=_deck_playing()),
    Verb("cue", "cue", (_DECK,), quick_draws=("cue",)),
    Verb(
        "seek",
        "seek",
        (
            _DECK,
            arg("position_ms", "number", number_value),
            arg("exact", "bool", bool_value, "true|false", optional=True),
        ),
        quick_draws=("seek",),
    ),
    Verb(
        "waveform_seek",
        "waveform_seek",
        (
            _DECK,
            arg("position_ms", "number", number_value),
            arg("snap", "enum", enum_value(WAVEFORM_SEEK_SNAP_VALUES), "downbeat|beat|exact"),
        ),
    ),
    Verb(
        "loop",
        "loop",
        (
            _DECK,
            arg("loop", "loop", loop_value, "in_ms out_ms", arity=2),
            arg("quantize", "bool", false_only_value, "false", optional=True),
        ),
        note="Nested pair: opendj loop 1 1000 4000. DECKCTL-6235d: a trailing false engages the range "
        "exactly as given (a stored loop), even with Quantize on; omit it for the default.",
    ),
    Verb("loop_exit", "loop", (_DECK,), fixed=(("loop", None),), quick_draws=("loop.exit",)),
    Verb(
        "beat_loop",
        "beat_loop",
        (
            _DECK,
            arg("beats", "number", number_value),
            arg("start_ms", "number", number_value, optional=True),
        ),
        quick_draws=("loop.start_4", "loop.start_8", "loop.start_16"),
    ),
    Verb(
        "roll",
        "roll",
        (_DECK, arg("beats", "number", roll_beats_value, "1/32|1/16|1/8|1/4|1/2|1|2|4|8|16|32")),
        note="FXROLL-01: a momentary beat loop that forces SLIP; a second roll while held stacks. "
        "End it with roll_release; the deck returns to where the track would have been.",
    ),
    Verb("roll_release", "roll", (_DECK,), fixed=(("beats", None),)),
    Verb("beat_jump", "beat_jump", (_DECK, arg("beats", "number", beat_jump_beats_value, "whole beats or +-0.5"))),
    Verb(
        "beat_jump_size",
        "beat_jump_size",
        (
            _DECK,
            arg("beats", "number", beat_jump_size_value(BEAT_JUMP_SIZE_VALUES), "0.5|1|2|4|8|16|32|64"),
        ),
        note="DECKUX-10470: the size the deck's two beat jump buttons move by (default 4).",
    ),
    Verb(
        "grid_jump",
        "grid_jump",
        (_DECK, arg("bars", "int", nonzero_int_value)),
        note="DECKUX-6794: snapped jump on the fixed bar grid; -4 back, 4 forward, 8 with Shift.",
    ),
    Verb(
        "section_jump",
        "section_jump",
        (
            _DECK,
            arg("direction", "enum", enum_value(SECTION_JUMP_DIRECTION_VALUES), "next|previous"),
        ),
        note="Issue #10263: seek to the next or previous analysed section start on its downbeat; "
        "a deck with no phrases refuses with NO_SECTIONS (Shift+] and Shift+[ on the page).",
    ),
    Verb(
        "deck_move",
        "deck_move",
        (
            arg("from", "deck", deck_value, "1-4"),
            arg("to", "deck", deck_value, "1-4"),
            arg("crossfade_beats", "number", number_value, "beats, default 8; 0 cuts", optional=True),
            arg("mode", "enum", enum_value(DECK_MOVE_MODE_VALUES), "move|copy", optional=True),
            arg("force", "bool", bool_value, "true|false: move onto a playing deck anyway", optional=True),
        ),
        note="DECKMOVE-01: clone deck <from> (track, playhead on the audio clock, live loop, tempo, key, "
        "EQ, stems, colour FX) onto <to>; move crossfades then unloads <from>, copy leaves it playing.",
    ),
    Verb("loop_interval_mode", "loop_interval_mode", (_DECK, _ENABLED)),
    Verb(
        "pad_mode",
        "pad_mode",
        (_DECK, arg("mode", "enum", enum_value(PAD_MODE_VALUES), "|".join(PAD_MODE_VALUES))),
        note="PADFX-11718: the deck's performance-pad mode (HOT CUE menu); Pad FX refuses with the beat FX unit's reason.",
        observes=(Observe(("decks", "{deck}", "pad_mode", "selected"), "mode"),),
    ),
    Verb(
        "fader_start",
        "fader_start",
        (_DECK, _ENABLED),
        note="MIXUX-15649: rekordbox Fader Start for one channel: fader up from 0 plays a cued deck, down to 0 cues it.",
        observes=(Observe(("decks", "{deck}", "fader_start"), "enabled"),),
    ),
    Verb(
        "pad_keyboard_cue",
        "pad_keyboard_cue",
        (_DECK, _SLOT),
        note="DECKUX-15649c: the hot cue the Keyboard pad mode plays at -3 to +4 semitones (key_shift, then hot_cue_trigger).",
        observes=(Observe(("decks", "{deck}", "pad_mode", "keyboard_cue"), "slot"),),
    ),
    Verb("loop_interval_base", "loop_interval_base", (_DECK, arg("base", "number", number_value))),
    Verb(
        "set_variant",
        "set_variant",
        (
            arg("id", "text", text_value, "variant_<family>_<name>"),
            arg("value", "text", text_value, "one of its options"),
        ),
        observes=(Observe(("variants", "{id}", "value"), "value"),),
        note="Issue #10057 (epic #10045): flip a taste variant as the developer-only settings row does; an unknown "
        "id or a value outside its options is refused naming both, and nothing changes. `opendj variants` prints "
        "every variant (value, default, options, active); `opendj variants report` prints dwell seconds from the "
        "mirror export; a sound variant set while the Rust engine plays is kept as a preference and reads active false.",
    ),
    Verb(
        "tempo",
        "tempo",
        (_DECK, arg("ratio", "number", number_value)),
        quick_draws=("tempo.reset",),
        observes=(Observe(("decks", "{deck}", "pitch"), "ratio", 1e-6),),
    ),
    Verb(
        "pitch_range",
        "pitch_range",
        (
            _DECK,
            arg("range", "int", int_enum_value(PITCH_RANGE_VALUES), "6|10|16|100"),
        ),
    ),
    # ----- deck mode toggles -------------------------------------------
    Verb(
        "quantize",
        "quantize",
        (
            _DECK,
            _ENABLED,
            arg("by_user", "bool", bool_value, "true|false", optional=True),
        ),
        quick_draws=("quantize.toggle",),
        note="DECKUX-39: an off is refused (422) unless by_user is true (a person asked); "
        "a user off holds until the deck's next load.",
    ),
    Verb(
        "quantize_grid",
        "quantize_grid",
        (
            _DECK,
            arg("beats", "quantize_grid", quantize_grid_value(QUANTIZE_GRID_VALUES), "1|4|8|phase"),
        ),
        note="DECKCTL-6235c: phase snaps to phrase starts (the bar, 4 beats, on a track with no phrases).",
    ),
    Verb(
        "beat_sync",
        "beat_sync",
        (_DECK, _ENABLED),
        quick_draws=("beat_sync.toggle",),
        observes=(Observe(("decks", "{deck}", "sync", "enabled"), "enabled"),),
    ),
    Verb(
        "sync_mode",
        "sync_mode",
        (
            _DECK,
            arg("mode", "enum", enum_value(SYNC_MODE_VALUES), "beat|bar"),
        ),
        quick_draws=("sync_mode.beat", "sync_mode.bar"),
        observes=(Observe(("decks", "{deck}", "sync", "mode"), "mode"),),
    ),
    Verb("master", "master", (_DECK,), quick_draws=("master",)),
    Verb("master_tempo", "master_tempo", (_DECK, _ENABLED), quick_draws=("master_tempo.toggle",)),
    Verb("stem_mute", "stem_mute", (_DECK, _STEM, arg("muted", "bool", bool_value, "true|false"))),
    Verb("stem_solo", "stem_solo", (_DECK, _STEM, arg("solo", "bool", bool_value, "true|false"))),
    Verb(
        "stem_load",
        "stem_load",
        (_DECK,),
        note="STEM-46/47: get the deck's stems now (retry a failed load, start a held one).",
    ),
    Verb(
        "track_info_open",
        "track_info_open",
        (
            arg("deck", "deck", deck_value, "1-4", optional=True),
            arg("stable_id", "text", text_value, optional=True),
        ),
        note="Opens the Track info overlay for a library track (stable_id) or that "
        "deck's loaded track and selects the deck (#9448). Give one of deck or stable_id.",
    ),
    Verb(
        "stem_separate",
        "stem_separate",
        (_DECK, arg("stable_id", "text", text_value, optional=True)),
        note="STEM-77: enqueue separation of the track on a NO STEMS deck; "
        "refused while a job for it is queued or running, or when the deck no longer "
        "holds stable_id (omitted: the track it holds when the command arrives). "
        "stem_load lands the result.",
    ),
    Verb(
        "stem_eq_mode",
        "stem_eq_mode",
        (_DECK, _ENABLED),
        observes=(Observe(("mixer", "channels", "{deck}", "stem_eq_mode"), "enabled"),),
    ),
    Verb(
        "stem_gain",
        "stem_gain",
        (_DECK, _STEM, _UNIT),
        observes=(Observe(("decks", "{deck}", "stems", "controls", "{stem}", "gain"), "value", 1e-6),),
    ),
    Verb(
        "stem_fx_send",
        "stem_fx_send",
        (_DECK, _STEM, _UNIT),
        observes=(Observe(("decks", "{deck}", "stems", "controls", "{stem}", "fx_send"), "value", 1e-6),),
        note="STEMPERF-11663: per-stem send (0..1) into the channel's colour FX input; heard on SPACE/ECHO.",
    ),
    Verb("slip", "slip", (_DECK, _ENABLED), quick_draws=("slip.toggle",)),
    Verb(
        "key_sync",
        "key_sync",
        (
            _DECK,
            _ENABLED,
            arg("mode", "enum", enum_value(KEY_SYNC_MODE_VALUES), "exact|relative|compatible", optional=True),
            arg("target", "deck_or_master", deck_or_master_value, "1-4|master", optional=True),
        ),
        quick_draws=("key_sync.toggle",),
        note="KEYSYNC-01: exact (default) transposes onto the target key, shortest path -6..+6; "
        "relative lands on its Camelot number; target defaults to MASTER. Turns key lock on.",
    ),
    Verb(
        "key_shift",
        "key_shift",
        (
            _DECK,
            arg("semitones", "int", int_value, "-12..12"),
        ),
        note="KEYSYNC-01 ladder: absolute key shift (0 = original key); key lock on, KEY SYNC off. "
        "decks.<n>.key_options lists each shift with its landed key and Mixed In Key pattern.",
    ),
    Verb(
        "key_nudge",
        "key_nudge",
        (
            _DECK,
            arg("semitones", "int", int_enum_value(KEY_NUDGE_VALUES), "-1|1"),
        ),
        quick_draws=("key_nudge.up", "key_nudge.down"),
    ),
    # ----- mixer strip --------------------------------------------------
    Verb("trim", "trim", (_DECK, _DIAL), observes=_mixer("trim", "value")),
    Verb(
        "auto_gain_offset",
        "auto_gain_offset",
        (
            _DECK,
            arg("offset_db", "number", auto_gain_offset_value, "-12..12|clear"),
            arg("stable_id", "text", text_value),
        ),
        note="AUTOGAIN-04: the loaded track's own auto gain dB; clear uses the analysed value. "
        "stable_id names the track meant; a deck holding another one refuses the write.",
    ),
    Verb(
        "eq",
        "eq",
        (_DECK, _BAND, _DIAL),
        observes=(Observe(("mixer", "channels", "{deck}", "eq_{band}"), "value", 1e-6),),
    ),
    Verb("filter", "filter", (_DECK, _DIAL), observes=_mixer("filter", "value")),
    Verb("fader", "fader", (_DECK, _UNIT), observes=_mixer("fader", "value")),
    Verb(
        "assign",
        "assign",
        (_DECK, arg("assign", "enum", enum_value(ASSIGN_VALUES), "A|B|THRU")),
        observes=_mixer("assign", "assign"),
    ),
    Verb("channel_cue", "channel_cue", (_DECK, _ENABLED), observes=_mixer("cue_enabled", "enabled")),
    Verb(
        "level_calibration",
        "level_calibration",
        (_DECK, arg("kind", "enum", enum_value(("red", "ceiling")), "red|ceiling"), _ENABLED),
        note="#5586: the mixer's R|M level calibration (red anchor, master ceiling), also while "
        "LESS hides it. Arming captures the deck's level and is refused while the deck is stopped.",
    ),
    Verb("crossfader", "crossfader", (_UNIT,), observes=(Observe(("mixer", "crossfader"), "value", 1e-6),)),
    Verb("master_volume", "master_volume", (_UNIT,), observes=(Observe(("master", "level"), "value", 1e-6),)),
    Verb(
        "master_mute",
        "master_mute",
        (arg("muted", "bool", bool_value, "true|false"),),
        observes=(Observe(("master", "muted"), "muted"),),
    ),
    Verb(
        "mixer_mode",
        "mixer_mode",
        (
            arg("mode", "enum", enum_value(MIXER_MODE_VALUES), "give as mode=internal|external", optional=True),
            arg(
                "outputs", "text", any_text_value, "give as outputs=1:1,2:3 (deck:usbLeft); empty clears", optional=True
            ),
        ),
        observes=(Observe(("mixer", "mixer_mode", "mode"), "mode"),),
        note="Issue #10119 (rekordbox Mixer Mode): internal is the software mixer (the default); external "
        "sends each deck in the saved map to its own output pair (left channel odd, distinct, 1..31), past "
        "the crossfader, for a hardware mixer. Saved in ui-prefs and applied at the next engine start; a "
        "?extroute= page address still overrides it for one load. The mirror's mixer.mixer_mode shows the "
        "saved and live maps and restart_required.",
    ),
    Verb(
        "audio_output_mode",
        "audio_output_mode",
        (arg("mode", "enum", enum_value(("internal", "external_mixer")), "internal|external_mixer"),),
        note="Issue #11690: external_mixer sends each deck, past every software stage, to its own fixed USB "
        "pair for a hardware mixer when the output has enough channels; internal is the software mixer. "
        "A change rebuilds the audio graph.",
    ),
    Verb("headphone_mix", "headphone_mix", (_UNIT,)),
    Verb(
        "master_cue",
        "master_cue",
        (_ENABLED,),
        observes=(Observe(("mixer", "headphones", "master_cue"), "enabled"),),
        note="Issue #10088 (DJM / rekordbox MASTER CUE): true puts the master bus into the cue bus at unity, so "
        "the headphones hear it beside cued channels; MIX keeps its own position. GET "
        "/api/v1/performance/headphones reports master_cue.",
    ),
    Verb(
        "master_mono",
        "master_mono",
        (_ENABLED,),
        observes=(Observe(("mixer", "master_mono"), "enabled"),),
        note="Issue #10095 (club mixer MONO / STEREO): true sums the master output so both channels carry "
        "0.5 L + 0.5 R, for a mono PA or one speaker; false is stereo (the default). Persists as the "
        "master_mono setting. The headphones, the cue bus and the split-cable path stay stereo.",
    ),
    Verb(
        "eq_voicing",
        "eq_voicing",
        (arg("set", "enum", enum_value(("current", "djm")), "current|djm"),),
        observes=(Observe(("mixer", "eq_voicing"), "set"),),
        note="Issue #10127: picks the channel EQ corner set: current (250 Hz / 1.2 kHz / 5 kHz, the default) or "
        "djm (reference corners, 70 Hz / 1 kHz / 13 kHz). The corners ramp; the gain law and the knob values are "
        "unchanged. Persists as the eq_voicing setting; GET /api/v1/performance/headphones reports "
        "mixer.eq_voicing.",
    ),
    Verb(
        "master_attenuator",
        "master_attenuator",
        (arg("db", "number", int_enum_value(MASTER_ATTENUATOR_DB_VALUES), "0|-6|-12"),),
        observes=(Observe(("mixer", "master_attenuator_db"), "db"),),
        note="Issue #10098 (XDJ-XZ / DJM master attenuator): a fixed 0, -6 or -12 dB under the master volume and "
        "the calibrated ceiling, for a hot amplifier; the master meter reads after it. Persists as the "
        "master_attenuator_db setting; any other value is refused naming the set.",
    ),
    Verb(
        "trim_range",
        "trim_range",
        (arg("db", "number", int_enum_value(TRIM_RANGE_DB_VALUES), "6|9"),),
        observes=(Observe(("mixer", "trim_range_db"), "db"),),
        note="Issue #10108 (rekordbox / DJM TRIM range): 6 keeps the TRIM knob linear in gain, silence to +6 dB "
        "(the default); 9 is silence to unity at the centre, then linear in dB to +9 dB. Both engines apply it. "
        "Persists as the trim_range_db setting; any other value is refused naming the set.",
    ),
    Verb(
        "mic",
        "mic",
        (
            _OPTIONAL_ENABLED_MIC,
            arg("level", "dial", dial_value, "0..1 (0.5 unity, 1 = +12 dB)", optional=True),
            arg("eq_high", "dial", dial_value, "0..1 (0.5 flat, -12..+12 dB)", optional=True),
            arg("eq_low", "dial", dial_value, "0..1 (0.5 flat, -12..+12 dB)", optional=True),
        ),
        observes=(Observe(("mixer", "mic", "enabled"), "enabled"),),
        note="Issue #10111 (DJM / rekordbox MIC): the selected AUDIO IN with ON/OFF and LEVEL, echo "
        "cancellation, noise suppression and auto gain off, summed into the master bus ahead of the master "
        "volume and never into the headphone cue. mixer.mic.state reads off, live, permission_denied or "
        "no_input (GET /api/v1/performance/headphones/mic). Refused in Rust engine mode. Issue #10116: eq_high and "
        "eq_low are the MIC HI and LOW shelves (at the channel EQ corners), 0.5 flat, linear -12..+12 dB.",
    ),
    Verb(
        "mic_talkover",
        "mic_talkover",
        (
            _OPTIONAL_ENABLED_MIC,
            arg("mode", "enum", enum_value(MIC_TALKOVER_MODE_VALUES), "normal|advanced", optional=True),
            arg("level_db", "number", int_enum_value(MIC_TALKOVER_LEVEL_DB_VALUES), "-6|-12|-18|-24", optional=True),
        ),
        observes=(Observe(("mixer", "mic", "talkover", "enabled"), "enabled"),),
        note="Issue #10113 (DJM / XDJ-XZ TALK OVER): while the mic carries signal (RMS over 20 ms above -40 dBFS; "
        "attack 10 ms, hold 300 ms, release 500 ms) the non-mic master sum is ducked by level_db (default -18), "
        "or in advanced mode only its mid range (1 kHz peaking, Q 0.7). mode and level_db persist as settings; "
        "mixer.mic.talkover.engaged reads the detector. Does nothing while the mic is off.",
    ),
    Verb(
        "headphone_mono_split",
        "headphone_mono_split",
        (_ENABLED,),
        observes=(Observe(("mixer", "headphones", "mono_split"), "enabled"),),
        note="Issue #10092 (DJM / XDJ-XZ MONO SPLIT): in two_outputs mode the headphones hear the cue summed to "
        "mono on the left and the master summed to mono on the right, MIX setting the balance and LEVEL scaling "
        "both; false is STEREO (the default). One output and Split L/R ignore it; MAIN is never touched.",
    ),
    Verb("headphone_level", "headphone_level", (_UNIT,)),
    Verb(
        "headphone_booth_level",
        "headphone_booth_level",
        (_UNIT,),
        note="CUEOUT-13: BOOTH gain only; MAIN and HEADPHONE CUE are unchanged.",
    ),
    Verb(
        "booth_level",
        "booth_level",
        (_UNIT,),
        note="CUEOUT-12100: booth monitor gain; heard as-is when signal_mode is independent.",
    ),
    Verb(
        "booth_signal_mode",
        "booth_signal_mode",
        (arg("mode", "enum", enum_value(BOOTH_SIGNAL_MODE_VALUES), "off|follows_master|independent"),),
        note="CUEOUT-12100: off mutes the booth; follows_master scales it by the room master level.",
    ),
    Verb(
        "head_delay_ms",
        "head_delay_ms",
        (arg("value", "number", head_delay_ms_value, "0..500"),),
        note="CUEOUT-03: cue-monitor delay in milliseconds.",
    ),
    Verb(
        "headphone_alignment_mode",
        "headphone_alignment_mode",
        (arg("value", "enum", enum_value(HEADPHONE_ALIGNMENT_MODE_VALUES), "headphones_only|delay_all|hybrid"),),
        note="CUEOUT-14: how a measured cue/master offset is split; re-applies the last calibration.",
    ),
    Verb(
        "headphone_calibration_probe",
        "headphone_calibration_probe",
        (arg("value", "enum", enum_value(CALIBRATION_PROBE_VALUES), "chirp|click_train"),),
        note="CUEOUT-12692: calibration stimulus for the next run; refused while one is running.",
    ),
    Verb(
        "master_delay_ms",
        "master_delay_ms",
        (arg("value", "number", master_delay_ms_value, "0..1500"),),
        note="CUEOUT-14: room (MASTER) delay in milliseconds, the last node before the output.",
    ),
    Verb(
        "headphone_calibrate",
        "headphone_calibrate",
        (),
        note="CUEOUT-14: headless mic calibration; holds until applied or failed.",
    ),
    Verb(
        "headphone_calibrate_abort",
        "headphone_calibrate_abort",
        (),
        note="CUEOUT-14: stop an in-flight calibration; decks resume, nothing is applied.",
    ),
    # ----- browser, library and headphone outputs -----------------------
    Verb(
        "browser_select_playlist",
        "browser_select_playlist",
        (
            arg("playlist_id", "text", text_value),
            arg("stable_id", "text", text_value, "also select and scroll to this track", optional=True),
        ),
        observes=(Observe(("browser", "playlist"), "playlist_id"),),
        note="LIBUX/PLAYLIST: selected pane; confirmed against mirror browser.playlist.",
    ),
    Verb(
        "browser_deselect_playlist",
        "browser_deselect_playlist",
        (),
        observes=(Observe(("browser", "playlist"), NULL),),
        note="PARITY: return the active pane to a blank list (no playlist), the state the browser starts in.",
    ),
    Verb(
        "browser_related",
        "browser_related",
        (arg("active", "bool", bool_value, "true: show the Related tab, false: leave it"),),
        note="LIBUX-10046: show or leave the library's Related tab.",
    ),
    Verb(
        "browser_related_criteria",
        "browser_related_criteria",
        (
            arg("bpm_percent", "int", related_bpm_percent_value, "1..20", optional=True),
            arg("key", "bool", bool_value, "true|false", optional=True),
            arg("genre", "bool", bool_value, "true|false", optional=True),
            arg("color", "bool", bool_value, "true|false", optional=True),
            arg("rating", "bool", bool_value, "true|false: equal or higher", optional=True),
            arg("mytag", "bool", bool_value, "true|false", optional=True),
            arg("artist", "bool", bool_value, "true|false", optional=True),
        ),
        note="LIBUX-10046: edit Related Tracks criteria, e.g. browser_related_criteria artist=true bpm_percent=4.",
    ),
    Verb(
        "browser_related_criteria_reset",
        "browser_related_criteria_reset",
        (),
        note="LIBUX-10046: restore the default Related criteria (bpm 6 percent, key, genre).",
    ),
    Verb(
        "browser_tree_search",
        "browser_tree_search",
        (arg("query", "text", text_value, "playlist or folder name fragment"),),
        note="LIBM-87: filter the playlist tree by name, as its search box does; the tree itself is unchanged.",
    ),
    Verb(
        "browser_tree_search_clear",
        "browser_tree_search_clear",
        (),
        note="LIBM-87: clear the playlist tree search; the tree shows its earlier open state and selection.",
    ),
    Verb(
        "browser_prev_track",
        "browser_step_selection",
        (),
        fixed=(("delta", -1),),
        note="LIBUX (issue #9744): the pane tab's previous button; selection up one row (last row when none), "
        "clamped; read it back as browser.selected_row.",
    ),
    Verb(
        "browser_next_track",
        "browser_step_selection",
        (),
        fixed=(("delta", 1),),
        note="LIBUX (issue #9744): the pane tab's next button; selection down one row (first row when none), "
        "clamped; read it back as browser.selected_row.",
    ),
    Verb(
        "tag_list_add",
        "tag_list_add",
        (arg("stable_ids", "text", _stable_ids_value, "id[,id...]"),),
        note="Issue #10028: Add to Tag List from the browser (the row menu's path), comma-separated ids; "
        "the browser calls POST /api/v1/taglist/items and its rail badge follows. Without a browser use "
        "opendj taglist add.",
    ),
    Verb(
        "browser_type_ahead",
        "browser_type_ahead",
        (arg("prefix", "text", text_value, "title prefix"),),
        note="LIBM-82b (issue #12317): jump the selection to the next visible row whose title starts with "
        "prefix; the search and filters stay. A repeated single letter cycles; no match is refused.",
    ),
    Verb(
        "library_filter",
        "library_filter",
        (),
        fixed=(("op", "get"),),
        note="LIBUX (issue #10043): read the mounted pane's Track Filter bar state; it is browser.filter "
        "in the returned state.",
    ),
    Verb(
        "library_filter_set",
        "library_filter",
        (arg("state", "json", json_object_value, "JSON object"),),
        fixed=(("op", "set"),),
        note="LIBUX (issue #10043): replace the Track Filter bar state, e.g. library_filter_set "
        '\'{"bpm":{"min":120,"max":128},"suspended":false}\'. An unknown field or BPM min above max '
        "is refused.",
    ),
    Verb("headphone_outputs_refresh", "headphone_outputs_refresh", ()),
    # CUEOUT-15: the mini-waveform click, without a pointer. It loads no deck
    # and moves no transport, so it is issuable while all four decks are busy
    # and while one of them is on air. `bpm` is the previewed track's own
    # tempo; supply it and the preview tempo-matches a playing master deck
    # when the setting is on and the match fits the preview pitch range.
    Verb(
        "preview_cue",
        "preview_cue",
        (
            arg("stable_id", "text", text_value),
            arg("ratio", "unit", unit_value, "0..1"),
            arg("bpm", "number", positive_number_value, "track BPM", optional=True),
        ),
        note="CUEOUT-15: play a library track on the cue bus from a point in it.",
    ),
    Verb(
        "preview_stop",
        "preview_stop",
        (),
        note="CUEOUT-15: stop the preview and release the decoded track; idempotent.",
    ),
    Verb("headphone_output_acquire", "headphone_output_acquire", ()),
    Verb("headphone_output_select", "headphone_output_select", (arg("device_id", "text", text_value),)),
    Verb(
        "headphone_master_select",
        "headphone_master_select",
        (arg("device_id", "text", text_value),),
        note="CUEOUT-09: pin AudioContext master sink.",
    ),
    Verb(
        "headphone_booth_select",
        "headphone_booth_select",
        (arg("device_id", "text", text_value),),
        note="CUEOUT-13: pin BOOTH to the room mix; an empty id unsets it.",
    ),
    Verb(
        "booth_select",
        "booth_select",
        (arg("device_id", "text", text_value),),
        note="CUEOUT-12100: pin the booth output device (mixer.booth.device_id).",
    ),
    Verb(
        "headphone_input_select",
        "headphone_input_select",
        (arg("device_id", "text", text_value),),
        note="CUEOUT-10: audio input; default is never a headphone/HFP mic.",
    ),
    Verb(
        "output_mode",
        "output_mode",
        (arg("mode", "enum", enum_value(OUTPUT_MODE_VALUES), "practice|two_outputs|split_cable"),),
        note=(
            "CUEOUT-01/02: practice blends PFL into the main output; two_outputs is "
            "MAIN+CUE devices; split_cable is master L / cue R on one device."
        ),
    ),
    Verb(
        "midi_takeover_mode",
        "midi_takeover_mode",
        (arg("mode", "enum", enum_value(MIDI_TAKEOVER_MODE_VALUES), "pickup|jump"),),
        note="IOPIN-06: pickup holds a MIDI dial until the hardware crosses the software value.",
    ),
    Verb(
        "midi_displaced_warning",
        "midi_displaced_warning",
        (_ENABLED,),
        note="PVPIN-12193: the orange warning while a MIDI knob or slider stays displaced; true turns it back on.",
    ),
    Verb("midi_learn_retry", "midi_learn_retry", ()),
    Verb("midi_learn_cancel", "midi_learn_cancel", ()),
    Verb(
        "analysis_source",
        "analysis_source",
        (
            arg(
                "feature",
                "enum",
                enum_value(ANALYSIS_SOURCE_FEATURES),
                "beatgrid|key|waveform|loudness|vocal|phrase",
            ),
            arg("source", "enum", enum_value(ANALYSIS_SOURCE_VALUES), "rekordbox|own"),
        ),
        note="PARITY-02: rbx-vs-own analysis source A/B per feature.",
    ),
    Verb(
        "auto_play_two_track",
        "auto_play_two_track",
        (_ENABLED,),
        note="TOPVIEW-06: two-track AutoPlay keeps the set on decks 1 and 2.",
    ),
    Verb(
        "set_perf_view",
        "set_perf_view",
        (arg("view", "enum", enum_value(PERF_VIEW_VALUES), "waveform|list|phase-scope|phase-meter"),),
        note="TOPVIEW-01..03: the top bar's view icons; what the wavestack area shows.",
    ),
    Verb(
        "set_deck_layout",
        "set_deck_layout",
        (arg("layout", "enum", enum_value(DECK_LAYOUT_VALUES), "two-deck|four-deck"),),
        note="Issue #12204: the top bar's 2-deck toggle; read back as ui.deck_layout.",
    ),
    Verb(
        "toggle_large_library",
        "toggle_large_library",
        (),
        note="Issue #9432: right Option's large library toggle; read back as ui.large_library.",
    ),
    Verb(
        "gig_leave_choose",
        "gig_leave_choose",
        (arg("choice", "enum", enum_value(GIG_LEAVE_CHOICE_VALUES), "return|go|keep"),),
        note="GIGLEAVE-16473: answer the leave modal Gig opens for a navigation while a deck plays; "
        "read back as gig_leave.pending and gig_leave.kept_playing.",
    ),
    Verb(
        "show_pads",
        "show_pads",
        (_ENABLED,),
        note="TOPVIEW-04: the top bar's PAD button; show or hide the performance-pad rows.",
    ),
    Verb(
        "set_lyrics_global",
        "set_lyrics_global",
        (arg("enabled", "bool", bool_value, "on|off|true|false"),),
        note="Issue #13057: the top bar's LYR master switch for every lyric overlay; persists lyrics_global "
        "only, so set_waveform_overlay lyrics and the other lyric prefs keep their own state.",
    ),
    Verb(
        "key_nudge_step",
        "key_nudge_step",
        (arg("step", "enum", enum_value(("semitone", "tone", "scale", "camelot")), "semitone|tone|scale|camelot"),),
        note="DECKGAP-7691b: the key nudge arrows' step size, shared by every deck (camelot = one fifth).",
    ),
    Verb(
        "track_load_reset",
        "track_load_reset",
        tuple(arg(item, "bool", bool_value, "true|false") for item in ("level", "stems", "eq", "trim", "filter")),
        note="DECKGAP-7691: which mixer values return to neutral when a track loads (all five, every deck).",
    ),
    Verb(
        "reset_deck_now",
        "reset_deck_now",
        (
            _DECK,
            arg("parts", "reset_parts", reset_parts_value, "level,stems,eq,trim,filter", optional=True),
        ),
        note="DECKGAP-7691h: the reset panel's Reset now; apply the ticked resets (or the named parts) to this deck at once.",
    ),
    Verb(
        "auto_play_next_arm",
        "auto_play_next_arm",
        (
            arg(
                "intent",
                "enum",
                enum_value(TRANSITION_INTENT_VALUES),
                "smooth|energy_up|wind_down|showy|vocals_clean",
                optional=True,
            ),
            arg("out_deck", "deck", deck_value, "1-4", optional=True),
            arg("in_deck", "deck", deck_value, "1-4", optional=True),
            arg("from_ms", "number", number_value, "ms on the outgoing track", optional=True),
        ),
        note="AGENT-48: plan the next transition from the live position; the fixed loop runs when no plan is eligible. "
        "AGENT-50: out_deck, in_deck and from_ms plan out of that deck around that point (no fallback).",
    ),
    Verb("auto_play_next_cancel", "auto_play_next_cancel", ()),
    Verb(
        "auto_play_decide_now",
        "auto_play_decide_now",
        (),
        note="AUTOPLAN-06: AutoPlay decides now rather than at its target; read autoplay_decision on the mirror.",
    ),
    Verb(
        "auto_play_next_intent",
        "auto_play_next_intent",
        (
            arg(
                "intent", "enum", enum_value(TRANSITION_INTENT_VALUES), "smooth|energy_up|wind_down|showy|vocals_clean"
            ),
            arg("bars", "int", positive_int_value, "1..64, the wished length", optional=True),
            arg("style", "text", text_value, "a style name from opendj dj styles, e.g. bass_swap_blend", optional=True),
        ),
        note="The AutoPlay menu Intent selector: set the next planned transition's intent without arming. "
        "AUTOPLAY-16291: bars and style are a person's wish for the next transition ('16 bars, swap the bass': "
        "bars=16 style=bass_swap_blend); the planner takes it when the pair can play it, and the wish is spent "
        "when that plan ends. Leaving both out clears an earlier wish.",
    ),
    Verb(
        "autoplay_verdict",
        "autoplay_verdict",
        (
            arg("out", "text", text_value, "outgoing stable_id"),
            arg("in", "text", text_value, "incoming stable_id"),
            arg("verdict", "enum", enum_value(AUTOPLAY_VERDICT_VALUES), "good|meh|bad"),
        ),
        note="ADR-0139: the AutoPlay menu's one-tap verdict on how the out -> in transition sounded. "
        "Pure logging, the planner never reads it; opendj dj verdict is the HTTP twin.",
    ),
    Verb(
        "auto_play_early",
        "auto_play_early",
        (
            arg("enabled", "bool", bool_value, "true|false", optional=True),
            arg("decide_after_s", "number", number_value, "seconds on the master", optional=True),
        ),
        note="AUTOPLAN-01: AutoPlay's early planning and its soft target; the AutoPlay menu's twin.",
    ),
    Verb(
        "pins_show_other_users",
        "pins_show_other_users",
        (),
        note="UI contract only: community pin sync has no channel yet.",
    ),
    Verb(
        "library_panels",
        "library_panels",
        (
            arg("panel", "enum", enum_value(PANEL_VALUES), "next|recommended"),
            arg("collapsed", "bool", bool_value, "true|false"),
        ),
    ),
    Verb(
        "library_panels_toggle",
        "library_panels_toggle",
        (arg("collapsed", "bool", bool_value, "true|false", optional=True),),
        note="LIBUX-02: the combined Next/Recommended chevron; omit collapsed to flip it.",
    ),
    Verb(
        "library_single_column",
        "library_single_column",
        (arg("enabled", "bool", bool_value, "true|false", optional=True),),
        note="LIBUX (issue #9743): the browser's single-column button; hides the playlist tree so the track "
        "table fills the width, and persists. Omit enabled to flip it; read it back as "
        "library_panels.single_column.",
    ),
    Verb(
        "library_split_column",
        "library_split_column",
        (arg("enabled", "bool", bool_value, "true|false", optional=True),),
        note="LIBUX (issue #9754): the browser's split-column button; two track tables side by side, each on its "
        "own pane with its own source, sort and selection, and persists. Omit enabled to flip it; read it back "
        "as library_panels.split_column.",
    ),
    Verb(
        "library_mytag_pane",
        "library_mytag_pane",
        (arg("enabled", "bool", bool_value, "true|false", optional=True),),
        note="LIBUX (issue #10026): the browser's My Tag pane toggle; docks the tag checkboxes right of the "
        "track table, and persists. Omit enabled to flip it; read it back as library_panels.mytag_pane. "
        "Tags themselves are written with POST /api/v1/mytags/assignments.",
    ),
    Verb(
        "deck_autocue",
        "deck_autocue",
        (_ENABLED,),
        observes=(Observe(("deck_autocue",), "enabled"),),
        note="DECKCTL-6235: the AU switch; a fresh load parks at its first memory cue, else its first beat.",
    ),
    Verb(
        "color_fx",
        "color_fx",
        (
            arg("deck", "deck", deck_or_all_value, "1-4|all"),
            arg("effect", "enum", enum_value(COLOR_FX_EFFECT_VALUES), "filter|space|echo|crush|next", optional=True),
            arg("echo_beats", "number", number_enum_value(COLOR_FX_ECHO_BEAT_VALUES), "0.25|0.5|0.75|1", optional=True),
            arg("value", "dial", dial_value, "0..1|clock", optional=True),
        ),
        note="COLORFX-01..05: pick what the channel color knob plays (FILTER, SPACE reverb or a "
        "beat-synced dub ECHO timed to the deck tempo, or SNDCOL-10655 CRUSH: bit depth and sample rate drop "
        "counterclockwise, clockwise a fixed crush through a rising high-pass), the echo division in beats, and "
        "optionally the knob itself (0.5 = center, exactly dry). Sticky across track loads; "
        "the mirror's color_fx carries it per deck. Refused in Rust engine mode. "
        "COLORFX-8341: effect=next cycles FILTER, SPACE, ECHO, CRUSH; switching effect removes the "
        "old one and returns the knob to 12 o'clock unless value is given. DIALCLOCK-8341: "
        "value takes a clock time (9 o'clock = 0.1667, 12 = centre, 3 o'clock = 0.8333; "
        "the dial runs 7:30 to 4:30). COLORFX-13: deck=all puts one effect on channels 1 to 4 "
        "(rekordbox single mode); each channel follows the switch rule; value and effect=next "
        "are refused with deck=all.",
    ),
    Verb(
        "beat_fx",
        "beat_fx",
        (
            arg("target", "enum", enum_value(BEAT_FX_TARGET_VALUES), "1|2|3|4|master", optional=True),
            arg("effect", "enum", enum_value(BEAT_FX_EFFECT_VALUES), "|".join(BEAT_FX_EFFECT_VALUES), optional=True),
            arg(
                "beats",
                "number",
                fraction_enum_value(BEAT_FX_BEAT_VALUES + BEAT_FX_TRIPLET_BEAT_VALUES),
                "1/16..16, or 1/12..4 with triplet=true",
                optional=True,
            ),
            arg("triplet", "bool", bool_value, "true|false (default false)", optional=True),
            arg("time_ms", "number", number_value, "1..4000 ms, not with beats", optional=True),
            arg("level", "dial", dial_value, "0..1", optional=True),
            arg("enabled", "bool", bool_value, "true|false", optional=True),
            arg("quantize", "bool", bool_value, "true|false", optional=True),
        ),
        note="BEATFX-12: the channel-select beat FX unit (DELAY, ECHO, SPIRAL, HELIX, FILTER, ROLL, CRUSH and the "
        "rest of the beat FX registry; one with no kernel on main is refused by name). The mirror "
        "beat_fx field reports effect and division. Refused while fx.beat_rack is off, and in "
        "Rust engine mode. BEATFX-10001: time_ms sets a free TIME (1..4000 ms, the effect's catalog "
        "range) for the delay family; time_ms and beats in one command are refused, and beats again "
        "returns to synced timing. BEATFX-10016: triplet=true takes beats from the triplet set "
        "1/12, 1/6, 1/3, 2/3, 4/3, 8/3, 4 (12/3), written as a/b; a duple-only beats with triplet=true "
        "is refused, and the unit refuses triplet until the triplet kernels are wired.",
    ),
    Verb(
        "beat_fx_release",
        "beat_fx_release",
        (
            arg("held", "bool", bool_value, "true|false"),
            arg("beats", "number", number_enum_value(BEAT_FX_BEAT_VALUES), "1/16..16", optional=True),
            arg("kind", "enum", enum_value(BEAT_FX_RELEASE_KIND_VALUES), "echo", optional=True),
        ),
        observes=(Observe(("beat_fx", "release_held"), "held"),),
        note="BEATFX-12: hold (held=true) or let go of Release FX, an echo of the beat FX target "
        "while the dry cuts; holding twice or letting go unheld is refused. The mirror beat_fx "
        "field reports release_held. Refused while fx.beat_rack is off, and in Rust engine mode.",
    ),
    Verb(
        "echo_out",
        "echo_out",
        (
            _DECK,
            arg("beats", "number", number_enum_value(ECHO_OUT_BEAT_VALUES), "1|2|4|8, default 2", optional=True),
            arg(
                "division",
                "number",
                number_enum_value(COLOR_FX_ECHO_BEAT_VALUES),
                "0.25|0.5|0.75|1, default 0.5",
                optional=True,
            ),
            arg("at", "int", int_value, "bar number to exit on", optional=True),
        ),
        note="FXTRANS-01: leave the deck on its echo tail. The color ECHO send opens over <beats>, the "
        "dry and the echo input close on the exit downbeat (the first bar line at or after <beats>, "
        "or bar <at>), the deck pauses and the tail rings out on the master; the color effect and "
        "knob return after the tail. The mirror's echo_out carries state idle|sending|tail, exit_bar "
        "and division per deck. ECHO_OUT_NO_TEMPO with no BPM, ECHO_OUT_ACTIVE while one runs. "
        "Refused in Rust engine mode.",
    ),
    Verb("show_stems", "show_stems", (_ENABLED,), note="DECKUX-19: per-stem mini-waveforms under the deck wavestack."),
    Verb(
        "wave_eq_reflect",
        "wave_eq_reflect",
        (_ENABLED,),
        note="WAVE-EQ-5230: deck waveforms follow the engine-reported EQ/filter gains.",
    ),
    Verb(
        "mixer_stems",
        "mixer_stems",
        (_ENABLED,),
        note="The mixer's S button: VOCAL/INST/BASS dials beside HI/MID/LOW and DRUMS beside FILTER "
        "on every channel with stems; read back as ui.mixer_stems.",
    ),
    Verb(
        "link_tempo",
        "link_tempo",
        (_ENABLED,),
        note="LINK-10/11: join or leave the Ableton Link session through a Carabiner sidecar on "
        "localhost; the master deck follows session tempo changes and leads its own. "
        "Refused while the link.tempo_sync flag is off (it is off by default).",
    ),
    Verb(
        "link_role",
        "link_role",
        (arg("role", "enum", enum_value(("on_air", "following")), "on_air|following"),),
        note="LINK-20 (B2B Link): take the ON AIR role (the session follows this laptop's master "
        "deck and its bar 1) or drop to FOLLOWING; the B2B panel's Take over button.",
    ),
    Verb(
        "link_session",
        "link_session",
        (_ENABLED,),
        note="LINK-20 (B2B Link): the B2B panel's JOIN / LEAVE. true joins LINK if needed and "
        "starts the phase session (tempo AND bar shared, startLinkSession); false stops it "
        "and leaves LINK. LINK alone (link_tempo) stays tempo-only.",
    ),
    Verb(
        "link_arm",
        "link_arm",
        (
            _DECK,
            arg("armed", "bool", bool_value, "true|false"),
            arg("play_now", "bool", bool_value, "true|false", optional=True),
        ),
        note="LINK-22 (B2B Link): arm a quantized play that starts the deck on the next Link "
        "session bar (quantum 4), or cancel it; the deck badge counts 4-3-2-1. Refused "
        "unless this laptop is connected to a Link session. LINK-115: an arm is bounded "
        "(two bars plus 1 s); past that it plays now and the mirror's link_session.last_arm "
        "says why. armed=false play_now=true drops an armed start and plays now (Shift+click).",
    ),
    Verb(
        "autoplay",
        "autoplay",
        (
            _ENABLED,
            arg("by_user", "bool", bool_value, "true|false", optional=True),
        ),
        observes=(Observe(("autoplay_enabled",), "enabled"),),
        note="AGENT-20: the AutoPlay switch; the mirror's autoplay_armed says if it will hand off. "
        "PLAY-18: off is refused unless by_user is true (a person asked).",
    ),
    Verb(
        "autoplay_set",
        "autoplay_set",
        (
            arg("playlist_id", "text", text_value),
            arg("set_id", "int", positive_int_value),
        ),
        note="AUTOPLAY-16274: Auto DJ plays exactly this Set (GET /api/v1/playlists/{id}/sets), in "
        "the Set's order, and stops at its end; the pane no longer feeds it until Auto DJ is turned "
        "off. Turns Auto DJ on. Then load and play the Set's first entry on a deck.",
    ),
    Verb(
        "dial_select",
        "dial_select",
        (arg("control", "text", text_value, "1:low|2:fader|crossfader|none"),),
        note="DIALQ-16568: select one dial or fader as a plain click does; none clears the selection.",
    ),
    Verb(
        "dial_queue",
        "dial_queue",
        (
            arg("control", "text", text_value, "1:low|2:fader|crossfader"),
            arg("digit", "int", int_enum_value(DIAL_DIGIT_VALUES), "1..9 (1 = 0, 5 = centre, 9 = full)"),
            arg("at", "enum", enum_value(DIAL_QUEUE_AT_VALUES), "now|beat|bar|phrase"),
            arg("in_beats", "int", positive_int_value, "start N master beats from now", optional=True),
        ),
        note="DIALQ-16568: glide one control to a digit position over the move length, now or at the "
        "next master beat, bar or 4-bar phrase (in_beats wins); seconds when the master has no grid.",
    ),
    Verb(
        "dial_cancel",
        "dial_cancel",
        (arg("control", "text", text_value, "1:low|2:fader|crossfader"),),
        note="DIALQ-16568: stop a queued or running move on one control.",
    ),
    Verb(
        "set_deck_number_art",
        "set_deck_number_art",
        (arg("mode", "enum", enum_value(DECK_NUMBER_ART_VALUES), "off|halo|glow|tinted"),),
        note="ARTNUM-9649: deck number outline over each deck's artwork; default off. "
        "ARTNUM-11719: glow and tinted take a colour sampled from the artwork.",
    ),
    Verb(
        "set_waveform_design",
        "set_waveform_design",
        (
            arg(
                "design",
                "enum",
                enum_value(WAVEFORM_DESIGN_VALUES),
                "auto|tri-band|mono|line|blocks|rgb",
                optional=True,
            ),
            arg("height", "enum", enum_value(WAVE_HEIGHT_VALUES), "full|half", optional=True),
        ),
        note="WAVEQS-11733: height full mirrors the deck waveform, half draws it single-sided from the bottom "
        "baseline (CDJ style); name it alone as height=half. The page refuses a call with neither.",
    ),
    Verb(
        "set_waveform_overlay",
        "set_waveform_overlay",
        (
            arg(
                "overlay",
                "enum",
                enum_value(WAVEFORM_OVERLAY_VALUES),
                "|".join(WAVEFORM_OVERLAY_VALUES),
            ),
            arg("enabled", "bool", bool_value, "true|false (the switch overlays)", optional=True),
            arg(
                "value",
                "enum",
                enum_value(WAVE_GRID_LINES_VALUES),
                "beats_bars|bars|off (grid_lines only)",
                optional=True,
            ),
        ),
        note="WAVEQS-8348e: the waveform quick-settings popover's switches: sections, lyrics on the waveform, "
        "lyrics while hover-scrubbing, the radial jog waveform, hot cue, memory cue and loop markers (#10248). "
        "WAVEQS-11734: vocal_lane shows or hides the blue vocal bars. "
        "DECKUX-16564: click_beats and click_phrases show or hide the master click track's beat and phrase lines. "
        "WAVEQS-11736: grid_lines takes value=beats_bars|bars|off (beat and bar lines, bar lines only, none), "
        "as in: set_waveform_overlay grid_lines value=bars.",
    ),
    Verb(
        "ui-pref",
        "ui_pref",
        (
            arg("id", "text", text_value, "a Settings catalog id, e.g. library_density"),
            arg("value", "text", _ui_pref_value, "true|false, a number, or an enum option"),
        ),
        note="Issue #10204: sets any implemented boolean, enum or number Settings catalog entry through the "
        "same path the Settings overlay uses. The id is a Settings catalog id (apps/webui/frontend/src/lib/"
        "settings/catalog.ts); an unknown, unimplemented or link/path/multi entry, an enum value outside its "
        "options, or a number outside min..max is refused with the reason. The waveform quick-settings rows "
        "keep their own verbs; ui-pref is the twin for every other row, as in: ui-pref library_density compact.",
    ),
    Verb(
        "set_wave_zoom",
        "set_wave_zoom",
        (
            arg("zoom", "enum", enum_value(WAVE_ZOOM_VALUES), "4|8|16|32|64|whole (bars across the row)"),
            arg("deck", "deck", deck_value, "1-4", optional=True),
        ),
        note="WAVEZOOM-6802: main waveform zoom; deck only matters while the zoom is unlinked.",
    ),
    Verb(
        "wave_zoom_step",
        "wave_zoom_step",
        (
            arg("direction", "enum", enum_value(WAVE_ZOOM_DIRECTION_VALUES), "in|out"),
            arg("deck", "deck", deck_value, "1-4", optional=True),
        ),
        note="WAVEZOOM-6802b: one ladder step, as Ctrl/Cmd-wheel, pinch and the [ ] keys do.",
    ),
    Verb(
        "set_wave_zoom_options",
        "set_wave_zoom_options",
        (
            arg("playhead", "enum", enum_value(WAVE_ZOOM_PLAYHEAD_VALUES), "elastic|center"),
            arg("linked", "bool", bool_value, "true|false"),
        ),
        note="WAVEZOOM-6802c/06: playhead glide when zoomed out; one zoom for all decks or one each.",
    ),
    Verb(
        "set_skin",
        "set_skin",
        (
            arg("ui_skin", "enum", enum_value(UI_SKIN_VALUES), "default|mono-dev|light|green-room|practice-ddj-flx4"),
            arg("wave_palette", "enum", enum_value(WAVE_PALETTE_VALUES), "auto|rekordbox|legacy|mono|blue"),
            arg("wave_split_master", "enum", enum_value(WAVE_SPLIT_MASTER_VALUES), "auto|on|off"),
        ),
        note="Skin preview: chrome skin, waveform palette and split master waveform in one call. "
        "wave_split_master is opt-in: auto = off on every skin (mirrored rows), on = split.",
    ),
    Verb(
        "set_layout_preset",
        "set_layout_preset",
        (
            arg("surface", "enum", enum_value(LAYOUT_SURFACE_VALUES), "performance|library"),
            arg(
                "preset",
                "enum",
                enum_value(LAYOUT_PRESET_VALUES),
                "auto|deck-grid|replica-desk|library-first|crate-desk|three-panel",
            ),
        ),
        note="Issue #10199: any skin runs any surface preset; auto follows the skin's layout. "
        "The bus refuses a preset of the other surface with the allowed list; read back as "
        "ui.layout (effective) and ui.layout_override (stored).",
    ),
    Verb(
        "set_layout_size",
        "set_layout_size",
        (
            arg("region", "enum", enum_value(LAYOUT_REGION_VALUES), "browser.tree"),
            arg("px", "number", layout_px_value, "220..520"),
        ),
        observes=(Observe(("layout", "regions", "{region}", "px"), "px"),),
        note="DL-2 (#9429): a layout region's size in CSS px, as dragging its handle does. "
        "Out of range is refused with the allowed range, never clamped.",
    ),
    Verb(
        "reset_layout",
        "reset_layout",
        (arg("region", "enum", enum_value(LAYOUT_REGION_VALUES), "browser.tree", optional=True),),
        note="DL-2 (#9429): restore one region's skin default size, or every region when none is named.",
    ),
    Verb(
        "grid_edit",
        "grid_edit",
        (
            _DECK,
            arg("edit", "grid_edit", grid_edit_value, "adjust|shift|<offset_ms>[:<beats>]"),
        ),
        note="GRIDEDIT-6235d: nudge the loaded track's stored grid (ms, plus whole beats) or reset "
        "the adjust or shift part; the same queue the deck's grid buttons use. "
        "BEATGRID-13519: a constant-tempo override at a served anchor is "
        "`opendj track grid-edit <stable_id> bpm <bpm> <anchor_t>` (PUT /grid-edit), not a bus verb.",
    ),
    Verb("feedback_mark", "feedback_mark", (arg("vote", "enum", enum_value(VOTE_VALUES), "bad|good|great"),)),
    # RESCUE-01 HTTP parity (not command-bus verbs):
    #   opendj api GET /api/v1/performance/rescue-snapshots/latest
    #   opendj api POST /api/v1/performance/rescue-snapshots --json @snapshot.json
    # AUDIO-DEVICE-01 HTTP parity (issue #923, not command-bus verbs):
    #   opendj audio_output_health
    #   opendj audio_switch_output --confirm
    #   opendj api GET /api/v1/audio/output-health
    #   opendj api POST /api/v1/audio/switch-output
    # AUDIO-DEVICE-05 HTTP parity (Reconnect speaker, not a command-bus verb):
    #   opendj audio_reconnect_speaker --confirm
    #   opendj api POST /api/v1/audio/reconnect-speaker
    # PERFREADOUT-12579 HTTP parity (top-bar perf card rows, read-only):
    #   opendj perf_readouts
    #   opendj api GET /api/v1/performance/telemetry/readouts
    # LINK-12/14 B2B HTTP parity (link_role is the bus verb above; it POSTs the route via the page):
    #   opendj link_clock                      -> GET /api/v1/link/clock (apps/opendj_cli/link_cli.py)
    #   opendj link_transports                 -> GET /api/v1/link/transports (LINK-32, same file)
    #   opendj link_continuity [since=N] [limit=M] -> GET /api/v1/link/continuity (B2BSLO-05, same file)
    #   opendj b2b_multicast                   -> GET /api/v1/b2b/multicast (B2BMCAST-05, network blocks Link?)
    #   opendj link_relay                      -> GET /api/v1/link/relay (B2BRELAY-04, Link relay status)
    #   opendj b2b_peer [--overview]           -> GET /api/v1/b2b/peer/now-playing (LINK-26, PEER row)
    #   opendj b2b_pair status|invite|cancel|accept <code>|forget -> /api/v1/b2b/{pairing,invite,accept} (B2BPAIR-01..03)
    #   opendj b2b_internet status|invite|cancel|accept <code>|door GET|POST <path> [json]|forget
    #                                          -> /api/v1/b2b/internet* (B2BNET-02..05, pair over the internet relay)
    #   opendj b2b_nearby list|accepting on|off|ask <id>|cancel|requests|accept <rid>|decline <rid>|reconnect <id>
    #                                          -> /api/v1/b2b/nearby* (B2BNEAR-02..05, Nearby list + Accept prompt)
    #   opendj b2b_demo status|start [speed=X] [start-at=S]|stop -> /api/v1/b2b/demo (B2BDEMO-04)
    #   opendj b2b_shout list|presets|send <preset> [--stable-id X]|reply <id> up|wait|down|dismiss|ack <id>
    #                                          -> /api/v1/b2b/shout* (LINK-29..31, shout bubbles)
    #   opendj b2b_usb shares|share ID|unshare ID|peer|library|fetch TRACK|cache [--clear]
    #                                          -> /api/v1/b2b/usb/* (VUSB-08, virtual USB; apps/opendj_cli/b2b_usb_cli.py)
    #   opendj b2b_cursor peer|own|send <anchor> <fx> <fy> <vx> <vy> [hidden]
    #                                          -> /api/v1/b2b/cursor* (B2BCURSOR-01..03, peer cursor overlay)
    #   opendj b2b_room [speakers on|off]     -> GET /api/v1/b2b/room, PUT /api/v1/b2b/speakers (B2BROOM-01..03)
    #   opendj b2b_partner_audio [send on|off|receive on|off|gain X] -> GET/PUT /api/v1/b2b/partner-audio (B2BAUDIO-06)
    #   opendj b2b_booth state|start [this|partner]|open|close|op <json>|grab|release|yield|refuse <unit>|loop-off <deck>|onair <side>
    #                    |control <unit> <ctl> <v>|lock-half on|off|audio-laptop inviter|joiner|two-outputs on|off|log|transfer|quality|quality-clear
    #                                          -> /api/v1/b2b/booth* (B2BBOOTH-18, shared booth; apps/opendj_cli/b2b_booth_cli.py)
    #   opendj api PUT /api/v1/b2b/peer --json '{"url":"http://127.0.0.1:17711"}'   (LINK-25, panel SET)
    #   opendj api POST /api/v1/link/role --json '{"role":"on_air"}'   (route only, no page force)
    #   opendj api POST /api/v1/link/beat --json '{"beat":0,"at_link_us":N,"force":true}'
    # FB-20 HTTP parity (issue #4085, not command-bus verbs):
    #   opendj feedback comments summary
    #   opendj api GET /api/v1/feedback/comments/summary
    # ----- safety loop and hot cues -------------------------------------
    Verb("safety_loop_save", "safety_loop_save", (_DECK,)),
    Verb("safety_loop_arm", "safety_loop_arm", (_DECK, arg("armed", "bool", bool_value, "true|false"))),
    Verb("safety_loop_clear", "safety_loop_clear", (_DECK,)),
    Verb(
        "hot_cue_save",
        "hot_cue_save",
        (
            _DECK,
            _SLOT,
            arg("in_ms", "number", number_value),
            arg("revision", "text", text_value),
            arg("comment", "text", text_value, optional=True),
            # HOTCUE-LOOP-01: a loop hot cue's end, named: `... out_ms=31875`.
            arg("out_ms", "number", number_value, optional=True),
        ),
    ),
    Verb("hot_cue_clear", "hot_cue_clear", (_DECK, _SLOT, arg("revision", "text", text_value))),
    Verb(
        "hot_cue_restore",
        "hot_cue_restore",
        (
            _DECK,
            _SLOT,
            arg("revision", "text", text_value),
            arg("reversal_id", "text", text_value),
        ),
    ),
    # CUES-15649: rekordbox MEMORY (no in_ms: the engaged loop or the playhead) and DELETE.
    Verb(
        "memory_cue_add",
        "memory_cue_add",
        (
            _DECK,
            arg("in_ms", "int", non_negative_int_value, "ms; omit for the playhead or engaged loop", optional=True),
            arg("out_ms", "int", non_negative_int_value, "ms; stores a memory loop", optional=True),
        ),
    ),
    Verb("memory_cue_delete", "memory_cue_delete", (_DECK, arg("in_ms", "int", non_negative_int_value, "ms"))),
    # CUES-16920: rekordbox cue list convert, `opendj hot_cue_to_memory 1 A <rev>`, `opendj memory_cue_to_hot_cue 1 9000 C`.
    Verb("hot_cue_to_memory", "hot_cue_to_memory", (_DECK, _SLOT, arg("revision", "text", text_value))),
    Verb(
        "memory_cue_to_hot_cue",
        "memory_cue_to_hot_cue",
        (
            _DECK,
            arg("in_ms", "int", non_negative_int_value, "ms"),
            _SLOT,
            arg("replace", "bool", bool_value, "true|false: overwrite an occupied slot", optional=True),
        ),
    ),
    Verb(
        "hot_cue_trigger",
        "hot_cue_trigger",
        (_DECK, _SLOT, arg("held", "bool", bool_value, "true|false: SLIP pad press|release", optional=True)),
    ),
    Verb(
        "hot_cue_hold",
        "hot_cue_trigger",
        (_DECK, _SLOT),
        fixed=(("held", True),),
        note="#9970: with SLIP armed, plays from the cue while held; end with hot_cue_release, "
        "and the deck returns to where the track would have been. Without SLIP it is a plain trigger.",
    ),
    Verb("hot_cue_release", "hot_cue_trigger", (_DECK, _SLOT), fixed=(("held", False),)),
    # CUES-10639: the deck loop menu's Set active / Clear active flag.
    Verb(
        "active_memory_loop",
        "active_memory_loop",
        (
            _DECK,
            arg("in_ms", "number", number_value),
            arg("out_ms", "number", number_value),
            arg("active", "bool", bool_value, "true|false"),
        ),
        note="Flag or clear the track's one active memory loop, then refresh cues "
        "and arm or disarm the matching safety slot, as the loop menu does.",
    ),
    # CUES-10013: rekordbox CALL < / >, `opendj memory_cue_call 1 next`.
    Verb(
        "memory_cue_call",
        "memory_cue_call",
        (
            _DECK,
            arg("direction", "enum", enum_value(("prev", "next")), "prev|next"),
        ),
    ),
    # ----- technically-working overlay and pairing ----------------------
    Verb("tech_mode_toggle", "tech_mode_toggle", ()),
    Verb("tech_mode_peek", "tech_mode_peek", (arg("peeking", "bool", bool_value, "true|false"),)),
    Verb("tech_mode_opt_reveal", "tech_mode_opt_reveal", (arg("revealed", "bool", bool_value, "true|false"),)),
    Verb("tech_mode_eq_raised", "tech_mode_eq_raised", (arg("raised", "bool", bool_value, "true|false"),)),
    Verb(
        "tech_mode_edge_hover",
        "tech_mode_edge_hover",
        (
            arg("edge", "enum", enum_value(EDGE_VALUES), "top|left|right|bottom"),
            arg("hovered", "bool", bool_value, "true|false"),
        ),
    ),
    # ----- top bar Track information (i) overlay (TOPVIEW-05) -----------
    Verb("track_info_toggle", "track_info_toggle", ()),
    Verb(
        "mixer_placement",
        "mixer_placement",
        (arg("placement", "enum", enum_value(MIXER_PLACEMENT_VALUES), "center|sides"),),
        note="Where the mixer sits: one center column or mirrored halves beside the decks "
        "(#9371); read back as ui.mixer_placement.",
    ),
    Verb(
        "sampler_reveal",
        "sampler_reveal",
        (arg("mode", "enum", enum_value(SAMPLER_REVEAL_VALUES), "hover|hold_option"),),
        observes=(Observe(("sampler_reveal",), "mode"),),
        note="Issue #14912: how the edge sampler wakes; hold_option = only while Left Option is held "
        "(a loop drag still wakes it), hover = the pointer alone.",
    ),
    Verb("track_info_open", "track_info_open", (arg("stable_id", "text", text_value),)),
    Verb("track_info_close", "track_info_close", ()),
    Verb(
        "mixer_deck_pair_select",
        "mixer_deck_pair_select",
        (
            arg("pair", "enum", enum_value(MIXER_DECK_PAIR_VALUES), "1-3|2-4"),
            arg("deck", "deck", deck_value, "1-4, a deck in the pair", optional=True),
        ),
        note="FLX10-style deck pair select (#13228): with deck, select that deck of the pair; "
        "without, toggle between the pair's two decks. The other pair's selection is kept; "
        "read back as mixer_selection.selected.",
    ),
    Verb("oj_toggle", "oj_toggle", ()),
    Verb(
        "launch_skip",
        "launch_skip",
        (),
        note="LAUNCH-MON16: lift the launch screen now, as any key does; refused until the engine "
        "has answered. Read launch.phase (lifted) and launch.lift_reason (skipped).",
    ),
    Verb(
        "start_menu_choose",
        "start_menu_choose",
        (arg("mode", "enum", enum_value(START_MENU_MODE_VALUES), "|".join(START_MENU_MODE_VALUES)),),
        observes=(Observe(("start_menu", "chosen"), "mode"),),
        note="LAUNCH-MON16: open an app mode from the start menu, exactly as the top-bar mode "
        "dropdown does (library-management is Practice, music-player is Player). Refused when the "
        "menu is not showing; read start_menu.shown first.",
    ),
    Verb(
        "start_menu_skip_pref",
        "start_menu_skip_pref",
        (arg("on", "bool", bool_value, "true|false"),),
        observes=(Observe(("start_menu", "skip_pref"), "on"),),
        note="LAUNCH-MON16: ui-prefs start_menu_skip, the Settings row 'Skip the start menu': "
        "when true the app opens the last mode directly after the launch screen.",
    ),
    Verb(
        "oj_send",
        "oj_send",
        (
            arg("text", "text", text_value, "the message, quoted"),
            arg("hold_all", "bool", bool_value, "true|false", optional=True),
        ),
        note="Type and send a message in the OJ panel, as a person does (#15164); opens the panel "
        "first. Refused while OJ is answering or an action is held. Read the reply from "
        "oj.conversation in ui-mirror (opendj dj state). hold_all=true makes every action in "
        "that turn wait for oj_answer, whatever is ticked under Approvals.",
    ),
    Verb(
        "oj_answer",
        "oj_answer",
        (
            arg("call_id", "text", text_value, "a held call id from oj.conversation.held"),
            arg("decision", "enum", enum_value(OJ_DECISION_VALUES), "approve|decline"),
        ),
        note="Answer a held OJ action as Do it (approve) or Don't (decline) (#15164).",
    ),
    Verb("oj_new_chat", "oj_new_chat", (), note="Clear the OJ conversation, as New chat does (#15164)."),
    Verb(
        "oj_panel",
        "oj_panel",
        (
            arg("width", "number", number_value, "300-760 px, the side panel width", optional=True),
            arg("docked", "bool", bool_value, "true|false", optional=True),
        ),
        note="OJ3: the OJ side panel's width and dock, as dragging its edge and its Dock button do. Docked, "
        "every mode lays out beside OJ instead of under him. Remembered per computer; read back as "
        "oj.panel {width, docked} in opendj dj state.",
    ),
    Verb(
        "oj_press",
        "oj_press",
        (arg("id", "text", text_value, "button id from oj.conversation.buttons"),),
        note="OJ3: press one of the buttons under an OJ reply, exactly as clicking it does: a jump moves "
        "the screen, a tool call runs once (deleting tracks needs a second press). Refused at once for "
        "an unknown or spent button; otherwise read the outcome as the button's status in opendj dj state.",
    ),
    Verb(
        "oj_view",
        "oj_view",
        (arg("view", "enum", enum_value(OJ_VIEW_VALUES), "|".join(OJ_VIEW_VALUES)),),
        note="Show OJ as his icon, the floating chat popover or the side panel, or close him "
        "(OJ-MON16). Read back as oj.view in ui-mirror (opendj dj state).",
    ),
    Verb(
        "view_open",
        "view_open",
        (
            arg("place", "enum", enum_value(VIEW_OPEN_PLACES), "|".join(VIEW_OPEN_PLACES)),
            arg("playlist_id", "text", text_value, "playlist and set", optional=True),
            arg("set_id", "int", int_value, "set", optional=True),
            arg("stable_id", "text", text_value, "track", optional=True),
            arg("deck", "deck", deck_value, "1-4, deck", optional=True),
            arg("mode", "enum", enum_value(VIEW_OPEN_MODES), "|".join(VIEW_OPEN_MODES), optional=True),
            arg("skill", "text", text_value, "skills (optional)", optional=True),
        ),
        note="OJ3: take the user to a playlist, a named set's tab, a track, a deck, an app mode or the "
        "skill editor (optionally on one skill), from any mode, as OJ's view_open tool and its Show it "
        "buttons do. A playlist, set or track that is gone is refused and nothing moves.",
    ),
    Verb(
        "oj_place",
        "oj_place",
        (
            arg("target", "enum", enum_value(OJ_PLACE_TARGETS), "|".join(OJ_PLACE_TARGETS)),
            arg("x", "number", number_value, "left edge, window pixels"),
            arg("y", "number", number_value, "top edge, window pixels"),
        ),
        note="Move OJ's icon or chat popover, as dragging it does; kept inside the window and "
        "remembered (OJ-MON16). Read back as oj.icon / oj.popover {x, y, w, h}.",
    ),
    Verb(
        "transition_preset",
        "transition_preset",
        (arg("preset", "enum", enum_value(TRANSITION_PRESET_VALUES), "|".join(TRANSITION_PRESET_VALUES)),),
        note="Run a transition preset across the master and the other playing deck, as its "
        "preset.run hotkey does; sending it again while it runs aborts it (#13717).",
    ),
    Verb(
        "hotkeys_overlay",
        "hotkeys_overlay",
        (arg("open", "bool", bool_value, "true|false"),),
        observes=(Observe(("hotkeys_overlay_open",), "open"),),
        note="#12272: open or close the hotkeys overlay, the one ? toggles; UI state only, transport untouched.",
    ),
    Verb("pairing_snapshot_open", "pairing_snapshot_open", ()),
    Verb("pairing_snapshot_remove_eq_adjuster", "pairing_snapshot_remove_eq_adjuster", (_DECK, _BAND)),
    Verb(
        "pairing_snapshot_save",
        "pairing_snapshot_save",
        (
            arg("from_deck", "deck", deck_value, "1-4"),
            arg("to_deck", "deck", deck_value, "1-4"),
        ),
    ),
    Verb(
        "cmdk_open",
        "cmdk_open",
        (arg("query", "text", text_value, optional=True),),
        note="Requires the Cmd K v2 bar (flag cmdk.v2) on /performance.",
    ),
    Verb("cmdk_close", "cmdk_close", (), note="Requires the Cmd K v2 bar (flag cmdk.v2) on /performance."),
    # ----- top-bar drawers (PERFDRAWER-12580), read back as drawers.<name>.open -----
    Verb("drawer_open", "drawer_open", (arg("drawer", "enum", enum_value(DRAWER_VALUES), "jobs|levels"),)),
    Verb("drawer_close", "drawer_close", (arg("drawer", "enum", enum_value(DRAWER_VALUES), "jobs|levels"),)),
    Verb(
        "cmdk_pick",
        "cmdk_pick",
        (
            arg("index", "int", int_value, "row (0 = first)"),
            arg(
                "id",
                "text",
                text_value,
                "row id exactly as query().cmdk reports it "
                "(a pair row is pair:<stable_id>:loose or pair:<stable_id>:aligned:<basis>)",
                optional=True,
            ),
            arg("deck", "deck", deck_value, "1-4", optional=True),
            arg("target", "deck", deck_value, "the target query().cmdk reported; refused if it moved", optional=True),
            arg("confirm", "bool", bool_value, "true|false", optional=True),
            arg(
                "vocals_only",
                "bool",
                bool_value,
                "true|false: Shift+Enter, the track loads and its vocals are soloed once the stems are ready",
                optional=True,
            ),
        ),
        note="CMDK-19: pick row `index` of the open Cmd K bar as Enter does (a track loads to `deck`, "
        "an aligned pair at its captured offset with the fader at 0); `confirm` is Cmd+Enter "
        "over a playing deck; `vocals_only` is Shift+Enter. Name optional fields to skip earlier ones, "
        "as in `deck=2 confirm=true`. Requires the Cmd K v2 bar on /performance, open.",
    ),
    Verb(
        "cmdk_mode",
        "cmdk_mode",
        (arg("mode", "enum", enum_value(("plain", "ai")), "plain|ai"),),
        note="CMDK-20: switch the open Cmd K bar between plain and AI search, as Tab does. "
        "Requires the Cmd K v2 bar on /performance, open, with flag cmdk.v2.ai on.",
    ),
    Verb("playlist_undo", "playlist_undo", (), note="Requires a mounted playlist history panel."),
    Verb("playlist_redo", "playlist_redo", (), note="Requires a mounted playlist history panel."),
    Verb(
        "playlist_history_jump",
        "playlist_history_jump",
        (arg("command_id", "text", text_value, "entry id from GET /api/v1/playlist-history"),),
        note="LIBUX-8626: undo that entry and every newer one, or redo a pending entry and every "
        "older one, as clicking it in the undo popover does. Requires a mounted playlist "
        "history panel.",
    ),
    Verb(
        "rescue_resume",
        "rescue_resume",
        (
            arg("decks", "rescue_decks", rescue_decks_value, "1:5000[,3:12000]"),
            arg("master_deck", "deck", deck_value, "1-4"),
        ),
        note="RESCUE-02: schedule every listed deck at position_ms together; RESCUE-06: master_deck "
        "(one of the listed decks) is master once they start.",
    ),
    Verb(
        "rescue_stop_all",
        "rescue_stop_all",
        (),
        note="RESCUE-02 Undo: stop every deck restored by rescue playback together.",
    ),
    Verb(
        "window",
        "window",
        (
            arg("action", "enum", enum_value(("open", "close", "focus")), "open|close|focus"),
            arg("label", "enum", enum_value(("second-screen", "oj-skills")), "second-screen|oj-skills"),
        ),
        note="Open, close or focus a labelled desktop-shell window. "
        "In a browser tab the page refuses with a reason that names the shell. "
        "query().windows and the UI mirror windows field list the labels that are open.",
    ),
)

# SAMPLER: a slot is addressed by a positional ref (S1-05, R-03) or by slot_id=<id>; exactly one.
_SAMPLER_REF = arg("ref", "text", sampler_ref_value, "S<group>-<nn>|R-<nn>", optional=True)
_SAMPLER_SLOT_ID = arg("slot_id", "text", text_value, "give as slot_id=<id>", optional=True)
_SAMPLER_EDGE = arg("edge", "enum", enum_value(SAMPLER_EDGE_VALUES), "L|R")
_SAMPLER_ADDRESS = (("ref", "slot_id"),)


def _sampler_slot_verb(name: str, middle: tuple[Arg, ...] = (), note: str = "") -> Verb:
    return Verb(name, name, (_SAMPLER_REF, *middle, _SAMPLER_SLOT_ID), exactly_one=_SAMPLER_ADDRESS, note=note)


_SAMPLER_VERBS: tuple[Verb, ...] = (
    Verb(
        "sampler_enabled",
        "sampler_enabled",
        (arg("on", "bool", bool_value, "true|false"),),
        observes=(Observe(("sampler", "enabled"), "on"),),
        note="SAMPLER: the edge sampler on/off switch.",
    ),
    _sampler_slot_verb("sampler_trigger", note="SAMPLER: fire (or stop) a slot, as a tab press."),
    _sampler_slot_verb("sampler_stop", note="SAMPLER: stop one slot's voice."),
    _sampler_slot_verb("sampler_release", note="SAMPLER: let go of a slot's press; a gate slot stops."),
    Verb("sampler_stop_all", "sampler_stop", (), fixed=(("all", True),), note="SAMPLER: stop every sampler voice."),
    _sampler_slot_verb("sampler_preview", note="SAMPLER: cue-only preview of a slot."),
    Verb("sampler_preview_stop", "sampler_preview", (), fixed=(("stop", True),), note="SAMPLER: stop the preview."),
    Verb(
        "sampler_set_page",
        "sampler_set_page",
        (
            _SAMPLER_EDGE,
            arg("set", "int", non_negative_int_value, "0-based group index", optional=True),
            arg("delta", "int", nonzero_int_value, "give as delta=<+-n> to flip", optional=True),
        ),
        exactly_one=(("set", "delta"),),
        note="SAMPLER: show a group on an edge (set=) or flip groups (delta=).",
    ),
    _sampler_slot_verb(
        "sampler_pin",
        (arg("pinned", "bool", bool_value, "true|false"),),
        note="SAMPLER: pin or unpin a slot.",
    ),
    Verb(
        "sampler_search",
        "sampler_search",
        (_SAMPLER_EDGE, arg("query", "text", any_text_value, "text; empty clears")),
        note="SAMPLER: the edge search box.",
    ),
    Verb(
        "sampler_filter",
        "sampler_filter",
        (
            _SAMPLER_EDGE,
            arg("filter", "enum", enum_value(SAMPLER_FILTER_VALUES), "|".join(SAMPLER_FILTER_VALUES)),
            arg("on", "bool", bool_value, "true|false"),
        ),
        note="SAMPLER: the edge filter chips.",
    ),
    Verb(
        "sampler_results",
        "sampler_results",
        (_SAMPLER_EDGE, arg("show", "bool", bool_value, "true|false")),
        note="SAMPLER: show all search results on an edge (true) or go back to its group (false).",
    ),
    Verb(
        "sampler_slot_update",
        "sampler_slot_update",
        (
            _SAMPLER_REF,
            arg("name", "text", any_text_value, "give as name=<text>; empty clears", optional=True),
            arg("description", "text", any_text_value, "give as description=<text>", optional=True),
            arg("settings", "settings", sampler_settings_value, "launch:bar,level:80,...", optional=True),
            arg("vector", "vector", sampler_vector_value, "a SamplerVector JSON object, or clear", optional=True),
            _SAMPLER_SLOT_ID,
        ),
        exactly_one=_SAMPLER_ADDRESS,
        at_least_one=("name", "description", "settings", "vector"),
        note="SAMPLER: the slot editor; name=, description= and settings=field:value,... (launch, key, "
        "tempo, mode, repeat, downbeat_offset, level); vector=<JSON with trim_db, eq_db {low,mid,high}, "
        "filter, stems, key_shift_st, master_tempo> saves the slot's mix vector, vector=clear restores the original.",
    ),
    Verb(
        "sampler_set_name",
        "sampler_set_name",
        (
            arg("set_id", "text", text_value),
            arg("name", "text", text_value),
            arg("description", "text", any_text_value),
        ),
        note="SAMPLER: name and describe a group.",
    ),
    Verb(
        "sampler_capture",
        "sampler_capture",
        (
            _DECK,
            arg("set", "int", non_negative_int_value, "0-based group index"),
            arg("index", "int", non_negative_int_value, "0-based slot index"),
        ),
        note="SAMPLER: save the deck's engaged loop into a group slot (the loop drag).",
    ),
    _sampler_slot_verb("sampler_edit", note="SAMPLER: open the slot editor."),
    Verb("sampler_edit_close", "sampler_edit", (), fixed=(("close", True),), note="SAMPLER: close the slot editor."),
    _sampler_slot_verb("sampler_delete", note="SAMPLER: delete a captured slot (a cue slot is refused)."),
    Verb(
        "sampler_set_delete",
        "sampler_set_delete",
        (arg("set_id", "text", text_value),),
        note="SAMPLER: delete a stored group layout (its slots stay); an unknown group id is refused.",
    ),
)

# SAMPLER: the classic 4 x 16 unit (#9987, #9989); twin of classic-sampler-ipc-guards.ts. Named
# sampler_unit_* because the edge sampler already owns sampler_trigger, sampler_stop and sampler_release.
_SAMPLER_UNIT_SLOT = (
    arg("bank", "int", sampler_unit_index_value, "0..3"),
    arg("slot", "int", sampler_unit_index_value, "0..15"),
)
SAMPLER_UNIT_MODE_VALUES: tuple[str, ...] = ("one_shot", "loop", "gate")

_SAMPLER_UNIT_VERBS: tuple[Verb, ...] = (
    Verb(
        "sampler_unit_load",
        "sampler_unit_load",
        (
            *_SAMPLER_UNIT_SLOT,
            arg("stable_id", "text", text_value, "give as stable_id=<id>", optional=True),
            arg("title", "text", text_value, "give as title=<text>", optional=True),
            arg("duration_ms", "number", positive_number_value, "give as duration_ms=<ms>", optional=True),
            # Last, so an at-most-one sample (stable_id) never spills a positional token into it.
            arg("path", "text", text_value, "give as path=<file>", optional=True),
        ),
        at_most_one=(("stable_id", "path"),),
        note="SAMPLER: load a library track (stable_id=) or a file (path=) into a unit slot; neither clears it.",
    ),
    Verb("sampler_unit_trigger", "sampler_unit_trigger", _SAMPLER_UNIT_SLOT, note="SAMPLER: press a unit pad."),
    Verb(
        "sampler_unit_release",
        "sampler_unit_trigger",
        _SAMPLER_UNIT_SLOT,
        fixed=(("held", False),),
        note="SAMPLER: let go of a unit pad; a gate slot stops.",
    ),
    Verb("sampler_unit_stop", "sampler_unit_stop", _SAMPLER_UNIT_SLOT, note="SAMPLER: stop one unit slot."),
    Verb("sampler_unit_stop_all", "sampler_unit_stop", (), note="SAMPLER: stop every unit slot."),
    Verb(
        "sampler_unit_mode",
        "sampler_unit_mode",
        (
            *_SAMPLER_UNIT_SLOT,
            arg("mode", "enum", enum_value(SAMPLER_UNIT_MODE_VALUES), "|".join(SAMPLER_UNIT_MODE_VALUES)),
        ),
        note="SAMPLER: a unit slot's play mode, from its next trigger.",
    ),
    Verb(
        "sampler_unit_gain",
        "sampler_unit_gain",
        (*_SAMPLER_UNIT_SLOT, arg("gain_db", "number", sampler_unit_db_value("slot"), "-24..6")),
        note="SAMPLER: a unit slot's gain in dB, from its next trigger.",
    ),
    Verb(
        "sampler_unit_master_gain",
        "sampler_unit_master_gain",
        (arg("gain_db", "number", sampler_unit_db_value("master"), "-60..0"),),
        note="SAMPLER: the sampler unit's master gain in dB, from each slot's next trigger.",
    ),
    Verb(
        "sampler_unit_bank",
        "sampler_unit_bank",
        (arg("bank", "int", sampler_unit_index_value, "0..3"),),
        note="SAMPLER #9991: the unit's active bank (0..3 = A..D), the one the Sampler pads play.",
        observes=(Observe(("sampler_unit", "bank"), "bank"),),
    ),
    Verb(
        "sampler_unit_page",
        "sampler_unit_page",
        (arg("page", "int", sampler_unit_index_value, "0|1"),),
        note="SAMPLER #9991: the Sampler pads play slots 1-8 (page 0) or 9-16 (page 1) of the active bank.",
        observes=(Observe(("sampler_unit", "page"), "page"),),
    ),
)
_VERBS = (*_VERBS, *_SAMPLER_VERBS, *_SAMPLER_UNIT_VERBS)

VERBS: dict[str, Verb] = {verb.name: verb for verb in _VERBS}
VERB_NAMES: tuple[str, ...] = tuple(verb.name for verb in _VERBS)

# CLI-only (not an AGENT-03 bus command). `opendj midi monitor` listens on a
# MIDI port and prints each message with its exported-map action or "unmapped".
MIDI_MONITOR_USAGE = "opendj midi monitor --device <name-match> [--seconds N]"
MIDI_MONITOR_DEVICE_HELP = "substring match against a MIDI input port name"
MIDI_MONITOR_SECONDS_HELP = "stop after N seconds and print fader verdicts (default: until interrupt)"

# CLI-only (issue #10096, PRD-CTRL-02): installed controller maps over /api/v1/midi/maps and
# /api/v1/midi/catalog, one line per verb (midi_maps_cli.py; README and --list-verbs print these).
MIDI_MAPS_VERB_LINES: tuple[str, ...] = (
    "opendj midi-maps list                     # id, vendor, model, nameMatch, bindings, provenance",
    "opendj midi-maps show <id>                # the installed map document",
    "opendj midi-maps export <id> --out FILE   # write that document to FILE",
    "opendj midi-maps import FILE              # install FILE (its own id); install FILE is the same",
    "opendj midi-maps remove <id>              # uninstall the map",
    "opendj midi-maps catalog [--q TEXT]       # device catalog with each quality grade",
)
MIDI_MAPS_USAGE = "usage: opendj midi-maps list|show <id>|export <id> --out FILE|import FILE|install FILE|remove <id>|catalog [--q TEXT]"

# Re-exported so callers that only need "is this a deck?" do not import kinds.
__all__ = [
    "DECK_VALUES",
    "MIDI_MAPS_USAGE",
    "MIDI_MAPS_VERB_LINES",
    "MIDI_MONITOR_DEVICE_HELP",
    "MIDI_MONITOR_SECONDS_HELP",
    "MIDI_MONITOR_USAGE",
    "NULL",
    "PRESENT",
    "RAMPABLE_TYPES",
    "VERBS",
    "VERB_NAMES",
    "Expectation",
    "Observe",
    "Verb",
]
