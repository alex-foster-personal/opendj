"""Plain names for the track and playlist ids in a tool call, for the approval card (OJ visual F1).

A DJ cannot judge "Load track 3dc139adf5b1..." before pressing Do it. The engine
reads its own library for each id the call names and sends the names beside the
call; the card shows them and, where a name cannot be found, says "a track" or
"a playlist", never the id. The ids stay in the call's arguments.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.core_tools import engine_json

_log = logging.getLogger(__name__)

#: Argument keys that hold one track id, a list of them, or one playlist id.
TRACK_KEYS: tuple[str, ...] = ("stable_id", "survivor")
TRACK_LIST_KEYS: tuple[str, ...] = ("stable_ids",)
PLAYLIST_KEYS: tuple[str, ...] = ("playlist_id",)
#: Most track ids looked up for one call; a bulk edit's card counts the rest.
MAX_TRACKS: int = 10


def track_display(row: Mapping[str, Any]) -> str | None:
    """'Title by Artist', or the title alone; None without a title."""
    title = str(row.get("title") or "").strip()
    if not title:
        return None
    artist = ", ".join(part.strip() for part in str(row.get("artist") or "").split(",") if part.strip())
    return f"{title} by {artist}" if artist else title


def _track_ids(arguments: Mapping[str, Any]) -> list[str]:
    ids = [arguments[k] for k in TRACK_KEYS if isinstance(arguments.get(k), str) and arguments[k]]
    for key in TRACK_LIST_KEYS:
        value = arguments.get(key)
        if isinstance(value, list):
            ids.extend(v for v in value if isinstance(v, str) and v)
    return list(dict.fromkeys(ids))[:MAX_TRACKS]


async def display_names(ctx: ToolContext, arguments: Mapping[str, Any]) -> dict[str, str]:
    """``{id: plain name}`` for every track and playlist id in ``arguments`` that resolves."""
    names: dict[str, str] = {}
    for stable_id in _track_ids(arguments):
        try:
            row = await engine_json(ctx, "GET", f"/api/v1/tracks/{quote(stable_id, safe='')}")
        except ToolFailure as exc:
            _log.info("no card name for track %s: %s", stable_id, exc.message)
            continue
        if isinstance(row, Mapping) and (name := track_display(row)):
            names[stable_id] = name
    playlist_ids = {str(arguments[k]) for k in PLAYLIST_KEYS if arguments.get(k) not in (None, "")}
    if playlist_ids:
        try:
            rows = await engine_json(ctx, "GET", "/api/v1/playlists?availability=skip")
        except ToolFailure as exc:
            _log.info("no card names for playlists: %s", exc.message)
            rows = []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, Mapping) and str(row.get("playlist_id")) in playlist_ids and row.get("name"):
                names[str(row["playlist_id"])] = str(row["name"])
    return names


__all__ = ["MAX_TRACKS", "PLAYLIST_KEYS", "TRACK_KEYS", "TRACK_LIST_KEYS", "display_names", "track_display"]
