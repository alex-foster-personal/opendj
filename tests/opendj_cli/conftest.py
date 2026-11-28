"""A real engine on a real socket, plus the page that claims its orders.

``engine`` serves the production app (AGENT-02's mirror route and AGENT-03's
order broker) over a loopback socket, and :class:`PerformancePage` is a client
of those same routes doing what the browser does: publish a mirror, poll for
the next order, execute it, post the result document back. The CLI then reaches
that engine through the origin it read out of a real lock file. Nothing on the
CLI's side of that boundary is stood in for.

WHAT THIS IS NOT. ``_EXECUTORS`` is a MODEL of how the production mirror answers
a command, not the browser's ``dispatchPerformanceCommand`` and not the DSP
graph. It cannot be: there is no headless audio path (see
``apps/opendj_cli/__init__.py``), the Web Audio engine is browser-owned, and a
pytest process has no page to open. The browser half of the contract is pinned
two other ways - ``test_bus_parity.py`` reads the live TypeScript union that
validates a command on the wire, and the frontend suite owns the dispatcher and
the graph - so a passing test here is evidence about the CLI, never about the
engine.

The risk that buys is a model that agrees with the CLI's own expectations
instead of with production, which is how ``unload`` shipped unconfirmable
(#1739). Every divergence found is corrected against the named production
source, and each executor below cites the source it models.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from tests.fixtures_state import state_db  # noqa: F401  (shared throwaway state DB, PR #10616)
from tests.opendj_cli.updater_rig import updater
from tests.waits import LIVENESS_CHECK_S, THREAD_HANG_GUARD_S

# BigRfc-1: this conftest must not import apps.webui.server.app, app_wiring, any router, or
# tests/opendj_cli/engine_fixtures. A conftest import puts every test beneath it
# in the selector's reach of that module ("conftest reach" in
# scripts/ci_test_selection_rules.py). The live-engine fixtures live in
# tests/opendj_cli/engine_fixtures.py, and a test that builds the app imports
# them by name.

# Published for pytest: the AGENT-13 updater fixture lives in updater_rig.
__all__ = ["updater"]

POLL_S = 0.02

# DL-2 (#9429): skin default px for layout regions; keep in sync with layoutView() in
# apps/webui/frontend/src/lib/rb/layout-regions.ts.
_LAYOUT_DEFAULTS: dict[str, int] = {"browser.tree": 300}


def deck_mirror() -> dict[str, Any]:
    return {
        # `buildUiMirror` publishes stable_id beside title: title alone cannot
        # say WHICH track landed on an already-loaded deck.
        "stable_id": None,
        "title": None,
        "artist": None,
        "playing": False,
        "audible": False,
        "bpm": 124.0,
        # The PITCHED tempo (`playbackBpm(..., tempoRatio: st.pitch, ...)`), and
        # so the one a beat-relative Duration really travels at. Published per
        # deck by `buildUiMirror`; the CLI sizes a ramp deadline off it.
        "effective_bpm": 124.0,
        "position": {"ms": 0.0, "bars_beats": "1.1", "phrase": 1},
        "pitch": 1.0,
        "presentation_clock": {
            "source": "audio_output",
            "desired_revision": 0,
            "presented_revision": 0,
        },
        "sync": {"mode": "beat", "enabled": False},
        "stems": {
            "status": "unavailable",
            "available_controls": [],
            "controls": {
                "vocal": {"muted": False, "solo": False, "gain": 0.5, "fx_send": 0.0},
                "instrumental": {"muted": False, "solo": False, "gain": 0.5, "fx_send": 0.0},
                "drums": {"muted": False, "solo": False, "gain": 0.5, "fx_send": 0.0},
            },
        },
    }


def channel_mirror(deck_id: int) -> dict[str, Any]:
    return {
        "deck_id": deck_id,
        "trim": 0.5,
        "eq_high": 0.5,
        "eq_mid": 0.5,
        "eq_low": 0.5,
        "filter": 0.5,
        "fader": 1.0,
        "assign": "A",
        "cue_enabled": False,
        "stem_eq_mode": False,
    }


def blank_mirror() -> dict[str, Any]:
    return {
        "client_open": True,
        "context_state": "running",
        "master": {"muted": False, "level": 0.8, "rms": 0.02},
        "mixer": {
            "channels": {str(deck): channel_mirror(deck) for deck in (1, 2, 3, 4)},
            "crossfader": 0.5,
        },
        # `buildUiMirror` publishes the elected master at the top level: it is
        # what `_ramp` resolves `clock: master` against
        # (apps/webui/frontend/src/lib/rb/agent-orders.ts), and with no master
        # the page throws `no_master` rather than holding the order open.
        "master_deck": 1,
        "master_mode": "auto",
        "master_reason": None,
        "decks": {str(deck): deck_mirror() for deck in (1, 2, 3, 4)},
        "layout": {
            "skin": "default",
            "regions": {
                "browser.tree": {"px": 300, "min": 220, "max": 520, "collapsed": False},
            },
        },
        "toasts": [],
    }


def _deck_of(mirror: dict[str, Any], command: dict[str, Any]) -> dict[str, Any]:
    return mirror["decks"][str(command["deck"])]


def _channel_of(mirror: dict[str, Any], command: dict[str, Any]) -> dict[str, Any]:
    return mirror["mixer"]["channels"][str(command["deck"])]


class StepRefused(Exception):
    """The page refused one step and named why: becomes a ``failed`` step document."""

    def __init__(self, step: dict[str, Any]) -> None:
        super().__init__(step["error"])
        self.step = step


def _load(mirror: dict[str, Any], command: dict[str, Any]) -> dict[str, Any] | None:
    """A load, behind the replacement guard production runs first.

    Source: ``assertDeckReplacementAllowed`` (``audio-engine-guards.ts``) refuses
    a deck that is playing or audible, and ``deckPlayingRefusal``
    (``agent-load-refusal.ts``) reports it as ``code: deck_playing``. With
    ``replace_playing: true`` the dispatcher ejects the deck first
    (``_execute`` in ``performance-ipc.svelte.ts``) and the step names what it
    stopped (``playingDeckReplaced``).
    """
    deck = _deck_of(mirror, command)
    replaced: dict[str, Any] | None = None
    if deck["playing"] or deck["audible"]:
        snapshot = {
            "deck": command["deck"],
            "stable_id": deck["stable_id"],
            "title": deck["title"],
            "artist": deck["artist"],
            "position_ms": round(deck["position"]["ms"]),
        }
        if command.get("replace_playing") is not True:
            active = [name for name in ("playing", "audible") if deck[name]]
            raise StepRefused(
                {
                    "status": "failed",
                    "error": f"load: deck {command['deck']} must be fully stopped before "
                    f"replacement; active state: {', '.join(active)}",
                    "code": "deck_playing",
                    "detail": {
                        **snapshot,
                        "active_state": active,
                        "override": {**command, "replace_playing": True},
                    },
                }
            )
        replaced = snapshot
        deck["playing"] = False
        deck["audible"] = False
    deck["stable_id"] = command["stable_id"]
    deck["title"] = f"title of {command['stable_id']}"
    return None if replaced is None else {"replaced_playing": replaced}


def _unload(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    """``engine.unload`` resets the slot to ``_emptyDeckState``: title null.

    Source: ``apps/webui/frontend/src/lib/rb/audio-engine.svelte.ts`` (unload)
    and ``apps/webui/frontend/src/lib/player/state.svelte.ts``
    (``_emptyDeckState``, ``title: null``). The runtime is replaced with
    ``_emptyRuntime()`` too, so the presentation clock restarts at 0 == 0
    rather than advancing - see ``_TRANSPORT_TYPES`` below.
    """
    deck = _deck_of(mirror, command)
    deck["stable_id"] = None
    deck["title"] = None
    deck["playing"] = False
    deck["presentation_clock"] |= {"desired_revision": 0, "presented_revision": 0}


def _tempo(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    """``setTempoRatio`` lands as ``st.pitch = scheduledTempoRatio``.

    Source: ``apps/webui/frontend/src/lib/rb/audio-engine.svelte.ts``.
    """
    deck = _deck_of(mirror, command)
    deck["pitch"] = command["ratio"]
    if deck["bpm"] is not None:
        deck["effective_bpm"] = deck["bpm"] * command["ratio"]


def _play(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    _deck_of(mirror, command)["playing"] = command["playing"]


def _eq(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    _channel_of(mirror, command)[f"eq_{command['band']}"] = command["value"]


def _knob(key: str) -> Any:
    def apply(mirror: dict[str, Any], command: dict[str, Any]) -> None:
        _channel_of(mirror, command)[key] = command["value"]

    return apply


def _assign(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    _channel_of(mirror, command)["assign"] = command["assign"]


def _channel_cue(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    _channel_of(mirror, command)["cue_enabled"] = command["enabled"]


def _stem_eq_mode(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    _channel_of(mirror, command)["stem_eq_mode"] = command["enabled"]


def _stem_gain(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    deck = _deck_of(mirror, command)
    deck["stems"]["controls"][command["stem"]]["gain"] = command["value"]


def _stem_fx_send(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    deck = _deck_of(mirror, command)
    deck["stems"]["controls"][command["stem"]]["fx_send"] = command["value"]


def _crossfader(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    mirror["mixer"]["crossfader"] = command["value"]


def _master_volume(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    mirror["master"]["level"] = command["value"]


def _master_mute(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    mirror["master"]["muted"] = command["muted"]


def _no_mirror_effect(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    """Applied by production, published by nothing.

    ``buildUiMirror`` (apps/webui/frontend/src/lib/rb/ui-mirror.ts) emits
    title, artist, key, bpm, effective_bpm, position, playing, audible,
    presentation_clock, loop, hot_cues, pitch, sync, stems and phrases per
    deck. ``slip_enabled``, ``quantize_enabled``, ``master_tempo_enabled`` and
    ``key_sync_enabled`` are real deck state that no field carries, so the
    mirror cannot answer for them however well the command ran. That is the
    AGENT-02 gap the ``accepted`` verdict exists to name, and a page that
    silently pretended otherwise would hide it.
    """


def _beat_sync(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    _deck_of(mirror, command)["sync"]["enabled"] = command["enabled"]


def _sync_mode(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    _deck_of(mirror, command)["sync"]["mode"] = command["mode"]


def _set_layout_size(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    """Models setLayoutSize in layout-regions.ts."""

    mirror["layout"]["regions"][command["region"]]["px"] = command["px"]


def _reset_layout(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    """Models resetLayout: the skin default, 300 for browser.tree today."""

    regions = mirror["layout"]["regions"]
    for region in ([command["region"]] if "region" in command else list(regions)):
        regions[region]["px"] = _LAYOUT_DEFAULTS[region]


# The presentation clock advances ONLY when a command schedules audio:
# `acknowledgePresentedTransportSchedule` is reached from `_scheduleDeck`, and
# nothing else moves `desired_revision`
# (apps/webui/frontend/src/lib/player/transport/presentation.ts). A knob turn,
# an assign, a sync-mode flip - none of them touch it, so a mirror command
# leaves the clock reading 0 == 0. Bumping it for EVERY deck command, as this
# page first did, made the clock check look like it was affirming something it
# cannot affirm; `unload` resets rather than advances it, so it is not here.
_TRANSPORT_TYPES: frozenset[str] = frozenset({"load", "play", "tempo"})

_EXECUTORS: dict[str, Any] = {
    "load": _load,
    "unload": _unload,
    "play": _play,
    "tempo": _tempo,
    "eq": _eq,
    "trim": _knob("trim"),
    "filter": _knob("filter"),
    "fader": _knob("fader"),
    "assign": _assign,
    "channel_cue": _channel_cue,
    "stem_eq_mode": _stem_eq_mode,
    "stem_gain": _stem_gain,
    "stem_fx_send": _stem_fx_send,
    "crossfader": _crossfader,
    "master_volume": _master_volume,
    "master_mute": _master_mute,
    "beat_sync": _beat_sync,
    "sync_mode": _sync_mode,
    "set_layout_size": _set_layout_size,
    "reset_layout": _reset_layout,
    "slip": _no_mirror_effect,
    "roll": _no_mirror_effect,
    "quantize": _no_mirror_effect,
    "master_tempo": _no_mirror_effect,
    "key_sync": _no_mirror_effect,
}


class PerformancePage:
    """The open performance page, driving the engine's real routes.

    ``apply_commands`` is the switch that reproduces the live fault the CLI has
    to survive: a page that claims an order and reports ``succeeded`` without
    the bus state having moved. ``settle`` is set False to reproduce a deck
    whose presentation clock never catches up.

    Every publish is numbered BEFORE its body is serialized and reported under
    ``_publishes`` once the engine answers, so a test waits on the page's own
    signal rather than on a wall-clock poll: a loaded runner that makes the
    thread slow makes the wait slow, never red. A wait fails three distinct
    ways - DEAD (the loop raised), REJECTED (the engine answered a publish
    with something other than 202) and HANG (the thread is alive and no
    publish it started after the wait began was accepted within the guard).

    A mirror publish or an order poll that times out is a slow tick, not a dead
    page: the loop sends the next one. Letting either timeout escape
    killed the thread mid-order and the engine answered the caller 503, which
    turned runner load red in the one place this fixture promises it cannot.
    """

    stop_timeout_s: float = THREAD_HANG_GUARD_S

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.mirror = blank_mirror()
        self.orders: list[dict[str, Any]] = []
        self.plans: dict[str, dict[str, Any]] = {}
        self.apply_commands = True
        self.settle = True
        self.fail_every_order = False
        # The stem separation store (stem-separate.svelte.ts) is page state no
        # mirror field publishes, so it lives here, not in ``mirror``: the ended
        # job covering each track, and the (deck, track, job) looks a stem_load
        # recorded (noteStemsLoaded).
        self.stem_jobs: dict[str, dict[str, str]] = {}
        self.stems_looked: set[tuple[int, str, str]] = set()
        self._registered = False
        self._running = True
        self._stopped = False
        self._thread: threading.Thread | None = None
        self._crash: BaseException | None = None
        self._publishes = threading.Condition()
        self._publishes_started = 0
        self._last_answered = 0
        self._last_accepted = 0
        self._last_status: int | None = None
        self._last_body = ""
        self._claims = threading.Condition()
        self._claims_polled = 0
        self._claim_polls_timed_out = 0
        self.poll_base_url = base_url
        self.poll_timeout_s = 5.0

    def start(self) -> None:
        baseline = self.publishes_started()
        poll_baseline = self.claims_polled()
        self._thread = threading.Thread(
            target=self._loop, name=f"performance-page {self.base_url}", daemon=True
        )
        self._thread.start()
        self.wait_for_publish_after(baseline, "the page registering its mirror")
        self.wait_for_claim_poll_after(
            poll_baseline, "the page beginning its command poll loop"
        )

    def publishes_started(self) -> int:
        """How many publishes have begun, the baseline for a later wait."""
        with self._publishes:
            return self._publishes_started

    def wait_for_publish_after(self, baseline: int, what: str) -> None:
        """Block until a publish that STARTED after ``baseline`` is accepted.

        Such a publish serialized ``self.mirror`` after the caller read the
        baseline, so every edit the caller made first is in what the engine
        now holds. ``THREAD_HANG_GUARD_S`` is a hang guard, not a budget.
        """
        started = time.monotonic()
        with self._publishes:
            while self._last_accepted <= baseline:
                if self._last_answered > baseline and self._last_status != 202:
                    raise AssertionError(
                        f"REJECTED: {what}: the engine answered a mirror publish with "
                        f"{self._last_status}: {self._last_body}"
                    )
                if self._thread is None or not self._thread.is_alive():
                    raise AssertionError(
                        f"DEAD: {what}: the page thread is not running ({self._crash!r})"
                    )
                elapsed = time.monotonic() - started
                if elapsed > THREAD_HANG_GUARD_S:
                    raise AssertionError(
                        f"HANG: {what}: no publish started after the wait began was "
                        f"accepted within {elapsed:.1f}s (guard {THREAD_HANG_GUARD_S}s; "
                        f"{self._publishes_started} started, {self._last_answered} "
                        f"answered, last status {self._last_status})"
                    )
                self._publishes.wait(timeout=LIVENESS_CHECK_S)

    def claims_polled(self) -> int:
        """How many command polls have finished, the baseline for a later wait."""
        with self._claims:
            return self._claims_polled

    def claim_polls_timed_out(self) -> int:
        """How many command polls ended unanswered."""
        with self._claims:
            return self._claim_polls_timed_out

    def wait_for_claim_poll_after(self, baseline: int, what: str) -> None:
        """Block until a poll to ``/commands/next`` finished after ``baseline``.

        A finished poll means the page is in the broker's claim loop the way the
        browser is after mirror registration. ``THREAD_HANG_GUARD_S`` is a hang
        guard, not a budget.
        """
        started = time.monotonic()
        with self._claims:
            while self._claims_polled <= baseline:
                if self._thread is None or not self._thread.is_alive():
                    raise AssertionError(
                        f"DEAD: {what}: the page thread is not running ({self._crash!r})"
                    )
                elapsed = time.monotonic() - started
                if elapsed > THREAD_HANG_GUARD_S:
                    raise AssertionError(
                        f"HANG: {what}: no command poll finished after the wait began "
                        f"within {elapsed:.1f}s (guard {THREAD_HANG_GUARD_S}s; "
                        f"{self._claims_polled} polls finished)"
                    )
                self._claims.wait(timeout=LIVENESS_CHECK_S)

    def _note_claim_polled(self) -> None:
        with self._claims:
            self._claims_polled += 1
            self._claims.notify_all()

    def stop(self) -> None:
        """Close the page the way its unmount does, so the engine knows it went."""
        if self._stopped:
            return
        self._stopped = True
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=self.stop_timeout_s)
            if self._thread.is_alive():
                raise AssertionError(
                    f"HANG: the page thread {self._thread.name!r} did not exit within "
                    f"{self.stop_timeout_s}s of stop() ({self._crash!r})"
                )
        self._registered = False
        httpx.delete(f"{self.base_url}/api/v1/state/ui-mirror", timeout=5.0)

    def _loop(self) -> None:
        try:
            while self._running:
                self._publish()
                self._claim()
                time.sleep(POLL_S)
        except BaseException as exc:
            # Kept for the waiter's DEAD message, then re-raised unchanged.
            self._crash = exc
            raise

    def _publish(self) -> None:
        with self._publishes:
            self._publishes_started += 1
            number = self._publishes_started
        try:
            response = httpx.put(
                f"{self.base_url}/api/v1/state/ui-mirror", json=self.mirror, timeout=5.0
            )
        except httpx.RequestError:
            # Unanswered, so the waiter keeps waiting for a later publish and
            # its HANG guard still fires if none is ever accepted.
            return
        with self._publishes:
            self._registered = response.status_code == 202
            self._last_answered = number
            self._last_status = response.status_code
            self._last_body = response.text
            if self._registered:
                self._last_accepted = number
            self._publishes.notify_all()

    def _claim(self) -> None:
        if not self._registered:
            return
        try:
            response = httpx.get(
                f"{self.poll_base_url}/api/v1/commands/next", timeout=self.poll_timeout_s
            )
        except httpx.RequestError:
            # Unanswered: do not bump ``_claims_polled``; ``start()`` must wait
            # for a later poll that actually completes.
            with self._claims:
                self._claim_polls_timed_out += 1
            # A slow tick, like a timed-out publish: the next tick polls again.
            # An order the engine handed out on this unanswered poll stays
            # unserved and the caller still gets the engine's 503, as before.
            return
        if response.status_code == 409:
            self._registered = False
            self._note_claim_polled()
            return
        if 500 <= response.status_code < 600:
            return
        response.raise_for_status()
        claimed = response.json()
        if claimed is None:
            self._note_claim_polled()
            return
        self.orders.append({key: value for key, value in claimed.items() if key != "id"})
        before = json.dumps(self.mirror, sort_keys=True)
        steps = self._execute(claimed)
        after = json.dumps(self.mirror, sort_keys=True)
        delta = {"changed": {}} if before == after else {"changed": {"mirror": True}}
        result_url = f"{self.base_url}/api/v1/commands/{claimed['id']}/result"
        result_body = {"steps": steps, "mirror_delta": delta}
        posted = False
        while self._running:
            try:
                httpx.post(
                    result_url,
                    json=result_body,
                    timeout=5.0,
                ).raise_for_status()
                posted = True
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    self._note_claim_polled()
                    return
                time.sleep(POLL_S)
            except httpx.HTTPError:
                time.sleep(POLL_S)
        if not posted:
            self._note_claim_polled()
            return
        # Republish BEFORE the next poll tick, exactly as the browser does:
        # `pollAgentOrders` calls `republish()` the moment the result POST
        # returns (apps/webui/frontend/src/lib/rb/agent-orders.ts). Leaving it
        # to the 20ms loop left the engine serving the PRE-ORDER mirror for a
        # moment after the CLI was told the order succeeded, so a settle check
        # could pass on a reading from before the command ran. Found by
        # mutation: an `unload` asserting the OLD, wrong expectation still
        # confirmed, because the stale mirror still held the old title.
        self._publish()
        self._note_claim_polled()

    def _execute(self, order: dict[str, Any]) -> list[dict[str, Any]]:
        if self.fail_every_order:
            return [{"status": "failed", "error": "the page refused this order"}]
        kind = order["kind"]
        payload = order["payload"]
        if kind == "single":
            return [self._one(payload)]
        if kind == "sequence":
            return [self._one(command) for command in payload]
        if kind == "parallel":
            return [self._one(command) for command in payload]
        if kind == "ramp":
            # A ramp is the page's own loop, and the ONE order production holds
            # open: `_ramp` in agent-orders.ts ticks every 16ms until the plan
            # completes and `executeAgentOrder` awaits it before posting a
            # result, so the CLI waits out the whole declared duration. This
            # page holds for the same wall-clock time where the duration states
            # one (`ms`), then takes the whole step at once - the same end
            # state the browser's interpolation lands on. Beat-relative units
            # are not held: this page has no tempo to resolve them against.
            over = payload["over"]
            if over["unit"] == "ms":
                time.sleep(float(over["n"]) / 1000.0)
            self._apply({**payload["command"], "value": payload["to"]})
            return [{"status": "succeeded"}]
        if kind == "plan":
            return [self._schedule_plan(payload)]
        if kind == "plan_amend":
            return [self._amend_plan(payload)]
        raise AssertionError(f"unknown order kind {kind}")

    def _schedule_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        # Production (`createPlanRunner` in agent-plan.ts) arms a timer and
        # answers at once with {plan_id, status, bar}; the events then fire on
        # the clock deck's bars long after this order's result. This page has
        # no clock, so it records the plan, refuses a second one the way the
        # runner does (plan_busy), and publishes the same `agent_plan` mirror
        # block. It never fires the events.
        current = self.mirror.get("agent_plan")
        if isinstance(current, dict) and current.get("status") in ("scheduled", "running"):
            return {"status": "failed", "error": f"plan_busy: plan {current['id']} is {current['status']}"}
        plan = payload["plan"]
        self.plans[plan["id"]] = plan
        self.mirror["agent_plan"] = {
            "id": plan["id"],
            "style": plan["style"],
            "status": "scheduled",
            "clock_deck": plan["clock"]["deck"],
            "incoming_deck": plan["incoming"]["deck"],
            "start_bar": plan["start_bar"],
            "bars": plan["bars"],
            "bar": None,
            "fired": 0,
            "total": len(plan["events"]),
            "reason": None,
        }
        return {
            "status": "succeeded",
            "result": {"plan_id": plan["id"], "status": "scheduled", "bar": None},
        }

    def _amend_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = self.mirror.get("agent_plan")
        if not isinstance(current, dict) or current.get("id") != payload["id"]:
            return {"status": "failed", "error": f"no plan {payload['id']} is scheduled or running"}
        status = {"abort": "aborted", "finish_now": "done"}.get(payload["action"], current["status"])
        current["status"] = status
        if payload["action"] == "extend":
            current["start_bar"] += payload["bars"]
        return {"status": "succeeded", "result": {"plan_id": payload["id"], "status": status}}

    def _one(self, command: dict[str, Any]) -> dict[str, Any]:
        try:
            result = self._apply(command)
        except StepRefused as refusal:
            return refusal.step
        return {"status": "succeeded"} if result is None else {"status": "succeeded", "result": result}

    def _apply(self, command: dict[str, Any]) -> dict[str, Any] | None:
        if not self.apply_commands:
            return None
        if command["type"] == "stem_separate":
            return self._stem_separate(command)
        if command["type"] == "stem_load":
            return self._stem_load(command)
        handler = _EXECUTORS.get(command["type"])
        if handler is None:
            raise AssertionError(f"the page cannot execute {command['type']}")
        result = handler(self.mirror, command)
        deck = str(command.get("deck"))
        if command["type"] in _TRANSPORT_TYPES and deck in self.mirror["decks"]:
            clock = self.mirror["decks"][deck]["presentation_clock"]
            clock["desired_revision"] += 1
            if self.settle:
                clock["presented_revision"] = clock["desired_revision"]
        return result

    def _stem_separate(self, command: dict[str, Any]) -> None:
        """STEM-77's refusals, in the order production runs them.

        Sources (apps/webui/frontend/src/lib/rb/): an unnamed command on an
        empty deck is refused on receipt (``_dispatchUnknown`` in
        ``performance-ipc.svelte.ts``); a named track the deck no longer holds
        (``separateLoadedDeck`` in ``stem-separation-port.ts``); a deck not on
        NO STEMS, then an ended covering job no stem_load has looked behind
        (``separateDeck`` in ``stem-separate.svelte.ts``). Wording is pinned to
        that source by ``test_simulated_refusals_match_the_page_source``.
        """
        deck_id = command["deck"]
        deck = _deck_of(self.mirror, command)
        if command.get("stable_id") is None and deck["stable_id"] is None:
            _refuse(f"stem_separate: deck {deck_id} has no track loaded")
        expected = command.get("stable_id") or deck["stable_id"]
        if deck["stable_id"] != expected:
            _refuse(f"deck {deck_id} no longer holds {expected}; nothing was separated")
        shown = _stem_status_view_name(deck["stems"])
        if shown != "none":
            _refuse(f"stem_separate: deck {deck_id} does not show NO STEMS (stems are {shown})")
        job = self.stem_jobs.get(expected)
        if job is not None and (deck_id, expected, job["id"]) not in self.stems_looked:
            _refuse(
                f"stem_separate: separation job {job['id']} covering this track ended "
                f"({job['status']}) and deck {deck_id} has not looked for the stems it may "
                f"have written; send stem_load for deck {deck_id} first"
            )

    def _stem_load(self, command: dict[str, Any]) -> None:
        """A stem_load records this deck's look behind an ended job; the bundle stays absent.

        Source: ``stem_load`` in ``performance-ipc.svelte.ts`` skips a deck that
        no longer holds the named track, else ``noteStemsLoadedOnceSettled``
        credits the look to the deck and the ended run (``noteStemsLoaded``).
        """
        held = _deck_of(self.mirror, command)["stable_id"]
        if command.get("stable_id") is not None and held != command["stable_id"]:
            return
        job = self.stem_jobs.get(held) if held is not None else None
        if job is not None:
            self.stems_looked.add((command["deck"], held, job["id"]))


def _refuse(error: str) -> None:
    raise StepRefused({"status": "failed", "error": error})


def _stem_status_view_name(stems: dict[str, Any]) -> str:
    """``stemStatusView(...).name`` (stem-status.ts) for the statuses the mirror carries."""
    status = stems["status"]
    if status != "unavailable":
        return str(status)
    error = stems.get("error")
    if error is None:
        return "empty"
    if error.startswith("stems disabled: "):
        return "off"
    return "none"


class ShellSimulator:
    """The installed desktop shell: poll pending navigate and open Performance."""

    stop_timeout_s: float = THREAD_HANG_GUARD_S

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self._running = False
        self._stopped = False
        self._thread: threading.Thread | None = None
        self._page: PerformancePage | None = None

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(
            target=self._loop, name=f"shell-simulator {self.base_url}", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._running = False
        thread_hang: BaseException | None = None
        try:
            if self._thread is not None:
                self._thread.join(timeout=self.stop_timeout_s)
                if self._thread.is_alive():
                    thread_hang = AssertionError(
                        f"HANG: the shell thread {self._thread.name!r} did not exit within "
                        f"{self.stop_timeout_s}s of stop()"
                    )
        finally:
            if self._page is not None:
                self._page.stop()
                self._page = None
        if thread_hang is not None:
            raise thread_hang

    def _loop(self) -> None:
        while self._running:
            try:
                response = httpx.get(
                    f"{self.base_url}/api/v1/shell/navigate/pending", timeout=2.0
                )
                if response.status_code != 200:
                    time.sleep(POLL_S)
                    continue
                pending = response.json().get("pending")
                if not pending:
                    time.sleep(POLL_S)
                    continue
                if self._page is None:
                    self._page = PerformancePage(self.base_url)
                    self._page.start()
                httpx.post(
                    f"{self.base_url}/api/v1/shell/navigate/ack",
                    json={"id": pending["id"]},
                    timeout=2.0,
                ).raise_for_status()
            except httpx.RequestError:
                pass
            time.sleep(POLL_S)


@dataclass
class Engine:
    """The production app served over a loopback socket, with a lock file."""

    base_url: str
    port: int
    lock_path: Path
    app: Any = field(default=None)
    _pages: list[PerformancePage] = field(default_factory=list, repr=False)
    _shells: list[ShellSimulator] = field(default_factory=list, repr=False)

    def page(self) -> PerformancePage:
        page = PerformancePage(self.base_url)
        self._pages.append(page)
        return page

    def shell(self) -> ShellSimulator:
        shell = ShellSimulator(self.base_url)
        self._shells.append(shell)
        return shell

    def stop_clients(self) -> None:
        """Stop every page and shell this engine handed out, shells first.

        A test that drops its page without stop() leaves a 50 Hz poller hitting
        a dead port for the rest of the pytest process once the engine is gone
        (issue #9628). Stopping here, before the server, repairs every such test.
        """
        errors: list[BaseException] = []
        for shell in self._shells:
            if shell._thread is None:
                shell._stopped = True
                continue
            try:
                shell.stop()
            except (AssertionError, httpx.RequestError) as exc:
                errors.append(exc)
        for page in self._pages:
            if page._thread is None:
                page._stopped = True
                continue
            try:
                page.stop()
            except (AssertionError, httpx.RequestError) as exc:
                errors.append(exc)
        if errors:
            raise AssertionError("; ".join(str(exc) for exc in errors)) from errors[0]
