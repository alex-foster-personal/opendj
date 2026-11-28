"""Rate-limit uvicorn access logging to prevent disk exhaustion, and keep secrets out of it."""

from __future__ import annotations

import logging
import re
import time
from collections import deque

ACCESS_LOG_MAX_LINES_PER_SECOND = 50
ACCESS_LOG_SUSTAINED_SECONDS = 60

_MUTE_LOGGER = "apps.engine_core.access_log"


class AccessLogRateGate:
    def __init__(
        self,
        *,
        max_lines_per_second: int = ACCESS_LOG_MAX_LINES_PER_SECOND,
        window_seconds: int = ACCESS_LOG_SUSTAINED_SECONDS,
    ) -> None:
        self.max_lines_per_second = max_lines_per_second
        self.window_seconds = window_seconds
        self._timestamps: deque[float] = deque()
        self._muted = False

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()

    def allow(self, now: float | None = None) -> bool:
        if now is None:
            now = time.monotonic()
        self._prune(now)
        threshold = self.max_lines_per_second * self.window_seconds
        if len(self._timestamps) >= threshold:
            if not self._muted:
                self._muted = True
                rate = len(self._timestamps) / self.window_seconds
                logging.getLogger(_MUTE_LOGGER).warning(
                    "uvicorn access logging muted: %.1f lines/s over %ds (threshold %d/s)",
                    rate,
                    self.window_seconds,
                    self.max_lines_per_second,
                )
            return False
        if self._muted:
            self._muted = False
        self._timestamps.append(now)
        return True


class AccessLogRateFilter(logging.Filter):
    def __init__(self, gate: AccessLogRateGate | None = None) -> None:
        super().__init__()
        self.gate = gate or AccessLogRateGate()

    def filter(self, _record: logging.LogRecord) -> bool:
        return self.gate.allow()


#: What a redacted query value becomes in the access log.
ACCESS_LOG_REDACTED = "<redacted>"

#: Query parameter names whose value is a credential whatever it looks like: any
#: name containing one of these, or with ``auth``/``session`` as a word, or exactly
#: ``code`` / ``sig`` (OAuth code, signed URL). ``author`` or ``key`` (a musical key) stay.
_SENSITIVE_NAME_PARTS = (
    "token",
    "secret",
    "passw",
    "credential",
    "signature",
    "apikey",
    "api_key",
    "access_key",
    "stream_key",
)
_SENSITIVE_NAME_WORDS = frozenset({"auth", "authorization", "session"})
_SENSITIVE_NAMES = frozenset({"code", "sig"})
#: A value shaped like a credential under any name: a bearer header, a provider key
#: prefix or a JWT. Long hex ids (stable ids) are deliberately not token-shaped.
_TOKEN_VALUE_RE = re.compile(
    r"^(?:[Bb]earer(?:\s|%20|\+)|sk-[A-Za-z0-9]{10,}|gh[pousr]_[A-Za-z0-9]{10,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.)"
)


def _sensitive_name(name: str) -> bool:
    lower = name.lower()
    if lower in _SENSITIVE_NAMES or any(part in lower for part in _SENSITIVE_NAME_PARTS):
        return True
    return any(word in _SENSITIVE_NAME_WORDS for word in re.split(r"[_.\-]", lower))


def redact_query(path: str) -> str:
    """The request target with each sensitive query value replaced; the route path is kept as is."""
    route, sep, query = path.partition("?")
    if not sep:
        return path
    pairs = []
    for pair in query.split("&"):
        name, eq, value = pair.partition("=")
        if eq and value and (_sensitive_name(name) or _TOKEN_VALUE_RE.search(value)):
            pair = f"{name}={ACCESS_LOG_REDACTED}"
        pairs.append(pair)
    return f"{route}?{'&'.join(pairs)}"


class AccessLogRedactFilter(logging.Filter):
    """Redact sensitive query values in uvicorn's access line ``(client, method, target, http, status)``."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], redact_query(args[2]), *args[3:])
        return True


def configure_access_log_sampling() -> None:
    gate = AccessLogRateGate()
    access = logging.getLogger("uvicorn.access")
    access.addFilter(AccessLogRedactFilter())
    access.addFilter(AccessLogRateFilter(gate))


__all__ = [
    "ACCESS_LOG_MAX_LINES_PER_SECOND",
    "ACCESS_LOG_REDACTED",
    "ACCESS_LOG_SUSTAINED_SECONDS",
    "AccessLogRateFilter",
    "AccessLogRateGate",
    "AccessLogRedactFilter",
    "configure_access_log_sampling",
    "redact_query",
]
