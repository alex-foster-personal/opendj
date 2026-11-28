"""Build sets from a playlist: ``set_list``, ``set_show``, ``set_create``,
``set_build``, ``set_play``, ``set_update_parts``, ``set_target`` and ``set_skip``.

Two things share the word "set" here, both under ``/api/v1/playlists/{id}``:

- Named sets (``.../sets``, SET-05): a saved snapshot of the playlist's order,
  or a route of component ids (``parts``, SET-6586), with a play count.
- The playlist played as a set (``.../set-summary``, ``set-target``,
  ``set-skips``, LIBUX-8679): one target length and a skip mark per track,
  summarised as played length, over/under and key clashes.

``set_show`` answers both for one playlist. ``set_build`` makes a named set of
a length the user asked for: it orders the playlist with the app's own solver
(``POST /api/v1/play-it/{id}/solve``), keeps the solved order's opening tracks
up to that length, saves them, reads the saved set back and answers its count,
minutes and order, so OJ never claims a set it did not make (OJ backlog B15). Set rows come back as
:func:`_compact_set`: entries as ordered stable_ids, no timestamps per entry.
None of these routes takes ``If-Match``.
``set_play`` starts the saved order, waits for presented playback, then hands
Auto DJ's master role to that deck and verifies ownership before reporting success.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote, urlencode

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import (
    COMMANDS_PATH,
    MIRROR_PATH,
    engine_call,
    engine_json,
    require_steps_succeeded,
)
from apps.engine_core.assistant.oj_tools._args import int_arg, number_arg, text_arg
from apps.opendj_cli.orders import sequence, single
from apps.opendj_cli.verbs import parse_invocation

# ----- configuration ------------------------------------------------------
PLAYLISTS_PATH: str = "/api/v1/playlists"
#: A sqlite rowid bound, so a set id the model invents fails here, not in the engine.
MAX_ID: int = 2**63 - 1
#: Twelve hours: no set is longer, so a bigger target is a unit slip (minutes for seconds).
MAX_TARGET_S: float = 12 * 3600.0
MAX_PARTS: int = 64
PLAY_IT_PATH: str = "/api/v1/play-it"
#: Longest set OJ builds in one call (minutes).
MAX_SET_MINUTES: float = 12 * 60.0
#: A set_create snapshot further than this from the minutes asked for is refused (fraction).
LENGTH_TOLERANCE: float = 0.15
TRACKS_PAGE: int = 500
SET_PLAY_VERIFY_TIMEOUT_S: float = 5.0
SET_PLAY_POLL_INTERVAL_S: float = 0.1


# ----- helpers ------------------------------------------------------------
def _playlist_path(args: dict[str, Any]) -> str:
    playlist_id = text_arg(args, "playlist_id", required=True)
    return f"{PLAYLISTS_PATH}/{quote(str(playlist_id), safe='')}"


def _set_id(args: dict[str, Any], *, required: bool) -> int | None:
    set_id = int_arg(args, "set_id", low=1, high=MAX_ID)
    if set_id is None and required:
        raise ToolFailure("invalid_arguments", "set_id is required")
    return set_id


def _parts(args: dict[str, Any], *, required: bool) -> list[int] | None:
    """A route of component ids: whole numbers, at least one, none a boolean."""
    value = args.get("parts")
    if value is None and not required:
        return None
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= MAX_PARTS
        or not all(isinstance(part, int) and not isinstance(part, bool) and part >= 1 for part in value)
    ):
        raise ToolFailure("invalid_arguments", f"parts must be 1 to {MAX_PARTS} component ids, got {value!r}")
    return value


def _flag(args: dict[str, Any], name: str) -> bool:
    value = args.get(name)
    if not isinstance(value, bool):
        raise ToolFailure("invalid_arguments", f"{name} must be true or false, got {value!r}")
    return value


def _compact_set(row: dict[str, Any], *, with_entries: bool) -> dict[str, Any]:
    """One named set for the model: entries as ordered ids (or just their count), parts, play count."""
    entries = [entry["stable_id"] for entry in sorted(row["entries"], key=lambda entry: entry["position"])]
    out: dict[str, Any] = {
        "set_id": row["id"],
        "name": row["name"],
        "play_count": row["play_count"],
        "parts": row["parts"],
        "entry_count": len(entries),
        "updated_at": row["updated_at"],
    }
    if with_entries:
        out["entries"] = entries
    if row.get("runs") is not None:
        out["runs"] = [{"kind": run["kind"], "created_at": run["created_at"]} for run in row["runs"]]
    return out


# ----- tools --------------------------------------------------------------
async def _set_list(ctx: ToolContext, args: dict[str, Any]) -> Any:
    page = await engine_json(ctx, "GET", f"{_playlist_path(args)}/sets")
    return {"sets": [_compact_set(row, with_entries=False) for row in page["sets"]]}


async def _set_show(ctx: ToolContext, args: dict[str, Any]) -> Any:
    base = _playlist_path(args)
    set_id = _set_id(args, required=False)
    summary = await engine_json(ctx, "GET", f"{base}/set-summary")
    named = None if set_id is None else await engine_json(ctx, "GET", f"{base}/sets/{set_id}")
    return {"set": None if named is None else _compact_set(named, with_entries=True), "summary": summary}


async def _set_create(ctx: ToolContext, args: dict[str, Any]) -> Any:
    base = _playlist_path(args)
    minutes = _minutes_arg(args, required=False)
    snapshot = all(args.get(key) is None for key in ("parts", "from_play_order", "stable_ids"))
    if minutes is not None and snapshot:
        pool_min = round(sum((await _durations_s(ctx, base)).values()) / 60.0, 1)
        if abs(pool_min - minutes) > minutes * LENGTH_TOLERANCE:
            raise ToolFailure(
                "invalid_arguments",
                f"this playlist is {pool_min:g} minutes, so saving all of it is not a {minutes:g} minute set; "
                "use set_build with minutes to order it and keep the right length",
            )
    body = {
        "name": text_arg(args, "name", required=True),
        "from_play_order": text_arg(args, "from_play_order"),
        "parts": _parts(args, required=False),
        "stable_ids": _stable_ids(args),
    }
    if sum(body[key] is not None for key in ("parts", "from_play_order", "stable_ids")) > 1:
        raise ToolFailure("invalid_arguments", "give only one of parts, from_play_order or stable_ids")
    created = await engine_json(ctx, "POST", f"{base}/sets", body)
    return {"set": _compact_set(created, with_entries=True)}


async def _durations_s(ctx: ToolContext, base: str) -> dict[str, float]:
    """Every playlist track's length in seconds, by stable_id (unknown lengths count 0)."""
    out: dict[str, float] = {}
    offset: int | None = 0
    while offset is not None:
        page = await engine_json(ctx, "GET", f"{base}/tracks?{urlencode({'limit': TRACKS_PAGE, 'offset': offset})}")
        for row in page["tracks"]:
            out[row["stable_id"]] = float(row.get("duration_ms") or 0) / 1000.0
        offset = page.get("next_offset")
    return out


def _fit(order: list[str], durations: dict[str, float], target_s: float) -> list[str]:
    """The opening tracks of ``order`` whose total lands closest to ``target_s``."""
    kept: list[str] = []
    total = 0.0
    for stable_id in order:
        length = durations.get(stable_id, 0.0)
        if total >= target_s or (total + length - target_s) > (target_s - total):
            break
        kept.append(stable_id)
        total += length
    return kept


def _minutes_arg(args: dict[str, Any], *, required: bool) -> float | None:
    minutes = number_arg(args, "minutes", low=1.0, high=MAX_SET_MINUTES)
    if minutes is None and required:
        raise ToolFailure("invalid_arguments", "minutes is required: the set length the user asked for")
    return minutes


async def _save_ordered(ctx: ToolContext, base: str, name: str, stable_ids: list[str]) -> dict[str, Any]:
    """Save ``stable_ids`` in order as a named set (the by-ids form of POST .../sets)."""
    return await engine_json(ctx, "POST", f"{base}/sets", {"name": name, "stable_ids": stable_ids})


async def _set_build(ctx: ToolContext, args: dict[str, Any]) -> Any:
    base = _playlist_path(args)
    name = text_arg(args, "name", required=True) or ""
    minutes = _minutes_arg(args, required=True) or 0.0
    playlist_id = text_arg(args, "playlist_id", required=True)
    solved = await engine_json(
        ctx, "POST", f"{PLAY_IT_PATH}/{quote(str(playlist_id), safe='')}/solve", {"duration_min": minutes}
    )
    durations = await _durations_s(ctx, base)
    order = _fit(list(solved["proposed_order"]), durations, minutes * 60.0)
    if not order:
        raise ToolFailure("invalid_arguments", f"no track of this playlist fits in {minutes:g} minutes")
    created = await _save_ordered(ctx, base, name, order)
    saved = await engine_json(ctx, "GET", f"{base}/sets/{created['id']}")
    entries = _compact_set(saved, with_entries=True)["entries"]
    total_min = round(sum(durations.get(stable_id, 0.0) for stable_id in entries) / 60.0, 1)
    pool_min = round(sum(durations.values()) / 60.0, 1)
    note = (
        f"the playlist holds only {pool_min:g} minutes, so the set is short of the {minutes:g} asked for"
        if total_min < minutes * (1 - LENGTH_TOLERANCE)
        else f"{len(entries)} tracks, {total_min:g} minutes, in the app's solved order"
    )
    return {
        "set_id": created["id"],
        "name": name,
        "count": len(entries),
        "minutes": total_min,
        "order": entries,
        "checked": entries == order,
        "note": note,
        "say": "Tell the user the count, the minutes and the order exactly as answered here.",
    }


def _stable_ids(args: dict[str, Any]) -> list[str] | None:
    raw = args.get("stable_ids")
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw or not all(isinstance(sid, str) and sid.strip() for sid in raw):
        raise ToolFailure("invalid_arguments", "stable_ids must be a non-empty list of track stable_ids")
    return raw


def _set_play_deck(mirror: Any, deck: int) -> dict[str, Any] | None:
    """Read a fresh deck document; missing publication waits, malformed structures fail."""
    if not isinstance(mirror, dict):
        raise ToolFailure("command_failed", f"deck {deck}: malformed presentation mirror")
    decks = mirror.get("decks", {})
    if not isinstance(decks, dict):
        raise ToolFailure("command_failed", f"deck {deck}: malformed presentation mirror decks")
    target = decks.get(str(deck), {})
    if not isinstance(target, dict):
        raise ToolFailure("command_failed", f"deck {deck}: malformed presentation mirror deck")
    return target if mirror.get("mirror_stale") is False else None


async def _wait_set_play_deck(ctx: ToolContext, deck: int, stable_id: str, *, require_master: bool) -> None:
    """Bound mirror reads as well as polling; a prior identity cannot authorize a replacement."""
    phase = "master ownership" if require_master else "playback presentation"
    failure = (
        f"deck {deck}: {phase} was not confirmed; playback may already have started "
        "but master handover was not confirmed"
    )

    async def _poll() -> None:
        seen_expected = require_master
        while True:
            mirror = await engine_json(ctx, "GET", MIRROR_PATH)
            target = _set_play_deck(mirror, deck)
            if target is not None:
                if seen_expected and "stable_id" in target and target["stable_id"] != stable_id:
                    raise ToolFailure("command_failed", f"{failure}: track changed from {stable_id}")
                seen_expected = seen_expected or target.get("stable_id") == stable_id
                presented = (
                    target.get("stable_id") == stable_id
                    and target.get("playing") is True
                    and target.get("audible") is True
                    and target.get("transport_pending") is False
                )
                owns_master = target.get("is_master") is True and mirror.get("master_deck") == deck
                if presented and (not require_master or owns_master):
                    return
            await asyncio.sleep(SET_PLAY_POLL_INTERVAL_S)

    try:
        await asyncio.wait_for(_poll(), timeout=SET_PLAY_VERIFY_TIMEOUT_S)
    except TimeoutError as exc:
        raise ToolFailure("command_failed", failure) from exc


async def _set_play(ctx: ToolContext, args: dict[str, Any]) -> Any:
    """Start the saved Set, then verify its presented first track becomes Auto DJ's master."""
    base = _playlist_path(args)
    playlist_id = str(text_arg(args, "playlist_id", required=True))
    set_id = _set_id(args, required=True)
    named = await engine_json(ctx, "GET", f"{base}/sets/{set_id}")
    entries = _compact_set(named, with_entries=True)["entries"]
    if not entries:
        raise ToolFailure("invalid_arguments", "this Set has no tracks to play")
    playing = set(ctx.audible_decks)
    deck = int_arg(args, "deck", low=1, high=4) or next((d for d in (1, 2, 3, 4) if d not in playing), None)
    if deck is None or deck in playing:
        raise ToolFailure(
            "invalid_arguments", f"deck {deck} is playing; choose a silent deck so the room is not cut off"
        )
    order = sequence(
        [
            parse_invocation(["autoplay_set", playlist_id, str(set_id)]),
            parse_invocation(["load", str(deck), entries[0]]),
            parse_invocation(["play", str(deck)]),
        ]
    )
    require_steps_succeeded(await engine_json(ctx, "POST", COMMANDS_PATH, order))
    await _wait_set_play_deck(ctx, deck, entries[0], require_master=False)
    master = single(parse_invocation(["master", str(deck)]))
    require_steps_succeeded(await engine_json(ctx, "POST", COMMANDS_PATH, master))
    await _wait_set_play_deck(ctx, deck, entries[0], require_master=True)
    return {"set_id": set_id, "deck": deck, "first": entries[0], "tracks": len(entries)}


async def _set_update_parts(ctx: ToolContext, args: dict[str, Any]) -> Any:
    base = _playlist_path(args)
    set_id = _set_id(args, required=True)
    parts = _parts(args, required=True)
    updated = await engine_json(ctx, "PUT", f"{base}/sets/{set_id}/parts", {"parts": parts})
    return {"set": _compact_set(updated, with_entries=True)}


async def _set_target(ctx: ToolContext, args: dict[str, Any]) -> Any:
    base = _playlist_path(args)
    if "target_s" not in args:
        raise ToolFailure("invalid_arguments", "target_s is required: seconds (3600 is an hour), or null to clear")
    target_s = number_arg(args, "target_s", low=1.0, high=MAX_TARGET_S)
    return (await engine_call(ctx, "PUT", f"{base}/set-target", {"target_s": target_s})).body


async def _set_skip(ctx: ToolContext, args: dict[str, Any]) -> Any:
    base = _playlist_path(args)
    stable_id = text_arg(args, "stable_id", required=True)
    skipped = _flag(args, "skipped")
    path = f"{base}/set-skips/{quote(str(stable_id), safe='')}"
    return (await engine_call(ctx, "PUT", path, {"skipped": skipped})).body


_PLAYLIST_ID = {"type": "string", "description": "The playlist's playlist_id."}
_SET_ID = {"type": "integer", "minimum": 1, "description": "A named set's set_id (from set_list)."}
_PARTS = {
    "type": "array",
    "items": {"type": "integer", "minimum": 1},
    "minItems": 1,
    "maxItems": MAX_PARTS,
    "description": "Component ids in slot order (GET /api/v1/playlists/{id}/components).",
}
_SUMMARY = (
    "The summary is {playlist_id, played_s, target_s, over_s, skipped, skipped_ids, clashes, readout}; "
    "played_s leaves skipped tracks out, over_s is negative while under target."
)

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="set_list",
        description=(
            "The named sets saved on one playlist: each {set_id, name, play_count, parts, entry_count, "
            "updated_at}. An unknown playlist fails engine_error naming 404. "
            "CLI: opendj api GET /api/v1/playlists/{playlist_id}/sets; MCP: app_state with that path."
        ),
        parameters={
            "type": "object",
            "properties": {"playlist_id": _PLAYLIST_ID},
            "required": ["playlist_id"],
        },
        gate="read",
        run=_set_list,
    ),
    ToolSpec(
        name="set_show",
        description=(
            "One playlist as a set: its summary (target length, played length, skips, key clashes) and, "
            "with set_id, that named set's ordered entries, parts and runs. " + _SUMMARY + " "
            "CLI: opendj set summary <playlist_id>; MCP: set_summary."
        ),
        parameters={
            "type": "object",
            "properties": {"playlist_id": _PLAYLIST_ID, "set_id": _SET_ID},
            "required": ["playlist_id"],
        },
        gate="read",
        run=_set_show,
    ),
    ToolSpec(
        name="set_create",
        description=(
            "Save a named set on a playlist: a snapshot of its current order (or of the play order "
            "from_play_order), your own running order of its tracks (stable_ids, in play order), "
            "or a route of component ids (parts). Answers {set}. For a set of a length the user "
            "named, use set_build instead. "
            "CLI: opendj set create <playlist_id> <name> [--ids SID,SID]; MCP: set_create."
        ),
        parameters={
            "type": "object",
            "properties": {
                "playlist_id": _PLAYLIST_ID,
                "name": {"type": "string", "description": "The set's name, unique on the playlist."},
                "from_play_order": {"type": "string", "description": "A saved play order's name to snapshot."},
                "parts": _PARTS,
                "minutes": {
                    "type": "number",
                    "description": "The length the user asked for, if any; a snapshot far from it is refused.",
                },
                "stable_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "The playlist's tracks in the order to play them; an unknown id is refused.",
                },
            },
            "required": ["playlist_id", "name"],
        },
        gate="confirm",
        run=_set_create,
    ),
    ToolSpec(
        name="set_build",
        description=(
            "Make a named set of the length the user asked for: orders the playlist with the app's own "
            "solver (tempo, key and energy), keeps the opening tracks up to minutes, saves them, reads the "
            "saved set back and answers {set_id, count, minutes, order, checked, note}. Use this, not "
            "set_create, whenever the user names a length. Say the count, minutes and order it answers; "
            "never say a set is built before this answers. CLI: opendj api POST "
            "/api/v1/play-it/{playlist_id}/solve then POST /api/v1/playlists/{playlist_id}/sets; MCP: none."
        ),
        parameters={
            "type": "object",
            "properties": {
                "playlist_id": _PLAYLIST_ID,
                "name": {"type": "string", "description": "The set's name, unique on the playlist."},
                "minutes": {"type": "number", "minimum": 1, "maximum": MAX_SET_MINUTES},
            },
            "required": ["playlist_id", "name", "minutes"],
        },
        gate="confirm",
        run=_set_build,
    ),
    ToolSpec(
        name="set_play",
        description=(
            "Play a saved Set with Auto DJ: the Set's tracks become Auto DJ's whole list, in the Set's "
            "order, stopping at its end; its first track loads on a silent deck (deck, or the first silent "
            "one) and plays. Waits for presented playback, then hands master to that deck and verifies "
            "ownership, leaving other playing decks running. Answers {set_id, deck, first, tracks} "
            "only after handover; fails if presentation or ownership cannot be confirmed within five "
            "seconds per phase. Refuses a deck that is playing. CLI: opendj autoplay_set <playlist_id> "
            "<set_id>, then load and play; verify api GET /api/v1/state/ui-mirror shows that track "
            "presented, then opendj master <deck> and verify mirror ownership; MCP: command and app_state."
        ),
        parameters={
            "type": "object",
            "properties": {
                "playlist_id": _PLAYLIST_ID,
                "set_id": _SET_ID,
                "deck": {"type": "integer", "minimum": 1, "maximum": 4, "description": "A silent deck to start on."},
            },
            "required": ["playlist_id", "set_id"],
        },
        gate="confirm",
        run=_set_play,
    ),
    ToolSpec(
        name="set_update_parts",
        description=(
            "Replace a named set's route with new component ids; past runs keep what they played. "
            "Answers {set}. CLI: opendj api PUT /api/v1/playlists/{playlist_id}/sets/{set_id}/parts; MCP: none."
        ),
        parameters={
            "type": "object",
            "properties": {"playlist_id": _PLAYLIST_ID, "set_id": _SET_ID, "parts": _PARTS},
            "required": ["playlist_id", "set_id", "parts"],
        },
        gate="confirm",
        run=_set_update_parts,
    ),
    ToolSpec(
        name="set_target",
        description=(
            "Set the playlist's target set length in seconds (3600 is an hour), or null to clear it. "
            "Answers the new summary. " + _SUMMARY + " "
            "CLI: opendj set target <playlist_id> <minutes>|clear; MCP: set_target."
        ),
        parameters={
            "type": "object",
            "properties": {
                "playlist_id": _PLAYLIST_ID,
                "target_s": {"type": ["number", "null"], "minimum": 1, "maximum": MAX_TARGET_S},
            },
            "required": ["playlist_id", "target_s"],
        },
        gate="confirm",
        run=_set_target,
    ),
    ToolSpec(
        name="set_skip",
        description=(
            "Mark one playlist track skip-in-set (kept as a backup, left out of the played length), "
            "or skipped=false to bring it back. Answers the new summary. "
            "CLI: opendj set skip <playlist_id> <stable_id> [off]; MCP: set_skip."
        ),
        parameters={
            "type": "object",
            "properties": {
                "playlist_id": _PLAYLIST_ID,
                "stable_id": {"type": "string", "description": "A track in the playlist."},
                "skipped": {"type": "boolean"},
            },
            "required": ["playlist_id", "stable_id", "skipped"],
        },
        gate="confirm",
        run=_set_skip,
    ),
)
