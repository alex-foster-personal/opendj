"""MCP audio-output tools (AUDIO-DEVICE-03..05).

Agent parity for the I/O panel's speaker-link surface: read the main-output
health (shell link check plus the acoustic proof), list the inputs the
acoustic proof may use, and run the Reconnect speaker shell step. Split out of
:mod:`apps.opendj_cli.mcp_server`, which sits at the repo's 600-line ceiling.

``audio_headset_mode`` (issue #15287) reads the headset-mode banner's verdict
from ``GET /api/v1/audio-headset-mode``; ``supported: false`` is passed through
as is, never as a ``clear`` verdict.

``system_volume_get`` and ``system_volume_set`` (issue #15571) read and set the
computer's output volume through ``/api/v1/system/audio/volume``; the set is
gated like the other host-mutating calls.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_safety import ENABLE_DESTRUCTIVE_ENV, destructive_enabled, engine_error_code
from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

_READ_ONLY = ToolAnnotations(read_only_hint=True)
_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
AUDIO_PATH = "/api/v1/audio"
# Not under AUDIO_PATH (apps/engine_core/bluetooth_headset_mode_api.py).
AUDIO_HEADSET_MODE_PATH = "/api/v1/audio-headset-mode"
# apps/webui/server/routes/system_audio.py
SYSTEM_VOLUME_PATH = "/api/v1/system/audio/volume"
READ_TIMEOUT_S = 5.0
# The engine waits up to 50 s on the shell's blueutil reconnect.
RECONNECT_TIMEOUT_S = 60.0


def register_audio_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register the audio-output, headset-mode and system-volume tools."""

    def call(method: str, path: str, timeout: float, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.request(method, f"{origin.base_url}{path}", json=json_body)
        except httpx.TransportError as error:
            raise tool_error(
                {"error": "engine_unreachable", "message": str(error), "origin": origin.base_url}
            ) from error
        try:
            body: Any = response.json()
        except ValueError:
            raise tool_error(
                {"error": "engine_bad_response", "status_code": response.status_code, "text": response.text[:500]}
            ) from None
        if not response.is_success:
            detail = body.get("detail") if isinstance(body, dict) else None
            raise tool_error(
                {
                    "error": engine_error_code(detail, response.status_code),
                    "status_code": response.status_code,
                    "detail": detail or body,
                }
            )
        if not isinstance(body, dict):
            raise tool_error({"error": "engine_bad_response", "status_code": response.status_code, "body": body})
        return body

    @server.tool(annotations=_READ_ONLY)
    def audio_output_health() -> dict[str, Any]:
        """The main output's delivery verdict (AUDIO-DEVICE-01..04).

        Carries the shell link check (DeviceIsAlive, IsRunningSomewhere, the
        IO-proc sample clock against host time) and the latest acoustic proof,
        which turns an ``ok`` into ``not_delivering`` when a wired or USB mic
        did not hear the master bus.
        """
        return call("GET", f"{AUDIO_PATH}/output-health", READ_TIMEOUT_S)

    @server.tool(annotations=_READ_ONLY)
    def audio_input_devices() -> dict[str, Any]:
        """CoreAudio inputs with transport; only ``acoustic_proof_allowed`` ones may be the proof mic."""
        return call("GET", f"{AUDIO_PATH}/input-devices", READ_TIMEOUT_S)

    @server.tool(annotations=_DESTRUCTIVE)
    def audio_reconnect_speaker() -> dict[str, Any]:
        """Disconnect and reconnect the main Bluetooth output, then make it default (AUDIO-DEVICE-05).

        The I/O panel's Reconnect speaker button runs this same shell step and
        then recreates the room AudioContext; from here the page re-opens its
        output on the resulting device change. Interrupts the room audio for
        about 5 s, so it is gated like the other destructive tools.
        """
        if not destructive_enabled():
            raise tool_error(
                {"error": "destructive_blocked", "message": f"set {ENABLE_DESTRUCTIVE_ENV}=1 to reconnect the speaker"}
            )
        return call("POST", f"{AUDIO_PATH}/reconnect-speaker", RECONNECT_TIMEOUT_S)

    @server.tool(annotations=_READ_ONLY)
    def audio_headset_mode() -> dict[str, Any]:
        """The Bluetooth headset-mode banner's verdict: are the headphones in call mode.

        Read from CoreAudio properties, opening no microphone. ``supported:
        false`` means the engine could not look; it is not "headphones fine".
        """
        return call("GET", AUDIO_HEADSET_MODE_PATH, READ_TIMEOUT_S)

    @server.tool(annotations=_READ_ONLY)
    def system_volume_get() -> dict[str, Any]:
        """The computer's output volume: ``{volume, muted, backend}``.

        A host that cannot read it answers 503 with a ``code``; that code is
        the tool error, never an empty success.
        """
        return call("GET", SYSTEM_VOLUME_PATH, READ_TIMEOUT_S)

    @server.tool(annotations=_DESTRUCTIVE)
    def system_volume_set(volume: int) -> dict[str, Any]:
        """Set the computer's output volume to ``volume`` (0..100); returns the volume read back.

        Changes how loud the room is, so it is gated like the other
        destructive tools.
        """
        if not destructive_enabled():
            raise tool_error(
                {"error": "destructive_blocked", "message": f"set {ENABLE_DESTRUCTIVE_ENV}=1 to set the system volume"}
            )
        return call("PUT", SYSTEM_VOLUME_PATH, READ_TIMEOUT_S, json_body={"volume": volume})
