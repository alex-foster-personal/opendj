"""Run a set and keep watching it: ``set_run``, ``duty_list`` and ``duty_cancel``.

``set_run`` starts a set the way the app is built to play one: the set's
playlist on screen, its first track on a deck the room cannot hear with fader
and crossfader so it is audible, Auto DJ on, play. It then reads back that a
deck plays and Auto DJ is on before it reports ``running``, and starts a duty
(``duties.py``) that keeps the set playing after OJ's reply ends. When music
is already playing it touches no deck: it turns Auto DJ on and watches.

Duties live behind ``/api/v1/assistant/duties`` (``duties_api.py``), the same
routes ``opendj oj duties`` and MCP ``assistant_duties`` use.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import COMMANDS_PATH, MIRROR_PATH, engine_json, require_steps_succeeded
from apps.engine_core.assistant.duties import Snapshot, pick_free_deck, snapshot, start_orders
from apps.engine_core.assistant.oj_tools._args import bool_arg, int_arg, text_arg
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import InvocationError, parse_invocation

# ----- configuration ------------------------------------------------------
PLAYLISTS_PATH: str = "/api/v1/playlists"
DUTIES_PATH: str = "/api/v1/assistant/duties"
MAX_SET_TRACKS: int = 500
#: How long set_run waits for the page to report the deck playing.
VERIFY_S: float = 4.0
VERIFY_STEP_S: float = 0.25
UI_PREFS_PATH: str = "/api/v1/ui-prefs"
MAX_ID: int = 2**63 - 1


# ----- helpers ------------------------------------------------------------
async def _order(ctx: ToolContext, tokens: list[str]) -> None:
    try:
        order = single(parse_invocation(tokens))
    except (InvocationError, ValueError) as exc:
        raise ToolFailure("invalid_arguments", str(exc)) from exc
    require_steps_succeeded(await engine_json(ctx, "POST", COMMANDS_PATH, order))


async def _set_tracks(ctx: ToolContext, playlist_id: str, set_id: int | None) -> tuple[str, list[str]]:
    """The set's title and ordered track ids: a named set's entries, else the playlist's own order."""
    base = f"{PLAYLISTS_PATH}/{quote(playlist_id, safe='')}"
    if set_id is not None:
        row = await engine_json(ctx, "GET", f"{base}/sets/{set_id}")
        entries = sorted(row["entries"], key=lambda entry: entry["position"])
        return f'"{row["name"]}"', [entry["stable_id"] for entry in entries]
    page = await engine_json(ctx, "GET", f"{base}/tracks?limit={MAX_SET_TRACKS}&offset=0")
    return "the playlist", [row["stable_id"] for row in page["tracks"]]


async def _keep_play_order(ctx: ToolContext) -> None:
    """Auto DJ follows the pane's order only with Keep play order on (the AutoPlay menu toggle)."""
    prefs = await engine_json(ctx, "GET", UI_PREFS_PATH)
    if prefs.get("auto_play_enforce_order") is not True:
        await engine_json(ctx, "PUT", UI_PREFS_PATH, {"auto_play_enforce_order": True})


async def _snap(ctx: ToolContext) -> Snapshot:
    snap = snapshot(await engine_json(ctx, "GET", MIRROR_PATH))
    if snap is None:
        raise ToolFailure("no_performance_page", "the player page is not open, so a set cannot start")
    return snap


async def _verify(ctx: ToolContext, deck: int | None) -> tuple[Snapshot, dict[str, bool]]:
    """Read back until the deck plays and Auto DJ is on, or VERIFY_S passes."""
    waited = 0.0
    while True:
        snap = await _snap(ctx)
        playing = any(d.playing for d in snap.decks.values()) if deck is None else snap.decks[deck].playing
        checks = {"playing": playing, "autoplay_on": snap.autoplay_enabled}
        if all(checks.values()) or waited >= VERIFY_S:
            return snap, checks
        await asyncio.sleep(VERIFY_STEP_S)
        waited += VERIFY_STEP_S


# ----- tools --------------------------------------------------------------
async def _set_run(ctx: ToolContext, args: dict[str, Any]) -> Any:
    playlist_id = text_arg(args, "playlist_id", required=True)
    assert playlist_id is not None
    set_id = int_arg(args, "set_id", low=1, high=MAX_ID)
    watch_only = bool_arg(args, "watch_only") if "watch_only" in args else False
    title, track_ids = await _set_tracks(ctx, playlist_id, set_id)
    if not track_ids:
        raise ToolFailure("invalid_arguments", "that set has no tracks")
    snap = await _snap(ctx)
    playing = next((d for d in snap.decks.values() if d.playing and d.stable_id), None)
    started_deck: int | None = None
    if watch_only:
        pass
    elif playing is not None:
        await _order(ctx, ["autoplay", "enabled=true", "by_user=true"])
    else:
        started_deck = pick_free_deck(snap, None)
        if started_deck is None:
            raise ToolFailure("command_failed", "every deck is busy, so the set cannot start")
        await _order(ctx, ["browser_select_playlist", f"playlist_id={playlist_id}", f"stable_id={track_ids[0]}"])
        await _keep_play_order(ctx)
        await _order(ctx, ["autoplay", "enabled=true", "by_user=true"])
        for tokens in start_orders(started_deck, track_ids[0], snap.assign.get(started_deck), load=True):
            await _order(ctx, tokens)
    after, checks = await _verify(ctx, started_deck)
    current = next((d.stable_id for d in after.decks.values() if d.playing and d.stable_id in track_ids), None)
    duty = await engine_json(
        ctx,
        "POST",
        DUTIES_PATH,
        {
            "title": title,
            "track_ids": track_ids,
            "playlist_id": playlist_id,
            "set_id": set_id,
            "watch_only": watch_only,
            "current_id": current,
        },
    )
    return {
        "running": all(checks.values()) and not watch_only,
        "checks": checks,
        "started_deck": started_deck,
        "track_count": len(track_ids),
        "duty": {"id": duty["id"], "line": duty["line"], "watch_only": duty["watch_only"]},
    }


async def _duty_list(ctx: ToolContext, args: dict[str, Any]) -> Any:
    duty_id = text_arg(args, "duty_id")
    if duty_id is not None:
        return await engine_json(ctx, "GET", f"{DUTIES_PATH}/{quote(duty_id, safe='')}")
    return await engine_json(ctx, "GET", f"{DUTIES_PATH}?live=false")


async def _duty_cancel(ctx: ToolContext, args: dict[str, Any]) -> Any:
    duty_id = text_arg(args, "duty_id", required=True)
    reason = text_arg(args, "reason") or "you asked me to stop"
    assert duty_id is not None
    return await engine_json(ctx, "POST", f"{DUTIES_PATH}/{quote(duty_id, safe='')}/cancel", {"reason": reason})


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="set_run",
        description=(
            "Play or run a set and keep it playing after you reply: puts the set's first track on a free deck with "
            "fader and crossfader up, turns Keep play order and Auto DJ on, plays, reads back that it plays, then starts a duty that "
            "checks every few seconds and starts the next set track itself if the music stops or nothing is armed "
            "near a track's end. Use this whenever he asks to play or run a set; say the set is running only when "
            "running is true, otherwise say which check failed. If music already plays it touches no deck and only "
            "watches. One set duty at a time (a new one replaces it). The user approves each call. "
            "CLI: opendj oj duties; MCP: assistant_duties; HTTP: POST /api/v1/assistant/duties."
        ),
        parameters={
            "type": "object",
            "properties": {
                "playlist_id": {"type": "string", "description": "The set's playlist_id."},
                "set_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "A named set's set_id (set_list); omit to play the playlist in its own order.",
                },
                "watch_only": {"type": "boolean", "description": "Only watch and report; never touch the decks."},
            },
            "required": ["playlist_id"],
        },
        gate="confirm",
        run=_set_run,
    ),
    ToolSpec(
        name="duty_list",
        description=(
            "List the duties you are keeping (such as a set you are running): state, which track of the set, last "
            "check, and what you last did. With duty_id, read only that duty, including its ended or cancelled state; "
            "without it, list every duty. Reads only. CLI: opendj oj duties; MCP: assistant_duties."
        ),
        parameters={
            "type": "object",
            "properties": {"duty_id": {"type": "string", "description": "Read only this duty's id; omit to list all."}},
            "required": [],
        },
        gate="read",
        run=_duty_list,
    ),
    ToolSpec(
        name="duty_cancel",
        description=(
            "Stop a duty, such as watching a set, when he says stop or that he will take it from here. Touches no "
            "deck: the music keeps playing. The user approves each call. "
            "CLI: opendj oj duties cancel <id>; MCP: assistant_duties."
        ),
        parameters={
            "type": "object",
            "properties": {
                "duty_id": {"type": "string", "description": "The duty's id (duty_list)."},
                "reason": {"type": "string", "description": "Why, in his words."},
            },
            "required": ["duty_id"],
        },
        gate="confirm",
        run=_duty_cancel,
    ),
)
