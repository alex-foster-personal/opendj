"""The Set notes pad (SETNOTE-6340): ``set_notes_read`` and ``set_notes_write``.

The pad the owner opens with the right-Cmd tap keeps one markdown note per
scope in state.db behind ``GET/PUT /api/v1/set-notes/{scope}``. Scopes:
``scratch`` (the loose pad), ``playlist:<playlist_id>`` (a playlist's note) and
``playlist_set:<set_id>`` (a named set's note, the set_id from ``set_list``).
When the owner asks for set notes, OJ writes them here so they show in the pad,
not as a block of text in the chat. An unsaved scope reads as empty at rev 0;
a replacing write sends the rev ``set_notes_read`` answered, so a note the
owner saved after OJ read it is never overwritten (the engine answers 409 and
the tool fails naming it).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json
from apps.engine_core.assistant.oj_tools._args import int_arg, text_arg

# ----- configuration ------------------------------------------------------
SET_NOTES_PATH: str = "/api/v1/set-notes"
#: The engine's own scope grammar (apps/set_notes/store.py), checked before any call.
SCOPE_RE: re.Pattern[str] = re.compile(r"^(scratch|playlist:[^\s:/]+|playlist_set:\d+)$")
#: About 40 pages of notes: a bigger body is a runaway generation, not a set note.
MAX_BODY_CHARS: int = 100_000


# ----- helpers ------------------------------------------------------------
def _scope(args: dict[str, Any]) -> str:
    scope = text_arg(args, "scope", required=True)
    if scope is None or not SCOPE_RE.fullmatch(scope):
        raise ToolFailure(
            "invalid_arguments",
            f"scope must be 'scratch', 'playlist:<playlist_id>' or 'playlist_set:<set_id>', got {scope!r}",
        )
    return scope


async def _current(ctx: ToolContext, scope: str) -> dict[str, Any] | None:
    """The saved note, or None when the scope has none yet (the engine's 404)."""
    try:
        note: dict[str, Any] = await engine_json(ctx, "GET", f"{SET_NOTES_PATH}/{quote(scope, safe='')}")
    except ToolFailure as exc:
        if exc.code == "engine_error" and "-> 404:" in exc.message:
            return None
        raise
    return note


# ----- tools --------------------------------------------------------------
async def _set_notes_read(ctx: ToolContext, args: dict[str, Any]) -> Any:
    scope = _scope(args)
    note = await _current(ctx, scope)
    if note is None:
        return {"scope": scope, "body_md": "", "rev": 0}
    return {"scope": scope, "body_md": note["body_md"], "rev": note["rev"]}


async def _set_notes_write(ctx: ToolContext, args: dict[str, Any]) -> Any:
    scope = _scope(args)
    body = text_arg(args, "body_md", required=True) or ""
    if len(body) > MAX_BODY_CHARS:
        raise ToolFailure("invalid_arguments", f"body_md is {len(body)} characters; at most {MAX_BODY_CHARS}")
    append = args.get("append", False)
    if not isinstance(append, bool):
        raise ToolFailure("invalid_arguments", f"append must be true or false, got {append!r}")
    base_rev = int_arg(args, "base_rev", low=0, high=2**31 - 1)
    if base_rev is None and not append:
        raise ToolFailure(
            "invalid_arguments",
            "base_rev is required to replace a note: pass the rev set_notes_read answered (0 for a scope with no note)",
        )
    note = await _current(ctx, scope)
    if append and note is not None and note["body_md"]:
        body = f"{note['body_md']}\n\n{body}"
    keep = note or {}
    put = {
        "body_md": body,
        "x": keep.get("x"),
        "y": keep.get("y"),
        "w": keep.get("w"),
        "h": keep.get("h"),
        "visible": bool(keep.get("visible", False)),
        "base_rev": base_rev if base_rev is not None else int(keep.get("rev", 0)),
    }
    saved = await engine_json(ctx, "PUT", f"{SET_NOTES_PATH}/{quote(scope, safe='')}", put)
    return {"scope": scope, "rev": saved["rev"], "chars": len(saved["body_md"])}


_SCOPE = {
    "type": "string",
    "description": "scratch, playlist:<playlist_id>, or playlist_set:<set_id> (set_id from set_list).",
}

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="set_notes_read",
        description=(
            "Read the Set notes pad for one scope: {scope, body_md, rev}; a scope with no note reads "
            "empty at rev 0. CLI: opendj api GET /api/v1/set-notes/{scope}; MCP: app_state with that path."
        ),
        parameters={"type": "object", "properties": {"scope": _SCOPE}, "required": ["scope"]},
        gate="read",
        run=_set_notes_read,
    ),
    ToolSpec(
        name="set_notes_write",
        description=(
            "Write the Set notes pad for one scope (markdown). When the user asks for set notes, a plan "
            "or a running order, write it here, not as text in the chat, then say it is in Set notes. "
            "Write each track as a link, [[track:STABLE_ID|Artist - Title]], so it is clickable and "
            "loads to a deck from the pad. "
            "append=true adds below what is there; otherwise the note is replaced. To replace, read it "
            "first with set_notes_read and pass its rev as base_rev. A 409 means the user saved since that "
            "read: read it again, merge his text and write with the new rev. Answers {scope, rev, "
            "chars}. CLI: opendj api PUT /api/v1/set-notes/{scope}; MCP: none."
        ),
        parameters={
            "type": "object",
            "properties": {
                "scope": _SCOPE,
                "body_md": {"type": "string", "description": "The note, markdown."},
                "append": {"type": "boolean", "description": "Add below the current note instead of replacing it."},
                "base_rev": {
                    "type": "integer",
                    "minimum": 0,
                    "description": (
                        "The rev set_notes_read answered; required to replace (0 for a scope with no note), "
                        "optional with append."
                    ),
                },
            },
            "required": ["scope", "body_md"],
        },
        gate="confirm",
        run=_set_notes_write,
    ),
)
