"""OJ's built-in SoundCloud browser on the shell command bus (SC-16798, spec private-path-redacted).

The engine cannot drive a browser, so each step is a shell command (ADR-0064), exactly
as window capture is: the installed page claims it and hands it to the Electron main
process, which owns one SoundCloud window (its own ``persist:soundcloud`` partition,
no preload, navigation pinned to SoundCloud hosts) and answers what it did.

    POST /api/v1/shell/soundcloud-browser               {op, url?, selector?, text?} -> 202 command_id
    POST /api/v1/shell/soundcloud-browser/stage-upload  SoundcloudUploadIn          -> 202 command_id + title/description
    GET  /api/v1/shell/soundcloud-browser/{command_id}                              -> state + the window's answer

Requirements (mini-PRD):

- ✔︎ ``op`` is one of :data:`OPS`; ``set_file`` is never accepted from a caller: only
  stage-upload sends it, with the joined recording the engine resolved, so no tool
  can hand an arbitrary file on disk to a web page.
- ✔︎ stage-upload needs ``acknowledge_rights`` like the API upload, and answers the same
  title and tracklist description the API path would send.
- ✔︎ a step nobody claims within the capture TTL fails naming the missing app window.
- The SoundCloud host pin, the password-field refusal and the file path guard live in
  the shell's main process (apps/desktop/electron/src/soundcloud-browser.ts).

Acceptance tests (tests/webui/test_shell_soundcloud_browser.py):

- [if] a snapshot is requested [then] one ``sc-browser`` command with op snapshot is enqueued, else ⛔️
- [if] a caller posts op set_file or an unknown op [then] 422 and nothing is enqueued, else ⛔️
- [if] stage-upload names a set with a recording [then] a set_file step carries its joined WAV path, else ⛔️
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, model_validator

from apps.sets.join_recording import SplitRefused
from apps.soundcloud.contract import SoundcloudUploadIn

from .routes.soundcloud import prepare_set_upload
from .shell_commands import SC_BROWSER_TYPE, shell_broker

BROWSER_PATH: str = "/api/v1/shell/soundcloud-browser"
STAGE_PATH: str = f"{BROWSER_PATH}/stage-upload"
STATUS_PATH: str = f"{BROWSER_PATH}/{{command_id}}"
#: SoundCloud's web upload page; the shell checks every URL against its host pin too.
UPLOAD_PAGE_URL: str = "https://soundcloud.com/upload"
#: The file input on the upload page. One selector, here, so a markup change is one edit.
UPLOAD_FILE_SELECTOR: str = 'input[type="file"]'
MAX_TEXT: int = 5000

CallerOp = Literal["open", "navigate", "snapshot", "click", "type", "read_tracks", "close"]
OPS: tuple[str, ...] = ("open", "navigate", "snapshot", "click", "type", "read_tracks", "close")


class BrowserStepIn(BaseModel):
    """One step OJ asks the SoundCloud window to take."""

    model_config = ConfigDict(extra="forbid")
    op: CallerOp
    url: str | None = Field(default=None, max_length=2000)
    selector: str | None = Field(default=None, min_length=1, max_length=500)
    text: str | None = Field(default=None, max_length=MAX_TEXT)

    @model_validator(mode="after")
    def _op_fields(self) -> BrowserStepIn:
        needs = {"navigate": ("url",), "click": ("selector",), "type": ("selector", "text")}.get(self.op, ())
        for name in needs:
            if getattr(self, name) is None:
                raise ValueError(f"{self.op} needs {name}")
        if self.url is not None and not self.url.startswith("https://"):
            raise ValueError(f"url must be https, got {self.url}")
        return self

    def shell_command(self) -> dict[str, Any]:
        return {"type": SC_BROWSER_TYPE, "op": self.op, "url": self.url, "selector": self.selector, "text": self.text}


class BrowserStepAccepted(BaseModel):
    command_id: str
    op: str


class StageAccepted(BrowserStepAccepted):
    title: str
    description: str
    tags: list[str]
    sharing: str
    audio_path: str
    upload_page_url: str = UPLOAD_PAGE_URL


class BrowserStepStatusOut(BaseModel):
    command_id: str
    state: Literal["pending", "claimed", "succeeded", "failed"]
    outcome: Literal["browsed", "refused"] | None = None
    error: str | None = None
    #: The window's answer on success: url, title, and for a snapshot the visible
    #: controls; for read_tracks the rows.
    browser: dict[str, Any] | None = None


def add_shell_soundcloud_browser_routes(app: FastAPI) -> None:
    """Mount OJ's SoundCloud browser steps on the shell command bus."""

    @app.post(
        BROWSER_PATH, response_model=BrowserStepAccepted, status_code=status.HTTP_202_ACCEPTED, tags=["soundcloud"]
    )
    def soundcloud_browser_step(request: Request, body: BrowserStepIn) -> BrowserStepAccepted:
        """Order one step in the shell's SoundCloud window."""
        command_id = shell_broker(request).enqueue_sc_browser(body.shell_command())
        return BrowserStepAccepted(command_id=command_id, op=body.op)

    @app.post(STAGE_PATH, response_model=StageAccepted, status_code=status.HTTP_202_ACCEPTED, tags=["soundcloud"])
    async def soundcloud_browser_stage_upload(request: Request, body: SoundcloudUploadIn) -> StageAccepted:
        """Put a recorded set's joined recording into SoundCloud's upload page file input."""
        prepared = prepare_set_upload(request, body)
        try:
            audio = await run_in_threadpool(prepared.join_audio, body.session_id)
        except SplitRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        command_id = shell_broker(request).enqueue_sc_browser(
            {
                "type": SC_BROWSER_TYPE,
                "op": "set_file",
                "url": UPLOAD_PAGE_URL,
                "selector": UPLOAD_FILE_SELECTOR,
                "path": str(audio),
            }
        )
        return StageAccepted(
            command_id=command_id,
            op="set_file",
            title=prepared.fields.title,
            description=prepared.fields.description,
            tags=list(prepared.fields.tags),
            sharing=prepared.fields.sharing,
            audio_path=str(audio),
        )

    @app.get(STATUS_PATH, response_model=BrowserStepStatusOut, tags=["soundcloud"])
    def soundcloud_browser_status(request: Request, command_id: str) -> BrowserStepStatusOut:
        broker = shell_broker(request)
        current = broker.get_status(command_id)
        if current is None or current["command_type"] != SC_BROWSER_TYPE:
            raise HTTPException(status_code=404, detail="unknown SoundCloud browser command")
        result = broker.result_of(command_id) or {}
        answer = result.get("browser")
        return BrowserStepStatusOut(
            command_id=command_id,
            state=current["state"],
            outcome=current["outcome"],
            error=current["error"],
            browser=answer if isinstance(answer, dict) else None,
        )
