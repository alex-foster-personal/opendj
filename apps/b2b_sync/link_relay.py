"""B2BRELAY-01..05: carry the Link tempo and beat timeline over the pairing channel when Link cannot.

When the two laptops are paired but Ableton Link cannot see the partner (multicast blocked:
Tailscale, client-isolated Wi-Fi; the ``multicast_blocked`` verdict of
``multicast_diagnosis``), each laptop keeps its OWN local Link session through its own
Carabiner, and this relay keeps the two sessions in step over the B2B door:

- the ON AIR laptop is authoritative for tempo and timeline. Its door answers sealed ``ping``
  (its Link host time, for the clock estimate) and ``state`` (role, tempo, the Link time of
  beat 0, long-polled so a tempo change crosses in about half a round trip);
- the FOLLOWING laptop estimates the offset between the two Link clocks
  (``relay_clock.SkewCorrectedMedian``, slewed), maps the leader's timeline onto its own clock,
  and aligns its LOCAL Link session (tempo, then ``force-beat-at-time`` when the bar phase is
  off by more than ``CFG.DEADBAND_MS``). Its decks follow the local session as always.

One source of truth: the relay only writes to Link when Link itself cannot carry the session.
It engages on ``multicast_blocked``, and before every write it re-checks that this laptop's
Carabiner AND the leader's count 0 Link peers, that both relays are engaged, and that the roles
are FOLLOWING here and ON AIR there. A Link that sees any peer stands the relay down at once.

The wire: every request and answer is AES-GCM sealed under a key derived (HKDF) from the
pairing token, which never crosses the wire itself. A request's associated data names its
path; an answer's binds the request's nonce, so a replayed answer cannot satisfy a new
request. A replayed request only earns an answer the replayer cannot read (both routes are
read-only).

Pure parts (``next_engaged``, ``relay_mode``, ``plan_alignment``, the sealing) are unit
tested; :class:`LinkRelay` holds the threads.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from apps.ableton_link.carabiner import CarabinerClient, CarabinerUnavailable
from apps.ableton_link.link_clock import DEFAULT_QUANTUM, link_now_us
from apps.b2b_sync.link_relay_config import (  # noqa: F401  # re-exported: public surface
    CFG,
    ENGAGE_VERDICTS,
    HOLD_VERDICTS,
    Mode,
    RelayWireError,
    Sync,
    WriteOutcome,
)
from apps.b2b_sync.link_relay_decisions import (  # re-exported public names
    AlignPlan,
    Timeline,
    _classify_carabiner_failure,
    next_engaged,
    plan_alignment,
    relay_mode,
    sync_state,
)
from apps.b2b_sync.link_relay_seal import (  # re-exported
    WireClock,
    answer_aad,
    relay_key,
    request_aad,
    seal,
    unseal,
)
from apps.b2b_sync.relay_clock import ClockEstimate, SkewCorrectedMedian, SlewedOffset, sample_from_ping
from apps.b2b_transport.contract import (
    ChannelTimeout,
    ChannelTransportError,
    PairedChannel,
)

_LOG = logging.getLogger(__name__)


def _transport_failure_message(operation: str, exc: Exception) -> str:
    if isinstance(exc, ChannelTransportError):
        return f"{operation}: {exc.original_error_type}: {exc.message}"
    return f"{operation}: {type(exc).__name__}: {exc}"


# ---------------------------------------------------------------- the service


def _token_of(channel: PairedChannel) -> str:
    """The pairing token the relay's frame key derives from; a channel without one is a bug."""
    if not channel.token:
        raise RelayWireError(f"the {channel.kind} pairing carries no token")
    return channel.token


@dataclass(frozen=True)
class LeaderState:
    """One ``state`` answer, as received (wire clock domain)."""

    seq: int
    role: str
    engaged: bool
    joined: bool
    connected: bool
    peers: int | None
    bpm: float | None
    start_us: float | None
    received_at: float  # local monotonic

    @classmethod
    def parse(cls, payload: dict[str, Any], received_at: float) -> LeaderState:
        try:
            peers = payload["peers"]
            bpm, start = payload["bpm"], payload["start_us"]
            return cls(
                seq=int(payload["seq"]),
                role=str(payload["role"]),
                engaged=bool(payload["engaged"]),
                joined=bool(payload["joined"]),
                connected=bool(payload["connected"]),
                peers=None if peers is None else int(peers),
                bpm=None if bpm is None else float(bpm),
                start_us=None if start is None else float(start),
                received_at=received_at,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RelayWireError(f"relay state answer is missing or mistyped: {exc}") from exc


class LinkRelay:
    """Both halves: the door answers (any role) and the follower loops (when engaged)."""

    def __init__(
        self,
        *,
        client: Callable[[], CarabinerClient | None],
        role: Callable[[], str],
        peer: Callable[[], PairedChannel | None],
        verdict: Callable[[], tuple[str, str]],
        enabled: Callable[[], bool],
        wire_clock: WireClock | None = None,
        now_us: Callable[[], float] = link_now_us,
    ) -> None:
        self._client, self._role, self._peer, self._verdict_fn, self._enabled = client, role, peer, verdict, enabled
        self._now_us = now_us
        self.wire = (
            wire_clock if wire_clock is not None else WireClock.from_env(os.environ.get(CFG.INJECT_ENV), now_us())
        )
        if self.wire.injected:
            _LOG.warning(
                "b2b relay: INJECTED wire clock %+.6f s, %+.1f ppm (test rigs only)",
                self.wire.offset_us / 1e6,
                self.wire.skew_ppm,
            )
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._state_changed = threading.Event()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.engaged = False
        self.reason = "not started"
        self._verdict: tuple[str, str] | None = None
        self._verdict_at: float | None = None
        self._engaged_since: float | None = None
        self._estimator = SkewCorrectedMedian()
        self._slewed = SlewedOffset()
        self._estimate: ClockEstimate | None = None
        self._leader: LeaderState | None = None
        self._plan: AlignPlan | None = None
        self._last_sync_at: float | None = None
        self._last_write_outcome: WriteOutcome | None = None
        self._last_write_at: float | None = None
        self._last_error: str | None = None
        self._counts = {
            "pings": 0,
            "ping_failures": 0,
            "watch_answers": 0,
            "watch_failures": 0,
            "forces": 0,
            "tempo_sets": 0,
            "refused_writes": 0,
            "engagements": 0,
        }
        # leader half: the state sequence the door serves
        self._state_key: tuple[Any, ...] | None = None
        self._state_seq = 0
        self._carabiner_session_restore: Callable[[], None] | None = None

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        with self._lock:
            if self._threads:
                return
            client = self._client()
            if client is not None:
                self._carabiner_session_restore = client.chain_session_change(self._state_changed.set)
            self._stop.clear()
            self.reason = "starting"
            loops = [("verdict", self._verdict_loop), ("align", self._align_loop), ("ping", self._ping_loop)]
            loops += [(f"watch-{k}", self._watch_loop) for k in range(CFG.WATCHERS)]
            for name, target in loops:
                thread = threading.Thread(target=target, name=f"b2b-relay-{name}", daemon=True)
                self._threads.append(thread)
                thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        threads, self._threads = self._threads, []
        for thread in threads:
            thread.join(timeout=4.0)
        if self._carabiner_session_restore is not None:
            self._carabiner_session_restore()
            self._carabiner_session_restore = None
        with self._lock:
            self.engaged = False
            self.reason = "stopped"

    @property
    def running(self) -> bool:
        return bool(self._threads) and not self._stop.is_set()

    # ------------------------------------------------------------ leader half (door answers)

    def _local_view(self) -> dict[str, Any]:
        client = self._client()
        snap = client.snapshot() if client is not None else None
        bpm = snap.bpm if snap is not None and snap.connected else None
        start = snap.start_us if snap is not None and snap.connected else None
        return {
            "role": self._role(),
            "engaged": self.engaged,
            "joined": client is not None,
            "connected": bool(snap and snap.connected),
            "peers": snap.peers if snap else None,
            "bpm": None if bpm is None else self.wire.tempo(bpm),
            "start_us": None if start is None else self.wire.stamp(start),
        }

    def _current_state(self) -> dict[str, Any]:
        view = self._local_view()
        start = view["start_us"]
        key = (
            view["role"],
            view["engaged"],
            view["joined"],
            view["connected"],
            view["peers"],
            None if view["bpm"] is None else round(view["bpm"], 6),
            None if start is None else round(start / CFG.START_CHANGE_US),
        )
        with self._lock:
            if key != self._state_key:
                self._state_key = key
                self._state_seq += 1
                self._state_changed.set()
            return {**view, "seq": self._state_seq}

    def door_post(self, path: str, raw: bytes) -> tuple[int, dict[str, Any]]:
        """Answer a sealed ``ping`` or ``state`` from the partner. (status, JSON body)."""
        door = self._peer()
        if door is None:
            return 409, {"detail": {"code": "not_paired", "message": "this laptop is not paired"}}
        if path not in (CFG.PING_PATH, CFG.STATE_PATH):
            return 404, {"detail": "not a relay path"}
        key = relay_key(_token_of(door))
        try:
            body, nonce = unseal(key, json.loads(raw or b"{}"), request_aad(path))
        except (RelayWireError, ValueError) as exc:
            return 401, {"detail": {"code": "relay_auth", "message": str(exc)}}
        if path == CFG.PING_PATH:
            answer = {"t_us": self.wire.stamp(self._now_us())}
        else:
            since = int(body.get("since", -1))
            wait_s = min(max(float(body.get("wait_s", 0.0)), 0.0), CFG.WATCH_WAIT_S)
            deadline = time.monotonic() + wait_s
            state = self._current_state()
            while state["seq"] == since and time.monotonic() < deadline and not self._stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._state_changed.wait(timeout=min(CFG.STATE_POLL_S, remaining))
                self._state_changed.clear()
                state = self._current_state()
            answer = {**state, "t_us": self.wire.stamp(self._now_us())}
        envelope, _ = seal(key, answer, answer_aad(nonce))
        return 200, envelope

    # ------------------------------------------------------------ follower half

    def _exchange(self, door: PairedChannel, path: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        """One sealed exchange over the paired channel: the LAN door, or the internet relay room
        (B2BNET-15), whose own Noise session then wraps these already-sealed frames."""
        key = relay_key(_token_of(door))
        envelope, nonce = seal(key, payload, request_aad(path))
        response = door.post_sealed(
            path,
            json.dumps(envelope).encode(),
            ChannelTimeout(read_s=timeout_s, connect_s=CFG.CONNECT_TIMEOUT_S),
        )
        if response.status_code != 200:
            raise RelayWireError(f"partner answered {path} with {response.status_code}: {response.text[:200]}")
        answer, _ = unseal(key, json.loads(response.body), answer_aad(nonce))
        return answer

    def _ping_once(self, door: PairedChannel) -> None:
        key = relay_key(_token_of(door))
        envelope, nonce = seal(key, {}, request_aad(CFG.PING_PATH))
        body = json.dumps(envelope).encode()
        t_send = self._now_us()
        response = door.post_sealed(
            CFG.PING_PATH,
            body,
            ChannelTimeout(read_s=CFG.PING_TIMEOUT_S, connect_s=CFG.CONNECT_TIMEOUT_S),
        )
        t_recv = self._now_us()
        if response.status_code != 200:
            raise RelayWireError(f"partner answered ping with {response.status_code}: {response.text[:200]}")
        answer, _ = unseal(key, json.loads(response.body), answer_aad(nonce))
        sample = sample_from_ping(t_send, float(answer["t_us"]), t_recv)
        with self._lock:
            self._estimator.add(sample)
            self._counts["pings"] += 1

    def _ping_loop(self) -> None:
        period = 1.0 / CFG.PING_HZ
        last_door: PairedChannel | None = None
        try:
            while not self._stop.is_set():
                started = time.monotonic()
                door = self._peer()
                if self.engaged and door is not None:
                    last_door = door
                    try:
                        self._ping_once(door)
                    except (ChannelTransportError, RelayWireError, ValueError, KeyError) as exc:
                        self._note_failure("ping_failures", _transport_failure_message("ping", exc))
                self._stop.wait(max(0.0, period - (time.monotonic() - started)))
        finally:
            if last_door is not None:
                last_door.close()

    def _watch_loop(self) -> None:
        backoff = 0.1
        #: After a failure the first request asks for the state NOW (since -1), not a long poll that
        #: the leader would hold for WATCH_WAIT_S when nothing changed during the outage.
        fresh_read = True
        last_door: PairedChannel | None = None
        try:
            while not self._stop.is_set():
                door = self._peer()
                if not self.engaged or door is None:
                    self._stop.wait(CFG.TICK_S)
                    fresh_read = True
                    continue
                last_door = door
                since = self._leader.seq if self._leader is not None and not fresh_read else -1
                try:
                    payload = self._exchange(
                        door, CFG.STATE_PATH, {"since": since, "wait_s": CFG.WATCH_WAIT_S}, CFG.WATCH_TIMEOUT_S
                    )
                    state = LeaderState.parse(payload, time.monotonic())
                except (ChannelTransportError, RelayWireError, ValueError) as exc:
                    self._note_failure("watch_failures", _transport_failure_message("state", exc))
                    self._stop.wait(backoff)
                    backoff = min(CFG.WATCH_BACKOFF_MAX_S, backoff * 2)
                    fresh_read = True
                    continue
                with self._lock:
                    # Two watchers answer the same change; never step back to an older sequence
                    # (after a failure the leader may have restarted, so a fresh read always wins).
                    if fresh_read or self._leader is None or state.seq >= self._leader.seq:
                        self._leader = state
                    self._counts["watch_answers"] += 1
                backoff, fresh_read = 0.1, False
                self._wake.set()
        finally:
            if last_door is not None:
                last_door.close()

    def _note_failure(self, counter: str, message: str) -> None:
        with self._lock:
            self._counts[counter] += 1
            self._last_error = message

    def _verdict_loop(self) -> None:
        while not self._stop.is_set():
            try:
                verdict = self._verdict_fn() if self._enabled() else ("unknown", "link.tempo_sync is off")
            except Exception as exc:  # noqa: BLE001 - any probe failure is an unmeasured verdict, named
                verdict = ("unknown", f"the multicast diagnosis failed: {type(exc).__name__}: {exc}")
            with self._lock:
                self._verdict, self._verdict_at = verdict, time.monotonic()
            self._wake.set()
            self._stop.wait(CFG.VERDICT_EVERY_S)

    def _leader_fresh(self, leader: LeaderState | None) -> bool:
        return leader is not None and time.monotonic() - leader.received_at <= CFG.STALE_AFTER_S

    def _align_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(CFG.TICK_S)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - a tick failure is recorded and retried, never silent
                _LOG.exception("b2b relay tick failed")
                self._note_failure("refused_writes", f"tick: {type(exc).__name__}: {exc}")

    def tick(self) -> None:
        """One supervision step: engagement, then (FOLLOWING an ON AIR leader) one alignment."""
        client = self._client()
        snap = client.snapshot() if client is not None else None
        with self._lock:
            verdict = self._verdict[0] if self._verdict is not None else None
            engaged, reason = next_engaged(
                self.engaged,
                paired=self._peer() is not None and self._enabled(),
                joined=client is not None,
                peers=snap.peers if snap is not None and snap.connected else None,
                verdict=verdict,
            )
            if engaged != self.engaged:
                _LOG.info("b2b relay %s: %s", "ENGAGED" if engaged else "stood down", reason)
                self._engaged_since = time.monotonic() if engaged else None
                if engaged:
                    self._counts["engagements"] += 1
                else:
                    self._leader, self._plan = None, None
            self.engaged, self.reason = engaged, reason
            leader = self._leader
        # The last role heard counts while the partner is silent (a partition holds as "follow");
        # only an alignment needs fresh leader state.
        mode = relay_mode(engaged, self._role(), leader.role if leader is not None else None)
        if mode != "follow" or client is None or snap is None or leader is None or not self._leader_fresh(leader):
            return
        self._align(client, leader)

    def _align(self, client: CarabinerClient, leader: LeaderState) -> None:
        snap = client.snapshot()
        now = self._now_us()
        with self._lock:
            estimate = self._estimator.estimate(now)
            self._estimate = estimate
            if estimate is None or not snap.connected or snap.bpm is None or snap.start_us is None:
                return
            if leader.bpm is None or leader.start_us is None:
                self._last_error = "the ON AIR laptop's Link has no session (Carabiner not reporting)"
                return
            offset = self._slewed.update(estimate.offset_us, now)
        plan = plan_alignment(
            Timeline(snap.bpm, snap.start_us), Timeline(leader.bpm, leader.start_us), offset, estimate.skew_ppm, now
        )
        with self._lock:
            self._plan = plan
        if not plan.set_bpm and plan.force_beat is None:
            with self._lock:
                self._last_sync_at = time.monotonic()
            return
        refusal = self._write_refusal(client, leader)
        if refusal is not None:
            with self._lock:
                self._last_write_outcome = "refused"
                self._last_write_at = time.monotonic()
            self._note_failure("refused_writes", f"write refused: {refusal}")
            return
        try:
            if plan.set_bpm:
                client.command(f"bpm {plan.target_bpm:.6f}")
                with self._lock:
                    self._counts["tempo_sets"] += 1
            if plan.force_beat is not None:
                client.set_beat_at_time(plan.force_beat, int(plan.at_us), DEFAULT_QUANTUM, force=True)
                with self._lock:
                    self._counts["forces"] += 1
        except CarabinerUnavailable as exc:
            with self._lock:
                self._last_write_outcome = _classify_carabiner_failure(exc)
                self._last_write_at = time.monotonic()
            self._note_failure("refused_writes", f"Carabiner refused the alignment: {exc}")
            return
        except ValueError as exc:
            with self._lock:
                self._last_write_outcome = "rejected"
                self._last_write_at = time.monotonic()
            self._note_failure("refused_writes", f"Carabiner refused the alignment: {exc}")
            return
        with self._lock:
            self._last_write_outcome = "acknowledged"
            self._last_write_at = time.monotonic()
            self._last_sync_at = time.monotonic()

    def _write_refusal(self, client: CarabinerClient, leader: LeaderState) -> str | None:
        """The one-source-of-truth guard, re-read right before any Link write. None = allowed."""
        snap = client.snapshot()
        if not self.engaged:
            return "the relay is not engaged"
        if snap.peers is None or snap.peers > 0:
            return f"this laptop's Link counts {snap.peers} peers (Link carries the session)"
        if leader.peers is None or leader.peers > 0:
            return f"the ON AIR laptop's Link counts {leader.peers} peers (Link carries the session)"
        if not leader.engaged:
            return "the ON AIR laptop's relay is not engaged"
        if self._role() != "following" or leader.role != "on_air":
            return f"roles are {self._role()} here and {leader.role} there, not following / on_air"
        return None

    # ------------------------------------------------------------ status

    def relay_peers(self) -> int:
        """1 while engaged with a partner heard within ``CFG.STALE_AFTER_S``, else 0. The page adds it
        to Link's own peer count: the session has a partner, and a silent one is a drop (ADR-0124)."""
        with self._lock:
            return 1 if self.engaged and self._leader_fresh(self._leader) else 0

    def status(self) -> dict[str, Any]:
        now_mono = time.monotonic()
        now_us = self._now_us()
        with self._lock:
            leader, estimate, plan = self._leader, self._estimate, self._plan
            fresh = self._leader_fresh(leader)
            mode = relay_mode(self.engaged, self._role(), leader.role if leader is not None else None)
            if mode == "follow":
                live = self._estimator.estimate(now_us)
                if live is not None:
                    estimate = live
            door = self._peer()
            client = self._client()
            snap = client.snapshot() if client is not None else None
            return {
                "running": self.running,
                #: B2BNET-15: which paired channel carries the relay (``lan`` door or ``internet`` relay room).
                "channel": None if door is None else door.kind,
                "engaged": self.engaged,
                "relay_peers": 1 if self.engaged and fresh else 0,
                "reason": self.reason,
                "engaged_for_s": None if self._engaged_since is None else round(now_mono - self._engaged_since, 2),
                "mode": mode,
                "sync": sync_state(
                    mode=mode,
                    estimate_ready=estimate is not None,
                    leader_fresh=fresh,
                    phase_error_ms=plan.phase_error_ms if plan is not None else None,
                    last_write_outcome=self._last_write_outcome,
                ),
                "verdict": None
                if self._verdict is None
                else {
                    "state": self._verdict[0],
                    "reason": self._verdict[1],
                    "age_s": round(now_mono - (self._verdict_at or now_mono), 2),
                },
                "local": {
                    "role": self._role(),
                    "joined": client is not None,
                    "connected": bool(snap and snap.connected),
                    "peers": snap.peers if snap is not None else None,
                    "bpm": snap.bpm if snap is not None else None,
                },
                "peer": None
                if leader is None
                else {
                    "url": door.label if door is not None else None,
                    "role": leader.role,
                    "engaged": leader.engaged,
                    "peers": leader.peers,
                    "bpm": leader.bpm,
                    "age_s": round(now_mono - leader.received_at, 2),
                },
                "clock": None
                if estimate is None
                else {
                    "offset_ms": round(estimate.offset_us / 1000.0, 3),
                    "applied_offset_ms": None
                    if self._slewed.applied_us is None
                    else round(self._slewed.applied_us / 1000.0, 3),
                    "skew_ppm": round(estimate.skew_ppm, 2),
                    "skew_ready": estimate.skew_ready,
                    "skew_clamped": estimate.skew_clamped,
                    "rtt_ms": round(estimate.rtt_p50_us / 1000.0, 2),
                    "rtt_min_ms": round(estimate.rtt_min_us / 1000.0, 2),
                    "samples": estimate.samples,
                    "steps": self._slewed.steps,
                },
                "phase_error_ms": None if plan is None else round(plan.phase_error_ms, 3),
                "target_bpm": None if plan is None else round(plan.target_bpm, 6),
                "last_sync_age_s": None if self._last_sync_at is None else round(now_mono - self._last_sync_at, 2),
                "last_alignment": None
                if self._last_write_outcome is None or self._last_write_at is None
                else {
                    "outcome": self._last_write_outcome,
                    "age_s": round(now_mono - self._last_write_at, 2),
                    "error": None if self._last_write_outcome == "acknowledged" else self._last_error,
                },
                "counts": dict(self._counts),
                "last_error": self._last_error,
                "injected_clock": None
                if not self.wire.injected
                else {
                    "offset_s": self.wire.offset_us / 1e6,
                    "skew_ppm": self.wire.skew_ppm,
                    "ref_us": self.wire.ref_us,
                },
            }
