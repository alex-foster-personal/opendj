"""Take the user somewhere: ``view_open`` opens a playlist, a set, a track, a deck, an app mode or the skill editor.

The tool checks the place (its arguments, and that the playlist, set or track
still exists) and answers ``{"place": {...}, "jumped": bool}``. The OJ panel
makes the move itself when ``jumped`` is true, so it works from every mode,
not only while the Gig page is open (page orders reach only that page).
While any deck is audible OJ never moves the screen on its own: the answer is
``jumped: false`` with a reason, and the reply offers a button instead. The
user's own click on that button always moves.

The same place is the bus verb ``view_open`` (``apps/opendj_cli/catalog.py``),
so ``opendj view_open place=playlist playlist_id=...`` and MCP ``command`` make
the identical move while the Gig page is open. Both sides parse the place with
the same keys (``VIEW_OPEN_KEYS``).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json
from apps.engine_core.assistant.oj_tools._args import int_arg, text_arg
from apps.opendj_cli.catalog import VIEW_OPEN_MODES, VIEW_OPEN_PLACES
from apps.opendj_cli.kinds import DECK_VALUES

# ----- configuration ------------------------------------------------------
PLAYLISTS_PATH: str = "/api/v1/playlists"
TRACKS_PATH: str = "/api/v1/tracks"
#: A sqlite rowid bound, as sets.py uses.
MAX_SET_ID: int = 2**63 - 1
#: Which arguments each place takes, in order; every other argument is refused.
PLACE_KEYS: dict[str, tuple[str, ...]] = {
    "playlist": ("playlist_id",),
    "set": ("playlist_id", "set_id"),
    "track": ("stable_id",),
    "deck": ("deck",),
    "mode": ("mode",),
    "skills": ("skill",),
}
VIEW_OPEN_KEYS: tuple[str, ...] = ("place", "playlist_id", "set_id", "stable_id", "deck", "mode", "skill")
SKILLS_PATH: str = "/api/v1/assistant/skills"
AUDIBLE_REASON: str = "A deck is playing, so OJ does not move the screen on its own; it offers a button instead."


# ----- argument checks ----------------------------------------------------
def check_place(args: dict[str, Any]) -> dict[str, Any]:
    """The place the arguments name, every key checked; ``invalid_arguments`` otherwise."""
    place = args.get("place")
    if place not in VIEW_OPEN_PLACES:
        raise ToolFailure("invalid_arguments", f"place must be one of {'|'.join(VIEW_OPEN_PLACES)}, got {place!r}")
    wanted = PLACE_KEYS[str(place)]
    if extra := sorted(key for key in VIEW_OPEN_KEYS[1:] if key not in wanted and args.get(key) is not None):
        raise ToolFailure("invalid_arguments", f"place {place} takes {', '.join(wanted)}, not {', '.join(extra)}")
    out: dict[str, Any] = {"place": place}
    for key in wanted:
        if key == "set_id":
            out[key] = int_arg(args, key, low=1, high=MAX_SET_ID)
        elif key == "deck":
            out[key] = int_arg(args, key, low=min(DECK_VALUES), high=max(DECK_VALUES))
        elif key == "mode":
            mode = args.get(key)
            if mode not in VIEW_OPEN_MODES:
                raise ToolFailure("invalid_arguments", f"mode must be one of {'|'.join(VIEW_OPEN_MODES)}, got {mode!r}")
            out[key] = mode
        elif key in ("playlist_id", "stable_id"):
            out[key] = text_arg(args, key, required=True)
        elif key == "skill":
            out[key] = text_arg(args, key)
            if out[key] is None:
                del out[key]
                continue
        if out[key] is None:
            raise ToolFailure("invalid_arguments", f"place {place} needs {key}")
    return out


# ----- existence ----------------------------------------------------------
async def _named(ctx: ToolContext, place: dict[str, Any]) -> dict[str, Any]:
    """The place plus the name the user knows it by; a missing playlist, set or track fails engine_error 404."""
    kind = place["place"]
    if kind == "playlist":
        playlist = await engine_json(ctx, "GET", f"{PLAYLISTS_PATH}/{quote(place['playlist_id'], safe='')}")
        return {**place, "name": playlist.get("name")}
    if kind == "set":
        base = f"{PLAYLISTS_PATH}/{quote(place['playlist_id'], safe='')}"
        named = await engine_json(ctx, "GET", f"{base}/sets/{place['set_id']}")
        return {**place, "name": named.get("name")}
    if kind == "track":
        track = await engine_json(ctx, "GET", f"{TRACKS_PATH}/{quote(place['stable_id'], safe='')}")
        return {**place, "name": track.get("title")}
    if kind == "skills":
        if "skill" in place:
            await engine_json(ctx, "GET", f"{SKILLS_PATH}/{quote(place['skill'], safe='')}")
        return place
    if kind in ("deck", "mode"):
        return place
    raise ToolFailure("invalid_arguments", f"unknown place {kind!r}")


# ----- tool run -----------------------------------------------------------
async def _view_open(ctx: ToolContext, args: dict[str, Any]) -> Any:
    place = await _named(ctx, check_place(args))
    if ctx.audible:
        return {"place": place, "jumped": False, "reason": AUDIBLE_REASON}
    return {"place": place, "jumped": True}


def _string(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


#: The JSON schema of a place, shared with reply_buttons' place buttons.
PLACE_PROPERTIES: dict[str, Any] = {
    "place": {"type": "string", "enum": list(VIEW_OPEN_PLACES), "description": "Where to go."},
    "playlist_id": _string("playlist and set: the playlist id (from playlist_list)."),
    "set_id": {"type": "integer", "minimum": 1, "description": "set: the set id (from set_list)."},
    "stable_id": _string("track: the track's stable id."),
    "deck": {
        "type": "integer",
        "minimum": min(DECK_VALUES),
        "maximum": max(DECK_VALUES),
        "description": "deck: the deck number.",
    },
    "mode": {"type": "string", "enum": list(VIEW_OPEN_MODES), "description": "mode: the app mode."},
    "skill": _string("skills: one skill's name to open the editor on (optional; none opens the list)."),
}

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="view_open",
        description=(
            "Take the user to a place on screen: a playlist, a named set inside a playlist (its tab), a track "
            "(track info), a deck, the skill editor (skills, optionally on one skill), or an app mode "
            "(performance is Gig, library-management is Practice, library is Library, music-player is Player). "
            "Call it only when the user's message asks to be shown or taken there ('show me', 'open', 'take me "
            "to', 'go to'); otherwise offer the place as a reply_buttons button. A layout preset is not a mode: "
            "to switch mode use "
            "this tool, never view_layout_preset. While a deck is audible it does not move the screen and answers "
            "jumped false. A playlist, set or track that does not exist fails engine_error naming 404. "
            "CLI: opendj view_open place=<place> ...; MCP: command."
        ),
        parameters={"type": "object", "properties": PLACE_PROPERTIES, "required": ["place"]},
        gate="confirm",
        run=_view_open,
    ),
)
