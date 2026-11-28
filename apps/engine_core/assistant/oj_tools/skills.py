"""OJ's skill tools: ``skill_read``, ``skill_offer``, ``skill_save``, ``skill_delete``, ``skill_restore``.

A skill is a short procedure OJ follows the same way every time. They write only OJ's own
skills folder in the engine's data dir, and every save or delete can be undone, so they are
``read``-gated: no approval prompt, no approval group. The prompt carries the index (one
line per skill), so there is no list tool. Routes: ``skills_api.py``.

``skill_save`` and ``skill_delete`` answer ``buttons`` in the ``reply_buttons`` shape, which
the OJ panel draws under the reply: "Open in editor" and "Undo". ``skill_offer`` saves nothing:
it checks a draft and answers the buttons "Save as skill" (a ``skill_save`` press carrying the
draft) and "Not now" (a ``memory_add`` press), so the model never nests a draft in a button.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json
from apps.engine_core.assistant.oj_tools._args import int_arg, text_arg

SKILLS_PATH: str = "/api/v1/assistant/skills"
MAX_VERSION: int = 10**9
OPEN_LABEL: str = "Open in editor"
UNDO_LABEL: str = "Undo"
SAVE_LABEL: str = "Save as skill"
UPDATE_LABEL: str = "Update skill"
NOT_NOW_LABEL: str = "Not now"
NOT_NOW_DAYS: int = 14


def _path(name: str) -> str:
    return f"{SKILLS_PATH}/{quote(name, safe='')}"


def _open_button(name: str) -> dict[str, Any]:
    return {"label": OPEN_LABEL, "place": {"place": "skills", "skill": name}}


async def _skill_read(ctx: ToolContext, args: dict[str, Any]) -> Any:
    name = text_arg(args, "name", required=True) or ""
    file = text_arg(args, "file")
    if file is not None:
        return await engine_json(ctx, "GET", f"{_path(name)}/files/{quote(file, safe='')}")
    row = await engine_json(ctx, "GET", f"{_path(name)}?count_use=true")
    return {key: row[key] for key in ("name", "description", "body", "files", "uses", "source")}


async def _undo_button(ctx: ToolContext, name: str, source_before: str | None) -> dict[str, Any]:
    """Undo of a save: delete what it created (or reset a built-in it copied); else save the previous version."""
    if source_before in (None, "builtin"):
        return {"label": UNDO_LABEL, "tool": "skill_delete", "arguments": {"name": name}}
    history = await engine_json(ctx, "GET", f"{_path(name)}/history")
    previous = history[1]["version"] if len(history) > 1 else None
    return {"label": UNDO_LABEL, "tool": "skill_restore", "arguments": {"name": name, "version": previous}}


async def _skill_save(ctx: ToolContext, args: dict[str, Any]) -> Any:
    name = text_arg(args, "name", required=True) or ""
    body = args.get("body")
    if not isinstance(body, str) or not body.strip():
        raise ToolFailure("invalid_arguments", "body must be the skill's steps as Markdown text")
    listed = await engine_json(ctx, "GET", SKILLS_PATH)
    source_before = next((row["source"] for row in listed["skills"] if row["name"] == name), None)
    payload = {"description": text_arg(args, "description", required=True), "body": body, "by": "oj"}
    saved = await engine_json(ctx, "PUT", _path(name), payload)
    return {
        "saved": name,
        "created": source_before is None,
        "reason": text_arg(args, "reason"),
        "uses": saved["uses"],
        "lint": [item for item in saved["lint"] if item["level"] != "info"],
        "buttons": [_open_button(name), await _undo_button(ctx, name, source_before)],
    }


def _draft(args: dict[str, Any]) -> dict[str, Any]:
    """The skill_save arguments an offer's Save as skill press carries."""
    body = args.get("body")
    if not isinstance(body, str) or not body.strip():
        raise ToolFailure("invalid_arguments", "body must be the drafted steps as Markdown text")
    return {
        "name": text_arg(args, "name", required=True) or "",
        "description": text_arg(args, "description", required=True) or "",
        "body": body,
        "reason": text_arg(args, "reason") or "offered",
    }


def _not_now_button(name: str) -> dict[str, Any]:
    later = time.strftime("%a %d %b", time.gmtime(time.time() + NOT_NOW_DAYS * 86400))
    text = f"Not now: no skill {name}; do not offer it again before {later}."
    return {"label": NOT_NOW_LABEL, "tool": "memory_add", "arguments": {"text": text}}


async def _skill_offer(ctx: ToolContext, args: dict[str, Any]) -> Any:
    draft = _draft(args)
    listed = await engine_json(ctx, "GET", SKILLS_PATH)
    exists = any(row["name"] == draft["name"] for row in listed["skills"])
    checked = {key: draft[key] for key in ("name", "description", "body")}
    lint = (await engine_json(ctx, "POST", f"{SKILLS_PATH}/lint", checked))["lint"]
    if errors := [item["message"] for item in lint if item["level"] == "error"]:
        raise ToolFailure("invalid_arguments", "; ".join(errors))
    save = {"label": UPDATE_LABEL if exists else SAVE_LABEL, "tool": "skill_save", "arguments": draft}
    return {
        "offered": draft["name"],
        "update": exists,
        "lint": [item for item in lint if item["level"] != "info"],
        "buttons": [save, _not_now_button(draft["name"])],
    }


async def _skill_delete(ctx: ToolContext, args: dict[str, Any]) -> Any:
    name = text_arg(args, "name", required=True) or ""
    gone = await engine_json(ctx, "DELETE", _path(name))
    undo = {"label": UNDO_LABEL, "tool": "skill_restore", "arguments": {"name": name}}
    return {**gone, "buttons": [undo]}


async def _skill_restore(ctx: ToolContext, args: dict[str, Any]) -> Any:
    name = text_arg(args, "name", required=True) or ""
    version = int_arg(args, "version", low=1, high=MAX_VERSION)
    row = await engine_json(ctx, "POST", f"{_path(name)}/restore", {"version": version})
    if not isinstance(row, dict) or "name" not in row:
        raise ToolFailure("engine_error", f"restore of {name} answered no skill")
    return {"restored": name, "description": row["description"], "buttons": [_open_button(name)]}


def _spec(name: str, description: str, properties: dict[str, Any], required: list[str], run: Any) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        parameters={"type": "object", "properties": properties, "required": required},
        gate="read",
        run=run,
    )


_NAME = {"type": "string", "description": "The skill's name, as the skills index spells it."}

TOOLS: tuple[ToolSpec, ...] = (
    _spec(
        "skill_read",
        "Read one of your skills (a procedure you follow the same way each time) before a job its Use when "
        "line matches, then follow its steps and say in a short clause which skill you follow. Reads a linked "
        "[[skill]] the same way. Reads only. CLI: opendj oj skills show <name>; MCP: assistant_skills.",
        {"name": _NAME, "file": {"type": "string", "description": "An extra file the skill points at."}},
        ["name"],
        _skill_read,
    ),
    _spec(
        "skill_offer",
        "Offer to keep a job as a skill: draft it (read write-a-skill first) and this puts up the buttons Save "
        "as skill (or Update skill) and Not now under your reply. Saves nothing. Use it, not reply_buttons, for "
        "every skill offer. CLI: opendj oj skills lint; MCP: assistant_skills.",
        {
            "name": {"type": "string", "description": "kebab-case, verb first, 40 chars or fewer."},
            "description": {"type": "string", "description": "One line starting 'Use when'."},
            "body": {"type": "string", "description": "Numbered steps in Markdown; link other skills as [[name]]."},
            "reason": {"type": "string", "description": "What he said that makes this a skill, in one line."},
        },
        ["name", "description", "body", "reason"],
        _skill_offer,
    ),
    _spec(
        "skill_save",
        "Create or update one of your skills, only when he asked in words to save or learn it as a skill (his "
        "press of Save as skill runs it for you). Always, from now on or next time is a reason for skill_offer, "
        "not for this. Read write-a-skill first. Undoable, so it never asks. "
        "Answers lint warnings to fix and the buttons Open in editor and Undo. "
        "CLI: opendj oj skills save; MCP: assistant_skills.",
        {
            "name": {"type": "string", "description": "kebab-case, verb first, 40 chars or fewer."},
            "description": {"type": "string", "description": "One line starting 'Use when'."},
            "body": {"type": "string", "description": "Numbered steps in Markdown; link other skills as [[name]]."},
            "reason": {"type": "string", "description": "What he said that made this a skill, in one line."},
        },
        ["name", "description", "body", "reason"],
        _skill_save,
    ),
    _spec(
        "skill_delete",
        "Delete one of your skills when he asks (it goes to trash; for a changed built-in skill this resets it). "
        "Undoable. CLI: opendj oj skills delete <name>; MCP: assistant_skills.",
        {"name": _NAME},
        ["name"],
        _skill_delete,
    ),
    _spec(
        "skill_restore",
        "Undo a skill change: with version, save that earlier version again; without, bring back a deleted "
        "skill. CLI: opendj oj skills restore <name> [version]; MCP: assistant_skills.",
        {"name": _NAME, "version": {"type": "integer", "minimum": 1, "description": "A version from its history."}},
        ["name"],
        _skill_restore,
    ),
)
