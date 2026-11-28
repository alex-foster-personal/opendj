"""Find a named Set (or a playlist) by name in one call: ``set_find``.

Named Sets live under each playlist (``/api/v1/playlists/{id}/sets``), so
finding "the vocal set" meant listing playlists and then each playlist's sets
one tool call at a time. In the megamac wargame that burned all eight steps of
a turn in 6 of 9 set turns and ended with an empty reply. This tool reads the
playlists and every playlist's sets in one call and returns the matches with
the ids the other set tools take.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json
from apps.engine_core.assistant.oj_tools._args import text_arg

PLAYLISTS_PATH: str = "/api/v1/playlists"
#: Parallel reads of per-playlist sets.
CONCURRENCY: int = 16
MAX_MATCHES: int = 10


def name_matches(query: str, name: str) -> bool:
    """Every word of the query appears in the name, ignoring case ("vocal set" finds "60 Min Vocal Set")."""
    words = query.casefold().split()
    folded = name.casefold()
    return bool(words) and all(word in folded for word in words)


async def _sets_of(ctx: ToolContext, gate: asyncio.Semaphore, playlist: dict[str, Any]) -> list[dict[str, Any]]:
    async with gate:
        page = await engine_json(ctx, "GET", f"{PLAYLISTS_PATH}/{quote(str(playlist['playlist_id']), safe='')}/sets")
    return [
        {
            "playlist_id": playlist["playlist_id"],
            "playlist_name": playlist["name"],
            "set_id": row["id"],
            "name": row["name"],
            "entry_count": len(row.get("entries") or []),
            "play_count": row.get("play_count"),
        }
        for row in page.get("sets", [])
    ]


async def _set_find(ctx: ToolContext, args: dict[str, Any]) -> Any:
    query = text_arg(args, "name", required=True)
    assert query is not None
    if not query.split():
        raise ToolFailure("invalid_arguments", "name must have at least one word")
    playlists = [
        row for row in await engine_json(ctx, "GET", f"{PLAYLISTS_PATH}?availability=skip") if row.get("playlist_id")
    ]
    gate = asyncio.Semaphore(CONCURRENCY)
    every_set = [row for rows in await asyncio.gather(*(_sets_of(ctx, gate, p) for p in playlists)) for row in rows]
    sets = [row for row in every_set if name_matches(query, row["name"])]
    named_playlists = [
        {"playlist_id": p["playlist_id"], "name": p["name"]} for p in playlists if name_matches(query, p["name"])
    ]
    out: dict[str, Any] = {
        "sets": sets[:MAX_MATCHES],
        "playlists": named_playlists[:MAX_MATCHES],
        "total_sets_searched": len(every_set),
    }
    if not sets and not named_playlists:
        out["hint"] = (
            f"no Set or playlist is named like {query!r}; saved Set names: "
            + ", ".join(sorted({row["name"] for row in every_set})[:20])
            if every_set
            else f"no Set or playlist is named like {query!r}, and no Sets are saved yet"
        )
    return out


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="set_find",
        description=(
            "Find a saved Set, or a playlist, by name in one call across every playlist: matches have every word "
            "of name, any case. Returns sets [{playlist_id, playlist_name, set_id, name, entry_count, "
            "play_count}] and playlists [{playlist_id, name}], or a hint listing saved Set names. Use this "
            "instead of listing playlists and their sets one by one. "
            "CLI: opendj api GET /api/v1/playlists/{playlist_id}/sets; MCP: app_state with that path."
        ),
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Words of the Set or playlist name."}},
            "required": ["name"],
        },
        gate="read",
        run=_set_find,
    ),
)
