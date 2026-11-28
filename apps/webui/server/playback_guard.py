"""One playback and xrun guard every background worker asks before it decodes or walks the library.

Ahead-analysis already holds while a deck plays and for XRUN_COOLDOWN_S after an xrun; the
audio-quality scan, the library jobs autostart and the path-availability refresh had no such check
(issue #15819). ``PlaybackGuard`` reads the same ui-mirror state ahead-analysis reads, through the
same helpers, so every worker holds for the same reasons:

- ``paused_playing`` while any ui-mirror deck reports playing (playback wins over the xrun cooldown);
- ``paused_xrun`` for XRUN_COOLDOWN_S after the mirror's xrun count changes (a rise is a new xrun, a
  drop is a new page session whose earlier xruns are invisible, so it holds too);
- None otherwise, including when there is no mirror at all: an idle engine with no page open is not held.

    [if] the ui-mirror shows deck 1 playing [then ⛔️] hold_reason() is not paused_playing
    [if] no deck plays and the xrun count rose 2 s ago [then ⛔️] hold_reason() is not paused_xrun
    [if] there is no mirror at all [then ⛔️] hold_reason() is not None
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from apps.shared.sync_runtime_gates import any_deck_playing
from apps.webui.server.ahead_analysis import PAUSED_XRUN_STATE, XRUN_COOLDOWN_S
from apps.webui.server.ahead_analysis_mirror import mirror_age_s, mirror_xruns

log = logging.getLogger(__name__)

#: Same string ahead-analysis reports in PAUSED_STATES; a test pins the two together.
PAUSED_PLAYING_STATE: str = "paused_playing"


class PlaybackGuard:
    """Why background work must hold right now, or None (issue #15819)."""

    def __init__(self, app_state: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self._app_state = app_state
        self._clock = clock
        self._xruns_seen: int | None = None
        self._xrun_hold_until: float = float("-inf")

    def hold_reason(self) -> str | None:
        now = self._clock()
        mirror = getattr(self._app_state, "ui_mirror", None)
        # Sample on every call, so an xrun while a deck plays still starts the cooldown.
        self._observe_xruns(mirror, now)
        if any_deck_playing(mirror, now_monotonic_s=now):
            return PAUSED_PLAYING_STATE
        if now < self._xrun_hold_until:
            return PAUSED_XRUN_STATE
        return None

    def _observe_xruns(self, mirror: Mapping[str, Any] | None, now: float) -> None:
        received = getattr(self._app_state, "ui_mirror_received_monotonic", None)
        count = mirror_xruns(mirror, age_s=mirror_age_s(received, now=now))
        if count is None:
            return
        seen = self._xruns_seen
        if seen is not None and count != seen:
            # Same rule as ahead-analysis _observe_xruns: a rise is a new xrun, a drop is a new
            # page session (reload or mirror leadership move) whose earlier xruns are invisible.
            log.info("playback guard: xrun count %d -> %d, background work holds %.0f s", seen, count, XRUN_COOLDOWN_S)
            self._xrun_hold_until = now + XRUN_COOLDOWN_S
        self._xruns_seen = count
