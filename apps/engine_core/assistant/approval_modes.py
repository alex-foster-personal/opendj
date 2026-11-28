"""Which confirm-gated OJ actions run without asking, per machine (OJ approval modes).

The owner ticks up to five groups in the OJ panel; a ticked group's actions
run at once and still show in the conversation as done. Everything else asks,
exactly as before. Design: ``.tmp/oj-mon16/APPROVAL-MODES.md`` in the lanes
checkout; the behaviour of per-kind auto-approve with protections that never
switch off is mimicked from Cursor's agent auto-run settings.

Rules:
- every confirm-gated tool is in exactly one group or in :data:`ALWAYS_ASKS`
  (a test fails on a new tool placed nowhere, so it asks until placed);
- ``command`` is placed by its verbs: every verb must be in a ticked group's
  verb set, so an unknown verb (sampler_delete, rescue_stop_all, ...) asks;
- loading or emptying an audible deck asks whatever is ticked;
- a ``library_write`` that deletes (any DELETE, a ``:delete``/``:remove``/purge
  POST, or a body that sets a delete flag) asks whatever is ticked; any other
  ``library_write`` follows the library tick (OJ-16233, the owner's "if all
  ticked it shouldn't ask except for deleting tracks"), except one to the
  playback order route, which asks so playback goes through ``command``;
- every box ticked is stored as ``"all"``, so a group added by a later update
  is ticked too;
- nothing ticked (a fresh install) is today's behaviour.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from apps.engine_core.assistant.agent_contract import ToolCall
from apps.opendj_cli.mcp_safety import canonical_api_path

# ----- configuration ------------------------------------------------------
MODES_FILENAME: str = "assistant-approval-modes.json"


@dataclass(frozen=True)
class Group:
    id: str
    label: str
    tools: frozenset[str]
    #: Performance verbs (the ``command`` tool) this group covers.
    verbs: frozenset[str]


GROUPS: tuple[Group, ...] = (
    Group(
        "playback",
        "Playback and levels",
        frozenset(
            {
                "deck_play",
                "deck_pause",
                "deck_tempo",
                "deck_beat_sync",
                "deck_key_sync",
                "deck_key_shift",
                "deck_master",
                "stem_level",
                "stem_mute",
                "stem_solo",
                "system_volume_set",
                "preview_play",
                "preview_stop",
                "fx_beat",
                "fx_color",
                "deck_beat_loop",
                "deck_loop_exit",
                "deck_beat_jump",
                "deck_hot_cue_trigger",
                "mixer_fader",
                "mixer_eq",
                "mixer_filter",
                "mixer_trim",
                "mixer_crossfader",
                "mixer_channel_cue",
                "mixer_master_volume",
            }
        ),
        frozenset(
            {
                "play",
                "pause",
                "cue",
                "cue_hold",
                "play_quantized",
                "seek",
                "beat_jump",
                "beat_loop",
                "loop",
                "loop_in",
                "loop_out",
                "loop_exit",
                "reloop",
                "eq",
                "fader",
                "filter",
                "crossfader",
                "master_volume",
                "master_tempo",
                "tempo",
                "pitch_range",
                "key_shift",
                "key_sync",
                "key_nudge",
                "beat_sync",
                "sync_mode",
                "master",
                "stem_mute",
                "stem_solo",
                "stem_gain",
                "color_fx",
                "beat_fx",
                "beat_fx_release",
                "hot_cue_trigger",
                "memory_cue_call",
                "section_jump",
                "channel_cue",
                "headphone_level",
                "headphone_mix",
                "booth_level",
                "slip",
                "roll",
                "roll_release",
                "preview_cue",
                "preview_stop",
                "system_volume",
            }
        ),
    ),
    Group(
        "decks",
        "Loading decks",
        frozenset({"deck_load", "deck_unload"}),
        frozenset({"load", "load_play_intent", "unload", "deck_move"}),
    ),
    Group(
        "transitions",
        "Transitions and Auto DJ",
        frozenset(
            {
                "autoplay_set",
                "autoplay_arm_next",
                "autoplay_cancel_next",
                "autoplay_decide_now",
                "transition_arm_next",
                "transition_cancel",
                "transition_start",
                "pair_transition_save",
                "pair_transition_forget",
                "set_play",
                "set_run",
                "duty_cancel",
            }
        ),
        frozenset(
            {
                "autoplay",
                "auto_play_decide_now",
                "auto_play_early",
                "auto_play_next_arm",
                "auto_play_next_cancel",
                "auto_play_next_intent",
                "auto_play_two_track",
                "transition_preset",
            }
        ),
    ),
    Group(
        "library",
        "Library and playlist edits",
        frozenset(
            {
                "playlist_create",
                "playlist_rename",
                "playlist_reorder",
                "playlist_add_tracks",
                "playlist_remove_tracks",
                "playlist_undo",
                "playlist_pin_set",
                "tag_create",
                "tag_assign",
                "tag_unassign",
                "track_update",
                "tracks_bulk_edit",
                "hot_cue_set",
                "hot_cue_clear",
                "beatgrid_flag_dismiss",
                "track_gain_offset_set",
                "smartlist_create",
                "smartlist_update",
                "set_create",
                "set_build",
                "set_skip",
                "set_target",
                "set_update_parts",
                "title_fix_apply",
                "title_fix_reject",
                "title_fix_undo",
                "dedup_decide",
                "dedup_undo",
                "analysis_order",
                "undo_last",
                "library_write",
                "set_notes_write",
            }
        ),
        frozenset({"hot_cue_save", "hot_cue_clear", "playlist_undo", "playlist_redo", "tag_list_add"}),
    ),
    Group(
        "duplicates", "Merging duplicates (may drop cues the kept copy lacks)", frozenset({"dedup_apply"}), frozenset()
    ),
    Group("relocate", "Fixing moved files (also updates rekordbox)", frozenset({"relocate_apply"}), frozenset()),
    Group("stems", "Making stems (can cost money on the cloud tier)", frozenset({"stems_generate"}), frozenset()),
    Group("usb", "Ejecting USB drives and agent stick fixes", frozenset({"usb_eject", "usb_agent_fix"}), frozenset()),
    Group(
        "soundcloud_browser",
        "Clicking and typing in the SoundCloud window",
        frozenset({"soundcloud_browser_click", "soundcloud_browser_type"}),
        frozenset(),
    ),
    Group(
        "view",
        "View and recorder",
        frozenset(
            {
                "view_skin",
                "view_layout_preset",
                "view_wave_zoom",
                "view_waveform_design",
                "view_waveform_overlay",
                "browser_related",
                "browser_related_criteria",
                "browser_show_playlist",
                "view_open",
                "ui_pref_set",
                "recorder_start",
                "recorder_stop",
            }
        ),
        frozenset(
            {
                "set_skin",
                "set_wave_zoom",
                "set_waveform_design",
                "set_waveform_overlay",
                "set_layout_preset",
                "view_open",
                "track_info_open",
                "set_perf_view",
                "set_deck_layout",
                "show_pads",
                "show_stems",
                "drawer_open",
                "drawer_close",
                "cmdk_open",
                "cmdk_close",
                "hotkeys_overlay",
                "oj_toggle",
                "browser_next_track",
                "browser_prev_track",
                "browser_related",
                "browser_related_criteria",
                "browser_related_criteria_reset",
                "browser_select_playlist",
                "browser_tree_search",
                "browser_tree_search_clear",
                "browser_type_ahead",
                "library_panels",
                "library_panels_toggle",
                "library_filter",
                "library_filter_set",
            }
        ),
    ),
)

#: Never pre-approved, whatever is ticked: the value says why, for the panel and agents.
ALWAYS_ASKS: Mapping[str, str] = {
    "soundcloud_upload_set": "publishes a recording to SoundCloud; the card is where the rights are confirmed",
    "soundcloud_sign_in": "opens SoundCloud's sign-in page in the browser",
    "soundcloud_browser_stage_upload": "stages a recording for SoundCloud; the card is where the rights are confirmed",
}

#: Pre-approvable by their group except when the call deletes; then they ask whatever is ticked.
ASKS_WHEN_DELETING: Mapping[str, str] = {
    "library_write": (
        "asks when it deletes (a DELETE, or removing or deleting a track) or sends a playback order to"
        " /api/v1/commands; deleting tracks always asks"
    ),
}

#: Store value meaning every group, including groups a later update adds.
ALL: str = "all"

_DELETING_POST = re.compile(r"(:delete|:remove|/purge)$")
_DELETING_BODY_KEY = re.compile(r"delet|remov|purge|trash", re.IGNORECASE)
#: The playback order route: a library_write here skips the command tool's group and audible-deck checks, so it asks.
_COMMANDS_ROUTE: str = "/api/v1/commands"

#: Tools that change what a deck plays: they ask when their deck is audible, whatever is ticked.
_AUDIBLE_GUARDED: frozenset[str] = frozenset({"deck_load", "deck_unload"})
_AUDIBLE_GUARDED_VERBS: frozenset[str] = frozenset({"load", "load_play_intent", "unload", "deck_move"})

GROUP_IDS: tuple[str, ...] = tuple(group.id for group in GROUPS)
_BY_ID: dict[str, Group] = {group.id: group for group in GROUPS}


class ApprovalModesError(ValueError):
    """The stored or requested modes are not a list of known group ids."""


# ----- placement ----------------------------------------------------------
def group_of_tool(name: str) -> str | None:
    """The group a (non-``command``) tool belongs to, or None (asks)."""
    return next((group.id for group in GROUPS if name in group.tools), None)


def _verbs(arguments: Mapping[str, Any]) -> list[str] | None:
    """Every verb a ``command`` call names, or None when it cannot be read (then it asks)."""
    verb = arguments.get("verb")
    if isinstance(verb, str) and verb.strip():
        return [_verb_name(verb)]
    order = arguments.get("order")
    if isinstance(order, Mapping):
        found: list[str] = []
        _collect_types(order, found)
        return found or None
    return None


def _verb_name(cli: str) -> str:
    """'play 2' -> 'play'; 'deck 1 eq low 0.5' -> 'eq'; 'set system volume to 20%' style is the instant tier's."""
    words = cli.strip().split()
    if len(words) >= 3 and words[0] == "deck" and re.fullmatch(r"\d", words[1]):
        return words[2]
    return words[0]


def _collect_types(node: Any, found: list[str]) -> None:
    if isinstance(node, Mapping):
        if isinstance(node.get("type"), str) and node["type"] not in ("single", "sequence", "parallel", "ramp"):
            found.append(node["type"])
        for value in node.values():
            _collect_types(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect_types(value, found)


def _decks_of(arguments: Mapping[str, Any]) -> set[int]:
    decks: set[int] = set()

    def walk(node: Any) -> None:
        if isinstance(node, Mapping):
            if isinstance(node.get("deck"), int):
                decks.add(node["deck"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(arguments)
    verb = arguments.get("verb")
    if isinstance(verb, str):
        decks.update(int(word) for word in verb.split()[1:3] if re.fullmatch(r"[1-4]", word))
    return decks


def _body_deletes(node: Any) -> bool:
    if isinstance(node, Mapping):
        return any(_DELETING_BODY_KEY.search(str(k)) or _body_deletes(v) for k, v in node.items())
    if isinstance(node, list):
        return any(_body_deletes(v) for v in node)
    return False


def is_deleting_write(arguments: Mapping[str, Any]) -> bool:
    """Whether a ``library_write`` call could delete; an unreadable call counts as deleting (it asks)."""
    method, path = arguments.get("method"), arguments.get("path")
    if not isinstance(method, str) or not isinstance(path, str):
        return True
    upper = method.strip().upper()
    if upper not in ("POST", "PUT", "PATCH"):
        return True
    if upper == "POST" and _DELETING_POST.search(canonical_api_path(path).lower()):
        return True
    return _body_deletes(arguments.get("body"))


def is_commands_route_write(arguments: Mapping[str, Any]) -> bool:
    """Whether a ``library_write`` call targets the playback order route; an unreadable path counts (it asks)."""
    path = arguments.get("path")
    if not isinstance(path, str):
        return True
    route = canonical_api_path(path).lower().rstrip("/")
    return route == _COMMANDS_ROUTE or route.startswith(_COMMANDS_ROUTE + "/")


def preapproved(call: ToolCall, ticked: Iterable[str], audible_decks: Iterable[int]) -> bool:
    """Whether ``call`` runs without asking under the ticked groups."""
    ticked_set = set(ticked)
    if call.name in ALWAYS_ASKS or not ticked_set:
        return False
    if call.name in ASKS_WHEN_DELETING and (
        is_deleting_write(call.arguments) or is_commands_route_write(call.arguments)
    ):
        return False
    if call.name == "command":
        verbs = _verbs(call.arguments)
        if not verbs:
            return False
        groups = [next((g.id for g in GROUPS if verb in g.verbs), None) for verb in verbs]
        if any(group is None or group not in ticked_set for group in groups):
            return False
        guarded = any(verb in _AUDIBLE_GUARDED_VERBS for verb in verbs)
    else:
        group = group_of_tool(call.name)
        if group is None or group not in ticked_set:
            return False
        guarded = call.name in _AUDIBLE_GUARDED
    return not (guarded and _decks_of(call.arguments) & set(audible_decks))


# ----- store --------------------------------------------------------------
def modes_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / MODES_FILENAME


def checked_ids(ids: Any) -> list[str]:
    """``ids`` ("all", or a list of known group ids) as a de-duplicated list in GROUPS order; anything else is refused."""
    if ids == ALL:
        return list(GROUP_IDS)
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ApprovalModesError(f"preapproved must be a list of group ids, got {ids!r}")
    if unknown := sorted(set(ids) - set(GROUP_IDS)):
        raise ApprovalModesError(f"unknown approval group(s) {unknown}; known: {list(GROUP_IDS)}")
    return [gid for gid in GROUP_IDS if gid in ids]


def read_modes(data_dir: Path | str) -> list[str]:
    """The ticked group ids; none when the file is absent (a fresh install). A bad file raises."""
    path = modes_path(data_dir)
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ApprovalModesError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(doc, dict) or set(doc) != {"preapproved"}:
        raise ApprovalModesError(f"{path} must hold exactly {{'preapproved': [...]}}")
    return checked_ids(doc["preapproved"])


def write_modes(data_dir: Path | str, ids: Any) -> list[str]:
    """Replace the ticked set atomically; answers it as stored."""
    clean = checked_ids(ids)
    path = modes_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    stored: str | list[str] = ALL if clean == list(GROUP_IDS) else clean
    tmp.write_text(json.dumps({"preapproved": stored}) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return clean


def describe(ticked: Iterable[str]) -> dict[str, Any]:
    """The route's answer: each group with its label and tick, and what always asks."""
    ticked_set = set(ticked)
    return {
        "groups": [{"id": g.id, "label": g.label, "preapproved": g.id in ticked_set} for g in GROUPS],
        "all": ticked_set >= set(GROUP_IDS),
        "always_asks": [{"tool": name, "why": why} for name, why in {**ALWAYS_ASKS, **ASKS_WHEN_DELETING}.items()],
    }


__all__ = [
    "ALL",
    "ALWAYS_ASKS",
    "ASKS_WHEN_DELETING",
    "GROUPS",
    "GROUP_IDS",
    "ApprovalModesError",
    "checked_ids",
    "describe",
    "group_of_tool",
    "is_commands_route_write",
    "is_deleting_write",
    "modes_path",
    "preapproved",
    "read_modes",
    "write_modes",
]
