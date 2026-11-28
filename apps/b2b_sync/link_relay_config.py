"""B2B Link relay configuration constants and wire error types."""

from __future__ import annotations

from typing import Literal

from apps.shared.link_constants import LINK


class CFG:
    PING_HZ: float = 4.0  # the page's own clock ping rate, and the spike's
    PING_TIMEOUT_S: float = 1.0
    #: A dead connection is redialled at least this often, so a healed path is found in about this
    #: long rather than after the kernel's SYN backoff (1, 2, 4 s ...).
    CONNECT_TIMEOUT_S: float = 0.5
    #: The leader holds a ``state`` request this long for a change (long poll).
    WATCH_WAIT_S: float = 1.0
    WATCH_TIMEOUT_S: float = 3.0
    #: Reconnect backoff cap after a failed watch: the research's S3 says cap at 1 s for a live set.
    WATCH_BACKOFF_MAX_S: float = 1.0
    #: Long polls kept outstanding at once. With one, a change made while its answer and the next
    #: request are in flight waits up to a full round trip (round 4: 446 ms p95 at 120 ms RTT); with
    #: two, one is nearly always parked at the leader, so a change crosses in about half a round trip.
    WATCHERS: int = 2
    VERDICT_EVERY_S: float = 2.0
    TICK_S: float = 0.25
    #: Bar phase further off than this is forced back (ms). 5x under B2BSLO-02's 5 ms p95.
    DEADBAND_MS: float = 1.0
    #: B2BSLO-02 / link-session LOCKED_MS: within this the follower reads ``locked``.
    LOCKED_MS: float = LINK.locked_ms  # LINKCONST-01
    #: A tempo this close is the same tempo (8 ppm at 128 BPM, below any crystal skew we correct).
    BPM_EPS: float = 0.001
    #: Leader state older than this (a partition, a dead door) and the follower holds.
    STALE_AFTER_S: float = 2.5
    #: The leader's state loop re-reads its Carabiner this often while a long poll waits.
    STATE_POLL_S: float = 0.005
    #: A beat-0 time that moved less than this did not move (Carabiner prints whole us).
    START_CHANGE_US: float = 100.0
    PATH_PREFIX: str = "/b2b-relay/"
    PING_PATH: str = "/b2b-relay/ping"
    STATE_PATH: str = "/b2b-relay/state"
    #: Test rigs only: ``"<offset_s>,<skew_ppm>"`` puts this laptop's relay answers in a shifted,
    #: skewed clock domain, because two engines on one host share one clock. Logged loudly.
    INJECT_ENV: str = "MDT_B2B_RELAY_INJECT_CLOCK"


#: Detector verdicts that engage an idle relay.
ENGAGE_VERDICTS: frozenset[str] = frozenset({"multicast_blocked"})
#: Verdicts an ENGAGED relay holds through: a lost path (ADR-0124: a drop holds the tempo), a
#: probe that could not measure, or a 0-peer streak restarted by a Carabiner reconnect.
HOLD_VERDICTS: frozenset[str] = frozenset({"multicast_blocked", "waiting", "peer_unreachable", "unknown"})

Mode = Literal["idle", "lead", "follow", "clash", "no_on_air"]
Sync = Literal["none", "locking", "locked", "drifting", "holding"]
WriteOutcome = Literal["acknowledged", "rejected", "timeout", "refused"]


class RelayWireError(RuntimeError):
    """A relay frame could not be opened (wrong key, tampered, replayed answer, bad shape)."""
