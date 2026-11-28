"""OJ duties: a task OJ keeps watching after its reply ends, such as running a set.

A duty is one small asyncio task on the engine's own event loop (no second
process, no thread, no model call while all is well). Every
:data:`CHECK_INTERVAL_S` it reads the page's UI mirror over loopback, beats its
heartbeat, and asks the pure :func:`assess` what, if anything, is wrong:

- ``silent``: no deck has played for :data:`SILENCE_GRACE_S` while the set has
  tracks left, and the last stop was not his own pause;
- ``unarmed``: the playing set track is near its end with nothing armed:
  :data:`NEAR_END_S` with Auto DJ off; with Auto DJ on, which owns the decks
  while it is on, only once it has missed its own window
  (:data:`AUTO_DJ_MISSED_S` left), so the two never load over each other.

It answers by the simplest safe path, through the same ``/api/v1/commands``
orders a tool would send: load the set's next track on a deck the room cannot
hear, bring its fader up and the crossfader to its side, and play it (at once
when silent, at the outgoing track's end when unarmed). A duty never deletes,
never loads onto an audible deck, and acts only when the approval groups each
order needs are ticked (read live from ``/api/v1/assistant/approval-modes``)
and the duty is not ``watch_only`` (OJ4's hold). His hands win: a deck he
paused is not restarted; the duty notes it and keeps watching.

Mimicked: Claude Code's background tasks (one registry, list / read / stop by
id, output kept as a short event log) and the supervisor pattern of a
heartbeat plus a watchdog that restarts the child by the cheapest safe path.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import shlex
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from apps.engine_core.assistant.agent_contract import ToolCall
from apps.engine_core.assistant.approval_modes import preapproved
from apps.engine_core.assistant.plan import command_order, due_steps
from apps.opendj_cli.mcp_safety import SafetyRefusal, guard_destructive_commands
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation

log = logging.getLogger(__name__)

# ----- configuration ------------------------------------------------------
CHECK_INTERVAL_S: float = 3.0
#: No deck playing for this long, with set tracks left, is silence to fix.
SILENCE_GRACE_S: float = 2.0
#: With Auto DJ off, a playing set track this close to its end gets the next track readied.
NEAR_END_S: float = 25.0
#: One owner of the decks at a time: while Auto DJ is on it owns them, and the duty steps in only
#: once Auto DJ has missed its own window (it arms 16 s before the end, AUTO_PLAY_THRESHOLD_MS)
#: by this much, or the music has stopped.
AUTO_DJ_MISSED_S: float = 10.0
#: The incoming track starts this long before the outgoing one ends, so the hand-over has no gap.
END_LEAD_S: float = 0.4
MAX_EVENTS: int = 40
#: After an action fails, the duty does not try it again for this long (never a blind retry loop).
ACT_BACKOFF_S: float = 15.0
MIRROR_PATH: str = "/api/v1/state/ui-mirror"
COMMANDS_PATH: str = "/api/v1/commands"
APPROVALS_PATH: str = "/api/v1/assistant/approval-modes"
TRACK_PATH: str = "/api/v1/tracks/{stable_id}"
PLAN_PATH: str = "/api/v1/assistant/plan"
READ_TIMEOUT_S: float = 5.0
DECKS: tuple[int, ...] = (1, 2, 3, 4)
#: Crossfader value that puts the A side (or B side) fully in.
CROSSFADER_FOR_SIDE: Mapping[str, str] = {"A": "0", "B": "1"}

DutyState = Literal["live", "ended", "cancelled"]
VerdictKind = Literal["ok", "silent", "unarmed", "set_done", "hands", "no_page"]


# ----- functional core ----------------------------------------------------
@dataclass(frozen=True)
class DeckView:
    deck: int
    stable_id: str | None
    playing: bool
    audible: bool
    position_ms: float | None
    #: The page's own stop record: its sequence number and whether it was his pause.
    stop_seq: int | None
    user_pause: bool


@dataclass(frozen=True)
class Snapshot:
    decks: Mapping[int, DeckView]
    autoplay_enabled: bool
    autoplay_armed: bool
    #: Each channel's crossfader side ("A", "B" or "THRU"), by deck.
    assign: Mapping[int, str]


def snapshot(mirror: Mapping[str, Any]) -> Snapshot | None:
    """The fields a duty watches, or None when the page is closed or its mirror is stale."""
    if mirror.get("mirror_stale") is not False or not isinstance(mirror.get("decks"), Mapping):
        return None
    decks: dict[int, DeckView] = {}
    for key, raw in mirror["decks"].items():
        if not str(key).isdigit() or not isinstance(raw, Mapping):
            continue
        position: Mapping[str, Any] = raw["position"] if isinstance(raw.get("position"), Mapping) else {}
        stop: Mapping[str, Any] = raw["last_stop"] if isinstance(raw.get("last_stop"), Mapping) else {}
        decks[int(key)] = DeckView(
            deck=int(key),
            stable_id=raw.get("stable_id") or None,
            playing=raw.get("playing") is True,
            audible=raw.get("audible") is True,
            position_ms=position.get("ms") if isinstance(position.get("ms"), int | float) else None,
            stop_seq=stop.get("seq") if isinstance(stop.get("seq"), int) else None,
            user_pause=stop.get("user_pause") is True,
        )
    channels = (mirror.get("mixer") or {}).get("channels") or {}
    assign = {int(k): str(v.get("assign", "THRU")) for k, v in channels.items() if str(k).isdigit()}
    return Snapshot(
        decks=decks,
        autoplay_enabled=mirror.get("autoplay_enabled") is True,
        autoplay_armed=mirror.get("autoplay_armed") is True,
        assign=assign,
    )


@dataclass(frozen=True)
class Verdict:
    kind: VerdictKind
    #: The set track to start next (silent / unarmed).
    next_id: str | None = None
    #: Seconds left on the playing set track (unarmed).
    remaining_s: float | None = None
    detail: str = ""


def next_in_set(track_ids: Sequence[str], current_id: str | None, played: set[str]) -> str | None:
    """The set track after ``current_id`` that has not played yet; the first unplayed one when current is outside the set."""
    start = track_ids.index(current_id) + 1 if current_id in track_ids else 0
    return next((tid for tid in track_ids[start:] if tid not in played), None)


def assess(
    *,
    snap: Snapshot,
    track_ids: Sequence[str],
    current_id: str | None,
    played: set[str],
    silent_for_s: float,
    durations_ms: Mapping[str, float],
    hands_off: bool,
) -> Verdict:
    """What is wrong with the set right now, from one snapshot. No I/O."""
    playing = [d for d in snap.decks.values() if d.playing and d.stable_id]
    upcoming = next_in_set(track_ids, current_id, played)
    if upcoming is None and current_id is not None and playing and all(d.stable_id not in track_ids for d in playing):
        return Verdict("set_done", detail="the last track of the set has played and Auto DJ played on")
    if not playing:
        return _assess_silence(upcoming, silent_for_s, hands_off=hands_off)
    if upcoming is None or snap.autoplay_armed:
        return Verdict("ok")
    return _assess_near_end(snap, playing, track_ids, upcoming, durations_ms)


def _assess_silence(upcoming: str | None, silent_for_s: float, *, hands_off: bool) -> Verdict:
    if upcoming is None:
        return Verdict("set_done", detail="the last track of the set has played")
    if hands_off:
        return Verdict("hands", detail="he paused the music himself")
    if silent_for_s < SILENCE_GRACE_S:
        return Verdict("ok")
    return Verdict("silent", next_id=upcoming, detail=f"no deck has played for {silent_for_s:.0f} s")


def _assess_near_end(
    snap: Snapshot,
    playing: Sequence[DeckView],
    track_ids: Sequence[str],
    upcoming: str,
    durations_ms: Mapping[str, float],
) -> Verdict:
    waiting = any(d.stable_id == upcoming and not d.playing for d in snap.decks.values())
    near_s = AUTO_DJ_MISSED_S if snap.autoplay_enabled else NEAR_END_S
    for deck in playing:
        duration = durations_ms.get(deck.stable_id or "")
        if deck.stable_id not in track_ids or duration is None or deck.position_ms is None:
            continue
        remaining_s = (duration - deck.position_ms) / 1000.0
        if remaining_s <= near_s:
            detail = "next track is waiting" if waiting else f"{remaining_s:.0f} s left"
            return Verdict("unarmed", next_id=upcoming, remaining_s=remaining_s, detail=detail)
    return Verdict("ok")


def pick_free_deck(snap: Snapshot, prefer_not: int | None) -> int | None:
    """A deck the room cannot hear: empty first, then loaded and stopped; never a playing or audible one."""
    free = [d for d in snap.decks.values() if not d.playing and not d.audible and d.deck != prefer_not]
    free.sort(key=lambda d: (d.stable_id is not None, d.deck))
    return free[0].deck if free else None


def start_orders(deck: int, stable_id: str, side: str | None, *, load: bool) -> list[list[str]]:
    """CLI token lists for: (load), fader up, crossfader to the deck's side, play."""
    tokens: list[list[str]] = [["load", str(deck), stable_id]] if load else []
    tokens.append(["fader", str(deck), "1"])
    if side is not None and side in CROSSFADER_FOR_SIDE:
        tokens.append(["crossfader", CROSSFADER_FOR_SIDE[side]])
    tokens.append(["play", str(deck)])
    return tokens


#: The approval group each order verb needs (approval_modes.GROUPS).
GROUP_FOR_VERB: Mapping[str, str] = {
    "load": "decks",
    "fader": "playback",
    "crossfader": "playback",
    "play": "playback",
    "autoplay": "transitions",
}


def missing_groups(orders: Sequence[Sequence[str]], ticked: set[str]) -> list[str]:
    needed = {GROUP_FOR_VERB[tokens[0]] for tokens in orders}
    return sorted(needed - ticked)


# ----- the duty record ----------------------------------------------------
@dataclass
class DutyEvent:
    at: float
    kind: str
    text: str

    def out(self) -> dict[str, Any]:
        return {"at": _iso(self.at), "kind": self.kind, "text": self.text}


@dataclass
class Duty:
    id: str
    kind: Literal["run_set"]
    title: str
    playlist_id: str | None
    set_id: int | None
    track_ids: tuple[str, ...]
    watch_only: bool
    started_at: float
    state: DutyState = "live"
    ended_reason: str | None = None
    beats: int = 0
    last_check_at: float | None = None
    model_calls: int = 0
    actions: int = 0
    current_id: str | None = None
    played: set[str] = field(default_factory=set)
    hands_off: bool = False
    #: The page plays the music; with no page open the duty can see but not act.
    page_open: bool = True
    #: Auto DJ was on when the set started, so a reloaded page gets it back.
    wants_autoplay: bool = True
    events: deque[DutyEvent] = field(default_factory=lambda: deque(maxlen=MAX_EVENTS))
    #: Incoming track already loaded for an end-of-track hand-over: (deck, stable_id).
    staged: tuple[int, str] | None = None
    _silent_since: float | None = None
    _last_stop_seq: dict[int, int] = field(default_factory=dict)
    _last_problem: str | None = None
    _act_blocked_until: float = 0.0

    def note(self, kind: str, text: str) -> None:
        self.events.append(DutyEvent(at=time.time(), kind=kind, text=text))

    def out(self, *, with_events: bool = True) -> dict[str, Any]:
        position = self.track_ids.index(self.current_id) + 1 if self.current_id in self.track_ids else None
        body: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "state": self.state,
            "ended_reason": self.ended_reason,
            "playlist_id": self.playlist_id,
            "set_id": self.set_id,
            "track_count": len(self.track_ids),
            "track_position": position,
            "played_count": len(self.played),
            "watch_only": self.watch_only,
            "hands_off": self.hands_off,
            "page_open": self.page_open,
            "started_at": _iso(self.started_at),
            "last_check_at": None if self.last_check_at is None else _iso(self.last_check_at),
            "beats": self.beats,
            "actions": self.actions,
            "model_calls": self.model_calls,
            "line": self.line(),
        }
        if with_events:
            body["events"] = [event.out() for event in self.events]
        return body

    def line(self) -> str:
        """The one compact line the panel shows while the duty is live."""
        where = ""
        if self.current_id in self.track_ids:
            where = f", track {self.track_ids.index(self.current_id) + 1} of {len(self.track_ids)}"
        last = self.events[-1].text if self.events else "started"
        if not self.page_open:
            return f"Cannot act on {self.title}{where}: the player page is closed. {last}"
        mode = "Watching (hold on, I only report)" if self.watch_only else "Watching"
        return f"{mode} {self.title}{where}. {last}"


def _iso(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


# ----- imperative shell ---------------------------------------------------
Getter = Callable[[str], Awaitable[Any]]
Poster = Callable[[str, Any], Awaitable[Any]]


class DutyError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Engine:
    """The engine's public routes, as the duty uses them (loopback HTTP, like every OJ tool)."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url

    async def get(self, path: str) -> Any:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=READ_TIMEOUT_S) as client:
            response = await client.get(path)
        if response.status_code == 409:
            return None
        response.raise_for_status()
        return response.json()

    async def post(self, path: str, body: Any) -> Any:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=READ_TIMEOUT_S * 3) as client:
            response = await client.post(path, json=body)
        response.raise_for_status()
        return response.json()

    async def patch(self, path: str, body: Any) -> Any:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=READ_TIMEOUT_S) as client:
            response = await client.patch(path, json=body)
        response.raise_for_status()
        return response.json()


async def run_order(engine: Engine, tokens: Sequence[str]) -> None:
    """Post one CLI-grammar order; a step that did not succeed raises."""
    result = await engine.post(COMMANDS_PATH, single(parse_invocation(list(tokens))))
    steps = result.get("steps") if isinstance(result, dict) else None
    if not isinstance(steps, list) or not steps or any(step.get("status") != "succeeded" for step in steps):
        raise DutyError("command_failed", f"{' '.join(tokens)}: {result!r}"[:300])


class Watcher:
    """One duty's loop: beat, read, assess, act."""

    def __init__(self, duty: Duty, engine: Engine, *, interval_s: float = CHECK_INTERVAL_S) -> None:
        self.duty = duty
        self.engine = engine
        self.interval_s = interval_s
        self.durations_ms: dict[str, float] = {}
        self.task: asyncio.Task[None] | None = None
        self._handover: asyncio.Task[None] | None = None

    def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self._loop(), name=f"oj-duty-{self.duty.id}")

    def stop(self) -> None:
        for task in (self.task, self._handover):
            if task is not None and not task.done():
                task.cancel()

    async def _loop(self) -> None:
        while self.duty.state == "live":
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  # one bad beat is recorded, never the end of the watch
                self._problem(
                    "check_failed", f"A check failed ({str(exc)[:120] or type(exc).__name__}); still watching."
                )
                log.warning("oj duty %s check failed: %r", self.duty.id, exc)
            await asyncio.sleep(self.interval_s)

    async def check(self) -> Verdict:
        duty = self.duty
        now = time.monotonic()
        duty.beats += 1
        duty.last_check_at = time.time()
        mirror = await self.engine.get(MIRROR_PATH)
        snap = None if mirror is None else snapshot(mirror)
        if snap is None:
            duty.page_open = False
            self._problem("no_page", "The player page is closed, so I cannot play anything until it is back.")
            return Verdict("no_page")
        if not duty.page_open:
            duty.page_open = True
            await self._restore(snap)
        self._track_hands(snap)
        playing = self._follow_playing(snap, now)
        await self._learn_durations(playing)
        verdict = assess(
            snap=snap,
            track_ids=duty.track_ids,
            current_id=duty.current_id,
            played=duty.played | ({duty.current_id} if duty.current_id and not playing else set()),
            silent_for_s=0.0 if duty._silent_since is None else now - duty._silent_since,
            durations_ms=self.durations_ms,
            hands_off=duty.hands_off,
        )
        await self._answer(snap, verdict)
        await self._run_due_steps(snap)
        return verdict

    def _follow_playing(self, snap: Snapshot, now: float) -> list[DeckView]:
        """Note which set track plays, what has played, and since when nothing has."""
        duty = self.duty
        playing = [d for d in snap.decks.values() if d.playing and d.stable_id]
        for deck in playing:
            if deck.stable_id in duty.track_ids:
                if deck.stable_id != duty.current_id and duty.current_id is not None:
                    duty.played.add(duty.current_id)
                duty.current_id = deck.stable_id
            if duty.staged and duty.staged[1] == deck.stable_id:
                duty.staged = None
        duty._silent_since = None if playing else (duty._silent_since or now)
        if playing:
            duty.hands_off = False
        return playing

    async def _answer(self, snap: Snapshot, verdict: Verdict) -> None:
        duty = self.duty
        if verdict.kind == "set_done":
            finish(duty, "ended", "the set has finished")
        elif verdict.kind == "silent":
            await self._start_now(snap, verdict)
        elif verdict.kind == "unarmed":
            await self._stage_handover(snap, verdict)
        elif verdict.kind == "hands":
            self._problem("hands", "You paused it, so I am leaving the decks to you and still watching.")
        elif verdict.kind == "ok":
            duty._last_problem = None

    async def _run_due_steps(self, snap: Snapshot) -> None:
        """Do each plan step whose point has come (a position in a playing track, or a time), then tick it."""
        plan = await self.engine.get(PLAN_PATH)
        if not plan or not plan.get("steps"):
            return
        playing = {
            d.stable_id: d.position_ms
            for d in snap.decks.values()
            if d.playing and d.stable_id and d.position_ms is not None
        }
        audible = {d.deck for d in snap.decks.values() if d.playing or d.audible}
        for step in due_steps(plan["steps"], playing, _iso(time.time())):
            await self._run_step(step, audible)

    async def _run_step(self, step: Mapping[str, Any], audible: set[int]) -> None:
        command, what = str(step["command"]), f"do plan step {step['id']} ({step['text']})"
        if self.duty.watch_only:
            self._problem(f"held_step_{step['id']}", f"Hold is on, so I did not {what}.")
            return
        modes = await self.engine.get(APPROVALS_PATH)
        ticked = {g["id"] for g in (modes or {}).get("groups", []) if g.get("preapproved")}
        call = ToolCall(id=f"plan-{step['id']}", name="command", arguments={"verb": command})
        if not preapproved(call, ticked, audible):
            self._problem(f"step_needs_approval_{step['id']}", f"I wanted to {what} but it needs your approval.")
            return
        try:
            guard_destructive_commands(command_order(command))
        except SafetyRefusal as exc:
            await self.engine.patch(f"{PLAN_PATH}/steps/{step['id']}", {"state": "failed", "note": str(exc)[:200]})
            self.duty.note("step_failed", f"Plan step {step['id']} refused: {exc}")
            return
        ok = await self._act([shlex.split(command)], what)
        state, note = ("done", f"done at {_iso(time.time())}") if ok else ("failed", "the app refused it")
        await self.engine.patch(f"{PLAN_PATH}/steps/{step['id']}", {"state": state, "note": note})
        self.duty.note("step_done" if ok else "step_failed", f"Plan step {step['id']}: {step['text']} ({state}).")

    async def _restore(self, snap: Snapshot) -> None:
        """A page came back (reload or restart): turn Auto DJ back on once; silence is then rescued as usual."""
        self.duty.note("page_back", "The player page is back; picking the set up again.")
        if self.duty.wants_autoplay and not snap.autoplay_enabled:
            order = ["autoplay", "enabled=true", "by_user=true"]
            if await self._allowed([order], "turn Auto DJ back on"):
                await self._act([order], "turn Auto DJ back on")

    async def _act(self, orders: Sequence[Sequence[str]], what: str, *, counts: bool = True) -> bool:
        """Run orders once; a failure is noted and blocks acting for ACT_BACKOFF_S."""
        if time.monotonic() < self.duty._act_blocked_until:
            return False
        try:
            for tokens in orders:
                await run_order(self.engine, tokens)
        except (DutyError, httpx.HTTPError) as exc:
            self.duty._act_blocked_until = time.monotonic() + ACT_BACKOFF_S
            self.duty.note(
                "act_failed",
                f"I tried to {what} but it failed ({str(exc)[:100]}); I will not retry for {ACT_BACKOFF_S:.0f} s.",
            )
            return False
        if counts:
            self.duty.actions += 1
        return True

    def _track_hands(self, snap: Snapshot) -> None:
        for deck in snap.decks.values():
            seq = deck.stop_seq
            if seq is None:
                continue
            previous = self.duty._last_stop_seq.get(deck.deck)
            self.duty._last_stop_seq[deck.deck] = seq
            if previous is not None and seq != previous and deck.user_pause:
                self.duty.hands_off = True
                self.duty.note("hands", f"You paused deck {deck.deck}; I will not restart it.")

    async def _learn_durations(self, playing: Sequence[DeckView]) -> None:
        for deck in playing:
            sid = deck.stable_id
            if sid and sid in self.duty.track_ids and sid not in self.durations_ms:
                track = await self.engine.get(TRACK_PATH.format(stable_id=sid))
                if isinstance(track, Mapping) and isinstance(track.get("duration_ms"), int | float):
                    self.durations_ms[sid] = float(track["duration_ms"])

    def _problem(self, kind: str, text: str) -> None:
        """Note a problem once per occurrence, not on every beat."""
        if self.duty._last_problem != kind:
            self.duty._last_problem = kind
            self.duty.note(kind, text)

    async def _allowed(self, orders: Sequence[Sequence[str]], what: str) -> bool:
        if self.duty.watch_only:
            self._problem("held", f"Hold is on, so I did not {what}.")
            return False
        modes = await self.engine.get(APPROVALS_PATH)
        ticked = {g["id"] for g in (modes or {}).get("groups", []) if g.get("preapproved")}
        missing = missing_groups(orders, ticked)
        if missing:
            self._problem(
                "needs_approval", f"I wanted to {what} but {', '.join(missing)} is not ticked under Approvals."
            )
            return False
        return True

    async def _start_now(self, snap: Snapshot, verdict: Verdict) -> None:
        assert verdict.next_id is not None
        staged = self.duty.staged
        deck: int | None
        if staged and snap.decks.get(staged[0]) and snap.decks[staged[0]].stable_id == staged[1]:
            deck, load = staged[0], False
        else:
            deck, load = pick_free_deck(snap, None), True
        if deck is None:
            self._problem("no_free_deck", "The music stopped and every deck is busy; I cannot start the next track.")
            return
        orders = start_orders(deck, verdict.next_id, snap.assign.get(deck), load=load)
        if not await self._allowed(orders, "start the next track of the set"):
            return
        if not await self._act(orders, "start the next track of the set"):
            return
        self.duty.staged = None
        self.duty._last_problem = None
        position = self.duty.track_ids.index(verdict.next_id) + 1
        self.duty.note("acted", f"The music stopped ({verdict.detail}), so I started track {position} on deck {deck}.")

    async def _stage_handover(self, snap: Snapshot, verdict: Verdict) -> None:
        assert verdict.next_id is not None and verdict.remaining_s is not None
        if self._handover is not None and not self._handover.done():
            return
        waiting = next((d.deck for d in snap.decks.values() if d.stable_id == verdict.next_id and not d.playing), None)
        if self.duty.staged is None and waiting is not None:
            self.duty.staged = (waiting, verdict.next_id)
        if self.duty.staged is None:
            playing = next((d.deck for d in snap.decks.values() if d.playing), None)
            deck = pick_free_deck(snap, playing)
            if deck is None:
                self._problem(
                    "no_free_deck", "Nothing is armed and every deck is busy, so I cannot ready the next track."
                )
                return
            load = [["load", str(deck), verdict.next_id]]
            if not await self._allowed(load, "ready the next track"):
                return
            if not await self._act(load, "ready the next track", counts=False):
                return
            self.duty.staged = (deck, verdict.next_id)
            position = self.duty.track_ids.index(verdict.next_id) + 1
            self.duty.note("staged", f"Auto DJ had nothing armed, so I readied track {position} on deck {deck}.")
        deck, sid = self.duty.staged
        delay = max(0.0, verdict.remaining_s - END_LEAD_S)
        self._handover = asyncio.get_running_loop().create_task(self._play_at_end(deck, sid, delay))

    async def _play_at_end(self, deck: int, stable_id: str, delay_s: float) -> None:
        await asyncio.sleep(delay_s)
        if self.duty.state != "live" or self.duty.hands_off or self.duty.staged != (deck, stable_id):
            return
        mirror = await self.engine.get(MIRROR_PATH)
        fresh = None if mirror is None else snapshot(mirror)
        if fresh is None or fresh.autoplay_armed or (fresh.decks.get(deck) and fresh.decks[deck].playing):
            return
        orders = start_orders(deck, stable_id, fresh.assign.get(deck), load=False)
        if not await self._allowed(orders, "start the next track at the end of this one"):
            return
        if not await self._act(orders, "start the next track at the end of this one"):
            return
        self.duty.staged = None
        position = self.duty.track_ids.index(stable_id) + 1
        self.duty.note("acted", f"Started track {position} on deck {deck} as the last one ended.")


def finish(duty: Duty, state: DutyState, reason: str) -> None:
    if duty.state != "live":
        return
    duty.state = state
    duty.ended_reason = reason
    duty.note(state, f"Stopped watching: {reason}.")


# ----- registry -----------------------------------------------------------
@dataclass(frozen=True)
class SetSpec:
    """The set a duty keeps playing: its title, ordered tracks, where it came from, and how to watch."""

    title: str
    track_ids: Sequence[str]
    playlist_id: str | None = None
    set_id: int | None = None
    watch_only: bool = False
    current_id: str | None = None
    wants_autoplay: bool = True


class Duties:
    """Every duty this engine process holds; one per kind is live at a time (a new set replaces the old watch)."""

    def __init__(self) -> None:
        self._duties: dict[str, Duty] = {}
        self._watchers: dict[str, Watcher] = {}
        self._ids = itertools.count(1)

    def start(self, *, base_url: str, spec: SetSpec, interval_s: float | None = None) -> Duty:
        if not spec.track_ids:
            raise DutyError("invalid_arguments", "a set duty needs at least one track")
        for live in [d for d in self._duties.values() if d.state == "live" and d.kind == "run_set"]:
            self.cancel(live.id, "a new set replaced it")
        duty = Duty(
            id=f"duty-{next(self._ids)}",
            kind="run_set",
            title=spec.title,
            playlist_id=spec.playlist_id,
            set_id=spec.set_id,
            track_ids=tuple(spec.track_ids),
            watch_only=spec.watch_only,
            started_at=time.time(),
            current_id=spec.current_id,
            wants_autoplay=spec.wants_autoplay,
        )
        duty.note("started", "Started watching the set.")
        watcher = Watcher(duty, Engine(base_url), interval_s=CHECK_INTERVAL_S if interval_s is None else interval_s)
        self._duties[duty.id] = duty
        self._watchers[duty.id] = watcher
        watcher.start()
        return duty

    def get(self, duty_id: str) -> Duty:
        if duty_id not in self._duties:
            raise DutyError("not_found", f"no duty {duty_id!r}")
        return self._duties[duty_id]

    def list(self, *, live_only: bool = False) -> list[Duty]:
        return [d for d in self._duties.values() if d.state == "live" or not live_only]

    def cancel(self, duty_id: str, reason: str) -> Duty:
        duty = self.get(duty_id)
        finish(duty, "cancelled", reason)
        self._watchers[duty_id].stop()
        return duty

    def stop_all(self) -> None:
        for duty_id in list(self._watchers):
            if self._duties[duty_id].state == "live":
                self.cancel(duty_id, "the engine is shutting down")


DUTIES = Duties()

__all__ = [
    "CHECK_INTERVAL_S",
    "DUTIES",
    "Duties",
    "Duty",
    "DutyError",
    "SetSpec",
    "Snapshot",
    "Verdict",
    "Watcher",
    "assess",
    "missing_groups",
    "next_in_set",
    "pick_free_deck",
    "snapshot",
    "start_orders",
]
