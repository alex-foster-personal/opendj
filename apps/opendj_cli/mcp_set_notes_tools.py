"""MCP Set notes tools (SETNOTE-16252): read and write a note, make a track link, and drive the pad on screen.

Each tool is the same engine call as ``opendj notes``: ``/api/v1/set-notes/{scope}``
for the markdown and ``/api/v1/set-notes-pad`` for what the pad shows. A
refusal is a tool error carrying the engine's code, never an empty result.

-Claude
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli import notes_cli
from apps.opendj_cli.api_cli import UsageError
from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning

_READ_ONLY = ToolAnnotations(read_only_hint=True)
_MUTATING = ToolAnnotations(read_only_hint=False, destructive_hint=False)


def _guard(
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> Callable[[Callable[[Path | None], Any]], Any]:
    """Run one engine call with the lock path; every failure becomes the matching tool error."""

    def guarded(work: Callable[[Path | None], Any]) -> Any:
        try:
            return work(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        except UsageError as error:
            raise tool_error({"error": "engine_not_running", "message": str(error)}) from error
        except httpx.HTTPError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        except notes_cli.EngineRefused as error:
            raise tool_error({"error": error.code, "message": str(error)}) from error
        except ValueError as error:
            raise tool_error({"error": "invalid_arguments", "message": str(error)}) from error

    return guarded


def register_set_notes_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register ``set_notes_get``, ``set_notes_put``, ``set_notes_link``, ``set_notes_pad`` and ``set_notes_pad_toggle`` on ``server``."""

    guarded = _guard(lock_path, tool_error, engine_not_running)

    @server.tool(annotations=_READ_ONLY)
    def set_notes_get(scope: str) -> dict[str, Any]:
        """One Set note: ``body_md``, pad geometry and ``rev``. Scope: scratch, playlist:<id> or playlist_set:<int>."""

        def work(lock: Path | None) -> Any:
            note = notes_cli.read_note(scope, lock=lock)
            if note is None:
                raise notes_cli.EngineRefused("not_found", f"no note saved for {scope}")
            return note

        return guarded(work)

    @server.tool(annotations=_MUTATING)
    def set_notes_put(scope: str, body_md: str) -> dict[str, Any]:
        """Replace a Set note's markdown at its current rev, keeping its pad size and place. Returns the saved note."""
        return guarded(lambda lock: notes_cli.write_note(scope, body_md, lock=lock))

    @server.tool(annotations=_READ_ONLY)
    def set_notes_link(stable_id: str, stem: str | None = None) -> dict[str, str]:
        """The track link to write into a note: ``[[track:ID|Artist - Title]]`` (or ``[[stem:ID:STEM|..]]``).

        Keyed by the stable id, so it survives a rename. In the pad, hover + 1-4
        loads it onto that deck and Cmd/Ctrl-click onto deck 1. An id the library
        does not have is a tool error (``unknown_track``). Returns ``link``,
        ``stable_id`` and ``label``.
        """
        return guarded(lambda lock: notes_cli.track_link(stable_id, stem=stem, lock=lock))

    @server.tool(annotations=_MUTATING)
    def set_notes_pad(
        open: bool | None = None,
        scope: str | None = None,
        x: int | None = None,
        y: int | None = None,
        w: int | None = None,
        h: int | None = None,
        dark: bool | None = None,
    ) -> dict[str, Any]:
        """Show, hide, switch, move or resize the Set notes pad on screen; no argument just reads it.

        ``w`` is at least 220 and ``h`` at least 160. Returns what the pad now
        shows; ``reported_by_ui`` is false until the window has reported.
        """
        fields = {"open": open, "scope": scope, "x": x, "y": y, "w": w, "h": h, "dark": dark}
        changes = {k: v for k, v in fields.items() if v is not None}

        body = {**changes, "source": "agent"} if changes else None
        return guarded(lambda lock: notes_cli.pad_call(body, lock=lock))

    @server.tool(annotations=_MUTATING)
    def set_notes_pad_toggle() -> dict[str, Any]:
        """Open the Set notes pad when closed, close it when open: the twin of a right Option tap (SETNOTE-17115).

        Refuses with ``pad_not_reported`` while the window has not reported the
        pad, since open or closed is then unknown; use ``set_notes_pad(open=...)``.
        """
        return guarded(lambda lock: notes_cli.toggle_pad(lock=lock))
