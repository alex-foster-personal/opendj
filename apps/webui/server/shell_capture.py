"""Window capture routes: ``opendj capture still|frames`` (AGENT capture).

An agent asks for a picture of what the app window shows; the engine cannot
take one, so it orders the desktop shell over the shell command bus
(ADR-0064), exactly as update apply does. The installed page claims the order
and hands it to the Electron main process, which calls
``webContents.capturePage()`` and writes the PNG itself. No remote debugging
port and no macOS screen capture are involved, so it works on a packaged,
signed build.

Requirements (mini-PRD):

- ✔︎ ``POST /api/v1/shell/capture`` checks the request shape (mode, an
  absolute ``.png`` path or an absolute directory, scale, seconds, fps) and
  enqueues one shell command; it answers 202 with the command id.
- ✔︎ ``GET /api/v1/shell/capture/{command_id}`` reports pending, claimed,
  succeeded or failed, and on success the shell's capture record (paths,
  size, scale, frames, achieved fps).
- ✔︎ A capture nobody claims within ``CAPTURE_CLAIM_TTL_S`` fails with a
  reason naming the missing app window; it never fires later.
- The home-folder path guard lives in the shell's main process, the process
  that writes (apps/desktop/electron/src/capture.ts).

Acceptance tests (tests/webui/test_shell_capture.py):

- [if] a still is requested with an absolute .png path [then] one
  ``capture-still`` shell command is enqueued with that path, else ⛔️
- [if] the path is relative or not .png, or frames lack seconds [then] 422
  and nothing is enqueued, else ⛔️
- [if] the shell posts a captured result [then] the status route returns it,
  else ⛔️
"""

from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator

from .shell_commands import (
    CAPTURE_FRAMES_TYPE,
    CAPTURE_STILL_TYPE,
    shell_broker,
)

SHELL_CAPTURE_PATH: str = "/api/v1/shell/capture"
SHELL_CAPTURE_STATUS_PATH: str = f"{SHELL_CAPTURE_PATH}/{{command_id}}"
CAPTURE_SCALE_MIN: float = 0.25
CAPTURE_SCALE_MAX: float = 4.0
CAPTURE_SECONDS_MAX: float = 120.0
CAPTURE_FPS_MAX: int = 30


def _absolute(raw: str) -> bool:
    return PurePosixPath(raw).is_absolute() or PureWindowsPath(raw).is_absolute()


class ShellCaptureIn(BaseModel):
    """One window capture: a still PNG, or a PNG frame sequence for a clip."""

    mode: Literal["still", "frames"]
    out_path: str | None = Field(
        default=None, description="still: absolute path ending in .png, inside the user's home"
    )
    out_dir: str | None = Field(
        default=None, description="frames: absolute, missing or empty directory inside the user's home"
    )
    scale: float | None = Field(
        default=None,
        ge=CAPTURE_SCALE_MIN,
        le=CAPTURE_SCALE_MAX,
        description="pixels per window point; omitted keeps the display's own scale",
    )
    seconds: float | None = Field(default=None, gt=0, le=CAPTURE_SECONDS_MAX, description="frames: clip length")
    fps: int | None = Field(default=None, ge=1, le=CAPTURE_FPS_MAX, description="frames: frames per second")

    @model_validator(mode="after")
    def _mode_fields(self) -> ShellCaptureIn:
        if self.mode == "still":
            if self.out_path is None or not _absolute(self.out_path):
                raise ValueError("still needs out_path, an absolute path")
            if not self.out_path.lower().endswith(".png"):
                raise ValueError(f"out_path must end in .png, got {self.out_path}")
            if self.out_dir is not None or self.seconds is not None or self.fps is not None:
                raise ValueError("still takes out_path and scale only")
        elif self.mode == "frames":
            if self.out_dir is None or not _absolute(self.out_dir):
                raise ValueError("frames needs out_dir, an absolute path")
            if self.seconds is None or self.fps is None:
                raise ValueError("frames needs seconds and fps")
            if self.out_path is not None:
                raise ValueError("frames takes out_dir, not out_path")
        return self

    def shell_command(self) -> dict[str, Any]:
        """The command the shell receives: the request in its wire names."""
        if self.mode == "still":
            return {"type": CAPTURE_STILL_TYPE, "mode": "still", "out_path": self.out_path, "scale": self.scale}
        return {
            "type": CAPTURE_FRAMES_TYPE,
            "mode": "frames",
            "out_dir": self.out_dir,
            "scale": self.scale,
            "seconds": self.seconds,
            "fps": self.fps,
        }


class ShellCaptureAccepted(BaseModel):
    command_id: str
    mode: Literal["still", "frames"]


class ShellCaptureStatusOut(BaseModel):
    command_id: str
    state: Literal["pending", "claimed", "succeeded", "failed"]
    outcome: Literal["captured", "refused"] | None = None
    error: str | None = None
    enqueued_at_utc: str
    claimed_at_utc: str | None = None
    completed_at_utc: str | None = None
    #: The shell's record on success: path or dir, width, height, scale, and
    #: for frames the count, manifest and achieved fps.
    capture: dict[str, Any] | None = None


def add_shell_capture_routes(app: FastAPI) -> None:
    """Mount capture and capture status on the shell command bus."""

    @app.post(
        SHELL_CAPTURE_PATH,
        response_model=ShellCaptureAccepted,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["health"],
        name="shell_capture",
    )
    def shell_capture(request: Request, body: ShellCaptureIn) -> ShellCaptureAccepted:
        """Order the desktop shell to save what the app window shows."""
        command_id = shell_broker(request).enqueue_capture(body.shell_command())
        return ShellCaptureAccepted(command_id=command_id, mode=body.mode)

    @app.get(
        SHELL_CAPTURE_STATUS_PATH,
        response_model=ShellCaptureStatusOut,
        tags=["health"],
        name="shell_capture_status",
    )
    def shell_capture_status(request: Request, command_id: str) -> ShellCaptureStatusOut:
        broker = shell_broker(request)
        current = broker.get_status(command_id)
        if current is None:
            raise HTTPException(status_code=404, detail="unknown capture command")
        result = broker.result_of(command_id) or {}
        capture = result.get("capture")
        return ShellCaptureStatusOut(
            command_id=current["command_id"],
            state=current["state"],
            outcome=current["outcome"],
            error=current["error"],
            enqueued_at_utc=current["enqueued_at_utc"],
            claimed_at_utc=current["claimed_at_utc"],
            completed_at_utc=current["completed_at_utc"],
            capture=capture if isinstance(capture, dict) else None,
        )
