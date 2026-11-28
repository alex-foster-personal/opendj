"""Desktop sign-in handoff: the system browser finishes consent, the app claims the session.

In the desktop shell Google's consent page opens in the SYSTEM browser, so
the callback lands there and a cookie set on that response is a cookie the
app's own window never sees (#14907: sign-in timed out every time). A login
started with ``handoff`` instead parks the identity here when the callback
lands, and the app's window claims it with ``POST /api/v1/auth/claim``, which
sets the session cookie on the app's own response.

What keeps that safe:

* **Two secrets, one of them never in a URL.** ``state`` travels through the
  consent URL and the callback URL, so it sits in the system browser's
  history. A claim also needs ``claim_secret``, minted beside ``state`` and
  returned only in the ``POST /login`` JSON body. Only its sha256 is held.
* **Single use.** The first good claim pops the identity under a lock; a
  replay answers "already claimed" and plants nothing.
* **Short expiry.** A claim must land within :data:`CLAIM_TTL_SECONDS` of the
  callback, and never after :data:`PENDING_LOGIN_TTL_SECONDS` from the login.
* **No session until the claim.** The callback keeps the Google identity, not
  a session token, so an unclaimed handoff never leaves a usable session
  behind, and nothing here is ever written to a log.

Held in memory on purpose, like :class:`apps.webui.server.auth.PendingLoginStore`:
a daemon restart mid-sign-in should invalidate the handoff, not resurrect it.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from apps.webui.server.auth import PENDING_LOGIN_TTL_SECONDS, GoogleIdentity

#: Seconds the app has to claim a session once the callback has landed. The
#: desktop poll runs every 1.5 s, so a live app claims within a tick or two.
CLAIM_TTL_SECONDS = 120


class ClaimOutcome(Enum):
    """Why a claim did not hand over a session. Each maps to one HTTP answer."""

    PENDING = "pending"  # the consent has not come back yet: keep polling
    UNKNOWN = "unknown"  # no such handoff, or the secret does not match
    CLAIMED = "claimed"  # already handed over once
    EXPIRED = "expired"  # too late; start the sign-in again


class ClaimRefused(Exception):
    """A claim that hands over nothing, with the reason."""

    def __init__(self, outcome: ClaimOutcome) -> None:
        super().__init__(outcome.value)
        self.outcome = outcome


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


@dataclass
class _Handoff:
    secret_sha256: str
    created_at: float
    identity: GoogleIdentity | None = None
    ready_at: float | None = None
    claimed: bool = False


class HandoffStore:
    """``state`` -> one claimable desktop sign-in, single use, short-lived."""

    def __init__(
        self,
        *,
        pending_ttl_seconds: int = PENDING_LOGIN_TTL_SECONDS,
        claim_ttl_seconds: int = CLAIM_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._pending_ttl = pending_ttl_seconds
        self._claim_ttl = claim_ttl_seconds
        self._clock = clock
        self._entries: dict[str, _Handoff] = {}
        self._lock = threading.Lock()

    def open(self, state: str) -> str:
        """Register a handoff for ``state`` and return its raw claim secret (shown once)."""
        secret = secrets.token_urlsafe(32)
        with self._lock:
            self._purge()
            self._entries[state] = _Handoff(secret_sha256=_digest(secret), created_at=self._clock())
        return secret

    def is_handoff(self, state: str) -> bool:
        """True when ``state`` was started as a desktop handoff and is still held."""
        with self._lock:
            return state in self._entries

    def ready(self, state: str, identity: GoogleIdentity) -> bool:
        """Park the callback's identity for the claim; False when no live handoff waits."""
        with self._lock:
            entry = self._entries.get(state)
            if entry is None or entry.claimed or entry.identity is not None or self._expired(entry):
                return False
            entry.identity = identity
            entry.ready_at = self._clock()
            return True

    def drop(self, state: str) -> None:
        """Forget a handoff whose consent failed, so the poll stops on "unknown"."""
        with self._lock:
            self._entries.pop(state, None)

    def claim(self, state: str, secret: str) -> GoogleIdentity:
        """Hand over the identity exactly once, or raise :class:`ClaimRefused` with why."""
        with self._lock:
            entry = self._entries.get(state)
            if entry is None or not secrets.compare_digest(entry.secret_sha256, _digest(secret)):
                raise ClaimRefused(ClaimOutcome.UNKNOWN)
            if entry.claimed:
                raise ClaimRefused(ClaimOutcome.CLAIMED)
            if self._expired(entry):
                entry.identity = None
                raise ClaimRefused(ClaimOutcome.EXPIRED)
            if entry.identity is None:
                raise ClaimRefused(ClaimOutcome.PENDING)
            identity = entry.identity
            # Keep the claimed row (without the identity) until it ages out,
            # so a replay answers "claimed" rather than "unknown".
            entry.identity = None
            entry.claimed = True
            return identity

    def _expired(self, entry: _Handoff) -> bool:
        now = self._clock()
        if now - entry.created_at > self._pending_ttl:
            return True
        return entry.ready_at is not None and now - entry.ready_at > self._claim_ttl

    def _purge(self) -> None:
        """Drop handoffs old enough that no answer about them matters any more."""
        horizon = self._clock() - 2 * self._pending_ttl
        for state, entry in list(self._entries.items()):
            if entry.created_at < horizon:
                del self._entries[state]

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


__all__ = ["CLAIM_TTL_SECONDS", "ClaimOutcome", "ClaimRefused", "HandoffStore"]
