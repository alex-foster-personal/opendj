"""Machine tools for the assistant: output volume, USB volumes and the agentic stick check.

Each tool calls the engine's public ``/api/v1`` route at ``ctx.base_url``
over HTTP, so the assistant can do nothing an HTTP client could not. Reads
are ``read``-gated; anything that changes the machine is ``confirm``-gated.
A non-2xx answer becomes :class:`ToolFailure` carrying the route's own
``detail.code``.
"""

from __future__ import annotations

from typing import Any

import httpx

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec

TOOL_HTTP_TIMEOUT_S: float = 45.0
_VOLUME_PATH = "/api/v1/system/audio/volume"
_USB_VOLUMES_PATH = "/api/v1/usb/volumes"
_USB_EJECT_PATH = "/api/v1/usb/eject"
_USB_AGENT_CHECK_PATH = "/api/v1/usb-export/agent-check"
_USB_AGENT_FIX_PATH = "/api/v1/usb-export/agent-fix"


# ----- HTTP -----------------------------------------------------------------


def _failure(response: httpx.Response) -> ToolFailure:
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, dict) and isinstance(detail.get("code"), str):
        message = detail.get("message") or detail.get("reason") or detail["code"]
        return ToolFailure(detail["code"], str(message))
    return ToolFailure(f"http_{response.status_code}", response.text[:500])


async def _call(ctx: ToolContext, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    try:
        async with httpx.AsyncClient(base_url=ctx.base_url, timeout=TOOL_HTTP_TIMEOUT_S) as client:
            response = await client.request(method, path, json=body)
    except httpx.HTTPError as exc:
        raise ToolFailure("engine_unreachable", f"{method} {path}: {exc!r}") from exc
    if not response.is_success:
        raise _failure(response)
    return response.json()


# ----- tools ----------------------------------------------------------------


async def _volume_get(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await _call(ctx, "GET", _VOLUME_PATH)


async def _volume_set(ctx: ToolContext, args: dict[str, Any]) -> Any:
    volume = args.get("volume")
    if isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 100:
        raise ToolFailure("invalid_arguments", f"volume must be an integer percent 0-100, got {volume!r}")
    return await _call(ctx, "PUT", _VOLUME_PATH, {"volume": volume})


def _volume_id_arg(args: dict[str, Any]) -> str:
    volume_id = args.get("volume_id")
    if not isinstance(volume_id, str) or not volume_id:
        raise ToolFailure("invalid_arguments", "volume_id must be a non-empty string from usb_list")
    return volume_id


async def _usb_list(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await _call(ctx, "GET", _USB_VOLUMES_PATH)


async def _usb_eject(ctx: ToolContext, args: dict[str, Any]) -> Any:
    volume_id = _volume_id_arg(args)
    listing = await _call(ctx, "GET", _USB_VOLUMES_PATH)
    volume = next((row for row in listing["volumes"] if row["id"] == volume_id), None)
    if volume is None:
        raise ToolFailure("unknown_volume", f"no present volume has id {volume_id!r}")
    if volume["mount_path"] is None:
        raise ToolFailure("volume_not_mounted", f"volume {volume_id!r} is not mounted")
    return await _call(ctx, "POST", _USB_EJECT_PATH, {"mount_path": volume["mount_path"], "volume_id": volume_id})


async def _usb_agent_check(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _call(ctx, "POST", _USB_AGENT_CHECK_PATH, {"volume_id": _volume_id_arg(args)})


async def _usb_agent_fix(ctx: ToolContext, args: dict[str, Any]) -> Any:
    volume_id = _volume_id_arg(args)
    check, confirmation = args.get("check"), args.get("confirmation")
    if not isinstance(check, dict):
        raise ToolFailure("invalid_arguments", "check must be the object usb_agent_check returned")
    if not isinstance(confirmation, str) or not confirmation.strip():
        raise ToolFailure("invalid_arguments", "confirmation must be the warning phrase the operator typed")
    return await _call(
        ctx, "POST", _USB_AGENT_FIX_PATH, {"volume_id": volume_id, "check": check, "confirmation": confirmation}
    )


_NO_ARGS: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}

MACHINE_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="system_volume_get",
        description="Read the computer's master output volume (integer percent 0-100) and mute state.",
        parameters=_NO_ARGS,
        gate="read",
        run=_volume_get,
    ),
    ToolSpec(
        name="system_volume_set",
        description="Set the computer's master output volume to an integer percent 0-100; returns the value read back.",
        parameters={
            "type": "object",
            "properties": {"volume": {"type": "integer", "minimum": 0, "maximum": 100}},
            "required": ["volume"],
            "additionalProperties": False,
        },
        gate="confirm",
        run=_volume_set,
    ),
    ToolSpec(
        name="usb_list",
        description="List mounted USB and external volumes with their id, name, role and whether they hold DJ music.",
        parameters=_NO_ARGS,
        gate="read",
        run=_usb_list,
    ),
    ToolSpec(
        name="usb_eject",
        description="Eject one removable USB volume by the id usb_list returned. Refuses unknown or non-removable volumes.",
        parameters={
            "type": "object",
            "properties": {"volume_id": {"type": "string", "minLength": 1}},
            "required": ["volume_id"],
            "additionalProperties": False,
        },
        gate="confirm",
        run=_usb_eject,
    ),
    ToolSpec(
        name="usb_agent_check",
        description=(
            "Read-only agentic check of one USB stick (Grok with web search, usb-import-export skill). "
            "Never writes; refused while export or eject holds the stick."
        ),
        parameters={
            "type": "object",
            "properties": {"volume_id": {"type": "string", "minLength": 1}},
            "required": ["volume_id"],
            "additionalProperties": False,
        },
        gate="read",
        run=_usb_agent_check,
    ),
    ToolSpec(
        name="usb_agent_fix",
        description=(
            "Have the agent fix a stick after usb_agent_check, only once the operator typed 'yes i understand'. "
            "Refused while export or eject holds the stick; today it returns proposed steps and applies nothing."
        ),
        parameters={
            "type": "object",
            "properties": {
                "volume_id": {"type": "string", "minLength": 1},
                "check": {"type": "object"},
                "confirmation": {"type": "string", "minLength": 1},
            },
            "required": ["volume_id", "check", "confirmation"],
            "additionalProperties": False,
        },
        gate="confirm",
        run=_usb_agent_fix,
    ),
)

__all__ = ["MACHINE_TOOLS"]
