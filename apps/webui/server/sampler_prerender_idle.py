"""Idle edge sampler pre-render: renders sampler slots that have no cached clip yet to disk (issue 15145).

Saving a loop hot cue already warms that track's clips (EDGESAMP-15173). Slots saved before that, and
rekordbox-only loops, still rendered on their first press. This worker walks the catalogue while no deck
plays and renders a small batch of missing mix clips per pass, at low priority, through
``sampler_clips.prerender_clips`` (which itself stops the moment a deck starts). It copies the
``grid_phase_precompute`` worker: armed by the daemon entry points from an env var, started at server
start after the boot grace, stopped with the other services at quit. Nothing is held between passes:
each pass builds the catalogue, renders, and drops it.

Mini-PRD:
  ✔︎ ✅ 🎯 a pass renders up to BATCH_SIZE slots with no cached clip and skips slots already on disk
    [if] one slot has a clip on disk and another does not [then] only the missing one is rendered [else ⛔️]
  ✔︎ ✅ 🎯 a pass renders nothing while a deck plays
    [if] a deck is playing [then] the pass yields, ffmpeg never runs [else ⛔️]
  ✔︎ ✅ 🎯 the catalogue is built once as soon as the boot grace ends, before any render, so the first listing is warm
    [if] the worker starts [then] a later listing derives nothing [else ⛔️]
    [if] that build fails [then] it is logged at error level and the worker carries on [else ⛔️]
  ✔︎ ✅ 🎯 a slot whose audio file is not on this machine is skipped, logged once per pass
    [if] the audio file is missing [then] the pass ends without an error and renders nothing [else ⛔️]
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from apps.shared.env_on_off import read_on_off_environ

from . import boot_grace, sampler_clips
from .sampler_catalogue import build_catalogue

log = logging.getLogger(__name__)

SAMPLER_PRERENDER_ENV: str = "MUSIC_DJ_SAMPLER_PRERENDER"
SAMPLER_PRERENDER_VALUES: tuple[str, ...] = ("on", "off")
THREAD_NAME: str = "webui.sampler-prerender-idle"
BATCH_SIZE: int = 4  # clips per pass: a pass is a few seconds of low-priority ffmpeg at most
BUSY_INTERVAL_S: float = 10.0  # after a full batch or a yield: more may be waiting
IDLE_INTERVAL_S: float = 300.0  # nothing missing: the hot cue save path covers new loops
STOP_JOIN_S: float = 5.0


def arm_from_environ(environ: Mapping[str, str]) -> bool:
    return read_on_off_environ(
        environ,
        env_key=SAMPLER_PRERENDER_ENV,
        allowed=SAMPLER_PRERENDER_VALUES,
        default="on",
        normalize=True,
    )


@dataclass
class SamplerPrerenderStatus:
    state: str = "idle"
    ticks: int = 0
    rendered: int = 0
    unavailable: int = 0
    updated_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------- one pass ------------------------------------------------------------------


def missing_clip_slots(
    request: Request, slots: Iterable[dict[str, Any]], limit: int
) -> tuple[list[dict[str, Any]], set[str]]:
    """Up to ``limit`` slots with no mix clip on disk, and the tracks skipped because their audio is not here."""
    batch: list[dict[str, Any]] = []
    unavailable: set[str] = set()
    seen: set[tuple[str, int, int]] = set()
    for slot in slots:
        sid, key = slot["stable_id"], (slot["stable_id"], slot["in_ms"], slot["out_ms"])
        if sid in unavailable or key in seen:
            continue
        seen.add(key)
        try:
            source = sampler_clips.clip_source(request, sid, None)
            dest = sampler_clips.clip_dest(request, sid, slot["in_ms"], slot["out_ms"], source, None)
        except (HTTPException, OSError):  # AUDIO_NOT_FOUND, or the file vanished between lookup and stat
            unavailable.add(sid)
            continue
        if not dest.is_file():
            batch.append(slot)
            if len(batch) >= limit:
                break
    return batch, unavailable


def prerender_pass(app: FastAPI, limit: int = BATCH_SIZE) -> tuple[int, bool]:
    """One idle pass: (clips rendered, yielded to a playing deck)."""
    request = Request({"type": "http", "app": app, "headers": []})
    if sampler_clips.deck_playing(request):
        return 0, True
    batch, unavailable = missing_clip_slots(request, build_catalogue(request, app.state.backend).slots, limit)
    if unavailable:
        log.info("sampler: idle pre-render skipped %d tracks whose audio is not on this machine", len(unavailable))
    rendered = sampler_clips.prerender_clips(request, batch)
    return rendered, rendered < len(batch)  # prerender_clips stops early only for a deck that started


# ---------- worker --------------------------------------------------------------------


class SamplerPrerenderIdle:
    def __init__(
        self,
        app: FastAPI,
        *,
        grace: boot_grace.BootGrace = boot_grace.NO_GRACE,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._app = app
        self._grace = grace
        self._clock = clock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._status = SamplerPrerenderStatus()
        self._tick_lock = threading.Lock()

    def status(self) -> SamplerPrerenderStatus:
        return self._status

    def tick(self) -> str:
        with self._tick_lock:
            rendered, yielded = prerender_pass(self._app)
            self._status.state = "yielded" if yielded else ("rendering" if rendered else "idle")
            self._status.ticks += 1
            self._status.rendered += rendered
            self._status.updated_at = self._clock()
            return self._status.state

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=THREAD_NAME, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=STOP_JOIN_S)
        self._thread = None

    def warm(self) -> None:
        """Build the catalogue once, whatever the decks do, so the owner's first listing answers it unbuilt."""
        request = Request({"type": "http", "app": self._app, "headers": []})
        try:
            slots = len(build_catalogue(request, self._app.state.backend).slots)
        except Exception:
            log.exception("sampler: start-up catalogue warm failed; the first listing builds it")
            return
        log.info("sampler: start-up catalogue warm built %d slots", slots)

    def _run(self) -> None:
        self._grace.wait(self._stop)
        if not self._stop.is_set():
            self.warm()
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("sampler idle pre-render tick failed")
                self._status.state = "blocked"
                self._status.updated_at = self._clock()
            interval_s = IDLE_INTERVAL_S if self._status.state in ("idle", "blocked") else BUSY_INTERVAL_S
            self._stop.wait(interval_s)


def build_for_app(app: FastAPI) -> SamplerPrerenderIdle:
    return SamplerPrerenderIdle(app, grace=boot_grace.for_app(app))


__all__ = [
    "BATCH_SIZE",
    "SAMPLER_PRERENDER_ENV",
    "SamplerPrerenderIdle",
    "SamplerPrerenderStatus",
    "arm_from_environ",
    "build_for_app",
    "missing_clip_slots",
    "prerender_pass",
]
