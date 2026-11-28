"""Typed Set notes pad controls over the existing desktop shell command bus.

The engine enqueues the request and the installed shell applies it through the
same typed dispatcher as update and capture commands.  No native IPC or second
poller is introduced (ADR-0064).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .shell_commands import (
    SET_NOTES_PAD_TYPES,
    shell_broker,
)

SHELL_SET_NOTES_PATH = "/api/v1/shell/set-notes"
SHELL_SET_NOTES_STATUS_PATH = f"{SHELL_SET_NOTES_PATH}/{{command_id}}"


class ShellSetNotesOpenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["set-notes-pad-open"]
    open: StrictBool


class ShellSetNotesDarkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["set-notes-dark-paper"]
    dark: StrictBool


ShellSetNotesIn = Annotated[ShellSetNotesOpenIn | ShellSetNotesDarkIn, Field(discriminator="type")]


class ShellSetNotesAccepted(BaseModel):
    command_id: str


class ShellSetNotesStatusOut(BaseModel):
    command_id: str
    state: Literal["pending", "claimed", "succeeded", "failed"]
    outcome: Literal["applied", "refused"] | None = None
    error: str | None = None
    enqueued_at_utc: str
    claimed_at_utc: str | None = None
    completed_at_utc: str | None = None
    applied: dict[str, bool] | None = None


def add_shell_set_notes_routes(app: FastAPI) -> None:
    """Mount typed pad commands before the SPA fallback."""

    @app.post(
        SHELL_SET_NOTES_PATH,
        response_model=ShellSetNotesAccepted,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["health"],
        name="shell_set_notes",
    )
    def shell_set_notes(request: Request, body: ShellSetNotesIn) -> ShellSetNotesAccepted:
        command = body.model_dump()
        command_id = shell_broker(request).enqueue_set_notes_pad(command)
        return ShellSetNotesAccepted(command_id=command_id)

    @app.get(
        SHELL_SET_NOTES_STATUS_PATH,
        response_model=ShellSetNotesStatusOut,
        tags=["health"],
        name="shell_set_notes_status",
    )
    def shell_set_notes_status(request: Request, command_id: str) -> ShellSetNotesStatusOut:
        broker = shell_broker(request)
        current = broker.get_status(command_id)
        if current is None or current.get("command_type") not in SET_NOTES_PAD_TYPES:
            raise HTTPException(status_code=404, detail="unknown set-notes shell command")
        result = broker.result_of(command_id) or {}
        applied = result.get("applied")
        return ShellSetNotesStatusOut(
            command_id=current["command_id"],
            state=current["state"],
            outcome=current["outcome"],
            error=current["error"],
            enqueued_at_utc=current["enqueued_at_utc"],
            claimed_at_utc=current["claimed_at_utc"],
            completed_at_utc=current["completed_at_utc"],
            applied=applied if isinstance(applied, dict) else None,
        )
