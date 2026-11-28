"""MCP phone-remote tools (REMOTE-CTL, issue #10434).

Same documents as ``opendj remote``; tools are built from ``REMOTE_VERBS``.
The ``remote_speaker_*`` tools (issue #15271) are typed twins of the remote
speaker routes under ``SPEAKER_BASE``; they sit outside the ``REMOTE_VERBS``
drift check, and a route refusal is a tool error with its status and detail.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin
from apps.opendj_cli.remote_cli import (
    REMOTE_VERB_NAMES,
    REMOTE_VERBS,
    RemoteRequestFailed,
    _request,
    call_verb,
)

LockPath = Callable[[], Path | None]
ToolErrorFn = Callable[[dict[str, Any]], ToolError]
EngineDownFn = Callable[[EngineNotRunning], ToolError]
Action = Callable[[], dict[str, Any]]

SPEAKER_BASE = "/api/v1/performance/remote-speaker"
_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False)
_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)


def _base_url(lock_path: LockPath, engine_not_running: EngineDownFn) -> str:
    try:
        return resolve_origin(lock_path()).base_url
    except EngineNotRunning as error:
        raise engine_not_running(error) from error


def _invoke(action: Action, tool_error: ToolErrorFn) -> dict[str, Any]:
    try:
        return action()
    except RemoteRequestFailed as error:
        raise tool_error(
            {"error": "request_failed", "status_code": error.status_code, "detail": error.detail}
        ) from error
    except httpx.TransportError as error:
        raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
    except ValueError as error:
        raise tool_error({"error": "usage", "message": str(error)}) from error


def _annotations(verb: object) -> ToolAnnotations:
    from apps.opendj_cli.remote_cli import RemoteVerb

    assert isinstance(verb, RemoteVerb)
    return ToolAnnotations(
        read_only_hint=verb.read_only,
        destructive_hint=verb.destructive,
    )


def register_remote_tools(
    server: MCPServer,
    *,
    lock_path: LockPath,
    tool_error: ToolErrorFn,
    engine_not_running: EngineDownFn,
) -> None:
    def remote_start(port: int | None = None) -> dict[str, Any]:
        base_url = _base_url(lock_path, engine_not_running)
        return _invoke(lambda: call_verb(base_url, "start", port=port), tool_error)

    def remote_stop() -> dict[str, Any]:
        base_url = _base_url(lock_path, engine_not_running)
        return _invoke(lambda: call_verb(base_url, "stop"), tool_error)

    def remote_status() -> dict[str, Any]:
        base_url = _base_url(lock_path, engine_not_running)
        return _invoke(lambda: call_verb(base_url, "status"), tool_error)

    def remote_rotate() -> dict[str, Any]:
        base_url = _base_url(lock_path, engine_not_running)
        return _invoke(lambda: call_verb(base_url, "rotate"), tool_error)

    def remote_forget(device_id: str) -> dict[str, Any]:
        base_url = _base_url(lock_path, engine_not_running)
        return _invoke(lambda: call_verb(base_url, "forget", device_id=device_id), tool_error)

    _tools: dict[str, Callable[..., dict[str, Any]]] = {
        "start": remote_start,
        "stop": remote_stop,
        "status": remote_status,
        "rotate": remote_rotate,
        "forget": remote_forget,
    }
    if set(_tools) != set(REMOTE_VERB_NAMES):
        raise RuntimeError("remote MCP tools drifted from REMOTE_VERBS")
    for verb in REMOTE_VERBS:
        server.tool(
            name=f"remote_{verb.name}",
            description=verb.summary,
            annotations=_annotations(verb),
        )(_tools[verb.name])
    _register_speaker_tools(server, lock_path=lock_path, tool_error=tool_error, engine_not_running=engine_not_running)


def _register_speaker_tools(
    server: MCPServer,
    *,
    lock_path: LockPath,
    tool_error: ToolErrorFn,
    engine_not_running: EngineDownFn,
) -> None:
    def call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        base_url = _base_url(lock_path, engine_not_running)
        return _invoke(lambda: _request(base_url, method, f"{SPEAKER_BASE}{path}", body), tool_error)

    @server.tool(annotations=_WRITE)
    def remote_speaker_start(port: int | None = None) -> dict[str, Any]:
        """Be a speaker: open the LAN listener (default port 47800; 0 picks a free one)."""
        return call("POST", "/speaker/start", {} if port is None else {"port": port})

    @server.tool(annotations=_WRITE)
    def remote_speaker_stop() -> dict[str, Any]:
        """Stop being a speaker: the listener closes. Idempotent."""
        return call("POST", "/speaker/stop", {})

    @server.tool(annotations=_READ_ONLY)
    def remote_speaker_status() -> dict[str, Any]:
        """This machine's speaker state: listening or not, address, port and code."""
        return call("GET", "/speaker")

    @server.tool(annotations=_WRITE)
    def remote_speaker_send(address: str, code: str) -> dict[str, Any]:
        """Send MAIN to the speaker at ``address`` (host:port) with its 6-digit ``code``."""
        return call("POST", "/link", {"address": address, "code": code})

    @server.tool(annotations=_WRITE)
    def remote_speaker_unlink() -> dict[str, Any]:
        """Stop sending MAIN to the speaker. Idempotent."""
        return call("POST", "/unlink", {})

    @server.tool(annotations=_READ_ONLY)
    def remote_speaker_link_status() -> dict[str, Any]:
        """The send side's link state: idle, linking, linked or failed, and to which address."""
        return call("GET", "/link")
