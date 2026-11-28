"""MIXSCRIPT-16451: run a mix script live, and stop it (``/api/v1/mix-script``).

* ``POST /mix-script/run`` ``{"text": "<script>"}`` parses the script (422 with
  the failing line), replaces any run in progress and starts this one.
* ``POST /mix-script/stop`` stops it; stopping nothing is not an error.
* ``GET /mix-script`` is the run's status, for an agent or the CLI to poll.

The runner is one asyncio task. Every ``TICK_S`` it advances a beat clock at
the clock deck's live tempo (read off the UI mirror; the clock holds while that
deck is not playing), asks :class:`apps.autodj.mix_script.Performer` what is
due, and sends that to the performance page as ONE ``parallel`` order through
the same broker ``POST /commands`` uses, waiting for the page's result before
the next tick. A failed step stops the run and is kept as ``last_error``: a
script that cannot do what it says stops loudly rather than drifting on.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from apps.autodj.http import (
    BEATS_PER_BAR,
    MixScript,
    MixScriptError,
    Performer,
    parse_mix_script,
    start_values_from_mirror,
)
from apps.webui.server.routes.commands import page_is_open_on_app, submit_order_to_app

router = APIRouter(prefix="/mix-script", tags=["mix-script"])
MOUNT_UNDER_API_PREFIX = True

TICK_S = 0.03


class MixScriptRunIn(BaseModel):
    text: str


@dataclass
class _Run:
    script: MixScript
    performer: Performer
    started_at: str
    task: asyncio.Task[None] | None = None
    orders_sent: int = 0
    last_error: str | None = None
    stopped_reason: str | None = None
    clock_deck: int | None = None
    bpm: float | None = None

    def status(self) -> dict[str, Any]:
        performer = self.performer
        beat = max(0.0, performer.beat)
        return {
            "running": self.task is not None and not self.task.done(),
            "name": self.script.name,
            "clock_deck": self.clock_deck,
            "bpm": self.bpm,
            "beat": round(beat, 3),
            "bar": round(beat / BEATS_PER_BAR, 3),
            "pass": performer.pass_index(beat),
            "loop_bars": None if self.script.loop_beats is None else self.script.loop_beats / BEATS_PER_BAR,
            "commands_sent": performer.commands_sent,
            "orders_sent": self.orders_sent,
            "started_at": self.started_at,
            "last_error": self.last_error,
            "stopped_reason": self.stopped_reason,
        }


_IDLE: dict[str, Any] = {"running": False, "name": None, "pass": 0, "beat": 0.0, "commands_sent": 0, "last_error": None}


def _current(app: Any) -> _Run | None:
    return getattr(app.state, "mix_script_run", None)


def _clock(script: MixScript, mirror: dict[str, Any]) -> tuple[int | None, float | None, bool]:
    """(clock deck, its live tempo, whether it is playing) off the UI mirror."""
    deck = script.clock if script.clock is not None else mirror.get("master_deck")
    state = (mirror.get("decks") or {}).get(str(deck)) if deck is not None else None
    if not isinstance(state, dict):
        return deck, None, False
    bpm = state.get("effective_bpm")
    bpm = float(bpm) if isinstance(bpm, (int, float)) and not isinstance(bpm, bool) and bpm > 0 else None
    return deck, bpm, state.get("playing") is True


def _no_tempo_detail(deck: int | None, mirror: dict[str, Any]) -> str:
    """Why the clock has no tempo: an empty deck, or a loaded track with no BPM yet."""
    state = (mirror.get("decks") or {}).get(str(deck)) if deck is not None else None
    if isinstance(state, dict) and (state.get("stable_id") or state.get("title")):
        return f"the track on the clock deck ({deck}) has no BPM yet; analyse it or name another clock"
    return f"the clock deck ({deck}) has no track; load a track first"


def _require_tempo(run: _Run) -> None:
    if run.bpm is None:
        raise RuntimeError(f"the clock deck ({run.clock_deck}) has no tempo; load a track or name a clock")


async def _send(app: Any, run: _Run, commands: list[dict[str, Any]]) -> None:
    """One ``parallel`` order to the page; a failed step stops the run."""
    result = await submit_order_to_app(app, {"kind": "parallel", "payload": commands})
    run.orders_sent += 1
    failed = [step for step in result.get("steps", []) if step.get("status") == "failed"]
    if failed:
        raise RuntimeError(f"the page refused a step: {failed[0].get('error')}")


async def _perform(app: Any, run: _Run) -> None:
    beat = 0.0
    last = time.monotonic()
    first = True
    try:
        while True:
            mirror = getattr(app.state, "ui_mirror", None) or {}
            run.clock_deck, run.bpm, playing = _clock(run.script, mirror)
            now = time.monotonic()
            _require_tempo(run)
            if playing and not first:
                beat += (now - last) * run.bpm / 60.0
            last = now
            first = False
            commands = run.performer.tick(beat)
            if commands:
                await _send(app, run, commands)
            if run.performer.finished(beat):
                run.stopped_reason = "finished"
                return
            await asyncio.sleep(TICK_S)
    except asyncio.CancelledError:
        run.stopped_reason = run.stopped_reason or "stopped"
        raise
    except HTTPException as error:
        run.last_error = str(error.detail)
        run.stopped_reason = "failed"
    except RuntimeError as error:
        run.last_error = str(error)
        run.stopped_reason = "failed"


async def _stop(app: Any, reason: str) -> None:
    run = _current(app)
    if run is None or run.task is None or run.task.done():
        return
    run.stopped_reason = reason
    run.task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await run.task


@router.post("/run", response_model=None)
async def run_mix_script(request: Request, body: MixScriptRunIn) -> dict[str, Any] | JSONResponse:
    """Parse and start a mix script, replacing any run in progress."""
    app = request.app
    if not page_is_open_on_app(app):
        return JSONResponse(status_code=409, content={"client_open": False})
    try:
        script = parse_mix_script(body.text)
    except MixScriptError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    await _stop(app, "replaced")
    mirror = getattr(app.state, "ui_mirror", None) or {}
    run = _Run(
        script=script,
        performer=Performer(script, start_values_from_mirror(mirror)),
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    run.clock_deck, run.bpm, _ = _clock(script, mirror)
    if run.bpm is None:
        raise HTTPException(status_code=422, detail=_no_tempo_detail(run.clock_deck, mirror))
    app.state.mix_script_run = run
    run.task = asyncio.create_task(_perform(app, run), name=f"mix-script:{script.name}")
    return {"status": run.status()}


@router.post("/stop")
async def stop_mix_script(request: Request) -> dict[str, Any]:
    """Stop the run in progress; the knobs stay where the script left them."""
    await _stop(request.app, "stopped")
    run = _current(request.app)
    return {"status": run.status() if run is not None else dict(_IDLE)}


@router.get("")
async def mix_script_status(request: Request) -> dict[str, Any]:
    run = _current(request.app)
    return {"status": run.status() if run is not None else dict(_IDLE)}
