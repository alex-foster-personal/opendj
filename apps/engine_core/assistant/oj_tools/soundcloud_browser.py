"""OJ's built-in SoundCloud browser (SC-16798): the upload path when the API app is not set up.

Each tool posts one step to ``/api/v1/shell/soundcloud-browser`` (the shell command bus,
``apps/webui/server/shell_soundcloud_browser.py``) and waits for the app's SoundCloud
window to answer. The user signs in himself in that window; the shell refuses to type
into a password field and a snapshot never carries a field's value, so OJ never sees or
enters a password. ``soundcloud_browser_stage_upload`` puts the set's recording into the
upload page and answers the title and tracklist to type; the user presses Save.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import quote

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json
from apps.engine_core.assistant.oj_tools._args import text_arg
from apps.engine_core.assistant.oj_tools.soundcloud import MAX_TAGS, SHARING

# ----- configuration ------------------------------------------------------
STEP_PATH: str = "/api/v1/shell/soundcloud-browser"
STAGE_PATH: str = f"{STEP_PATH}/stage-upload"
ROUTES: tuple[str, ...] = (STEP_PATH, STAGE_PATH)
#: A step waits for a selector up to 15 s in the page, plus load time.
STEP_TIMEOUT_S: float = 60.0
POLL_S: float = 0.25
MAX_TEXT: int = 5000


# ----- helpers ------------------------------------------------------------
async def _await_step(ctx: ToolContext, accepted: dict[str, Any]) -> dict[str, Any]:
    """Poll one step until the window answers; a refusal is ``command_failed`` with its reason."""
    command_id = str(accepted["command_id"])
    deadline = time.monotonic() + STEP_TIMEOUT_S
    while True:
        status = await engine_json(ctx, "GET", f"{STEP_PATH}/{quote(command_id, safe='')}")
        if status["state"] == "succeeded":
            return dict(status["browser"] or {})
        if status["state"] == "failed":
            raise ToolFailure("command_failed", f"SoundCloud window: {status['error']}")
        if time.monotonic() > deadline:
            raise ToolFailure("command_failed", f"SoundCloud window gave no answer within {STEP_TIMEOUT_S:g} s")
        await asyncio.sleep(POLL_S)


async def _step(ctx: ToolContext, body: dict[str, Any]) -> dict[str, Any]:
    return await _await_step(ctx, await engine_json(ctx, "POST", STEP_PATH, body))


def _selector(args: dict[str, Any]) -> str:
    return str(text_arg(args, "selector", required=True))


# ----- tools --------------------------------------------------------------
async def _open(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _step(ctx, {"op": "open", "url": text_arg(args, "url")})


async def _snapshot(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await _step(ctx, {"op": "snapshot"})


async def _click(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _step(ctx, {"op": "click", "selector": _selector(args)})


async def _type(ctx: ToolContext, args: dict[str, Any]) -> Any:
    value = args.get("text")
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise ToolFailure("invalid_arguments", f"text must be a string of at most {MAX_TEXT} characters")
    return await _step(ctx, {"op": "type", "selector": _selector(args), "text": value})


async def _read_tracks(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await _step(ctx, {"op": "read_tracks"})


async def _close(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await _step(ctx, {"op": "close"})


async def _stage_upload(ctx: ToolContext, args: dict[str, Any]) -> Any:
    sharing = args.get("sharing", "private")
    if sharing not in SHARING:
        raise ToolFailure("invalid_arguments", f"sharing must be one of {', '.join(SHARING)}, got {sharing!r}")
    tags = args.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS or not all(isinstance(t, str) and t.strip() for t in tags):
        raise ToolFailure("invalid_arguments", f"tags must be a list of up to {MAX_TAGS} non-empty strings")
    body: dict[str, Any] = {
        "session_id": text_arg(args, "session_id", required=True),
        "acknowledge_rights": True,
        "sharing": sharing,
        "tags": tags,
    }
    for name in ("title", "description_intro", "genre"):
        value = text_arg(args, name)
        if value is not None:
            body[name] = value
    accepted = await engine_json(ctx, "POST", STAGE_PATH, body)
    window = await _await_step(ctx, accepted)
    return {
        "staged_file": window.get("path"),
        "page": window.get("url"),
        "title": accepted["title"],
        "description": accepted["description"],
        "tags": accepted["tags"],
        "sharing": accepted["sharing"],
        "next": (
            "snapshot the page, type title and description into the upload form, set privacy to "
            "sharing, then ask the user to check it and press Save; never press Save yourself"
        ),
    }


_SELECTOR = {"type": "string", "description": "A selector from soundcloud_browser_snapshot's controls."}
_TWINS = "CLI: opendj api POST /api/v1/shell/soundcloud-browser then GET /api/v1/shell/soundcloud-browser/ID."

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="soundcloud_browser_open",
        description=(
            "Open (or bring up) the app's own SoundCloud window, optionally at a soundcloud.com url. The user "
            "signs in there himself; you never handle a password. Use when soundcloud_status says the API app "
            "is not set up. Only SoundCloud pages load. " + _TWINS
        ),
        parameters={"type": "object", "properties": {"url": {"type": "string"}}},
        gate="read",
        run=_open,
    ),
    ToolSpec(
        name="soundcloud_browser_snapshot",
        description=(
            "What the SoundCloud window shows: url, title, signed_in, and up to 150 visible controls, each with "
            "a selector, tag, input type and label (never a field's value). Use it before clicking or typing. " + _TWINS
        ),
        parameters={"type": "object", "properties": {}},
        gate="read",
        run=_snapshot,
    ),
    ToolSpec(
        name="soundcloud_browser_click",
        description="Click one control in the SoundCloud window by selector (waits up to 15 s for it). " + _TWINS,
        parameters={"type": "object", "properties": {"selector": _SELECTOR}, "required": ["selector"]},
        gate="confirm",
        run=_click,
    ),
    ToolSpec(
        name="soundcloud_browser_type",
        description=(
            "Type text into one field in the SoundCloud window (replaces its content). Refused for password "
            "fields: the user signs in himself. " + _TWINS
        ),
        parameters={
            "type": "object",
            "properties": {"selector": _SELECTOR, "text": {"type": "string", "maxLength": MAX_TEXT}},
            "required": ["selector", "text"],
        },
        gate="confirm",
        run=_type,
    ),
    ToolSpec(
        name="soundcloud_browser_read_tracks",
        description=(
            "Read the user's own tracks from soundcloud.com/you/tracks in the SoundCloud window: title, link, "
            "plays, private. For when the API is not set up; needs the user signed in there. " + _TWINS
        ),
        parameters={"type": "object", "properties": {}},
        gate="read",
        run=_read_tracks,
    ),
    ToolSpec(
        name="soundcloud_browser_stage_upload",
        description=(
            "Stage one recorded set on SoundCloud's web upload page: joins the recording, puts it in the page's "
            "file input, and answers the title, the tracklist description, tags and sharing to type next. "
            "Approving this card is the user confirming they hold the rights to publish the recording. The user "
            "presses Save; never press it yourself. CLI: opendj api POST /api/v1/shell/soundcloud-browser/stage-upload."
        ),
        parameters={
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "title": {"type": "string", "maxLength": 200},
                "description_intro": {"type": "string", "maxLength": 2000},
                "tags": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_TAGS},
                "genre": {"type": "string"},
                "sharing": {"type": "string", "enum": list(SHARING)},
            },
            "required": ["session_id"],
        },
        gate="confirm",
        run=_stage_upload,
    ),
    ToolSpec(
        name="soundcloud_browser_close",
        description="Close the SoundCloud window (the sign-in is kept for next time). " + _TWINS,
        parameters={"type": "object", "properties": {}},
        gate="read",
        run=_close,
    ),
)
