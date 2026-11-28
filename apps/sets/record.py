"""Set recording orchestrator.

Plan 12-01 Step 5. Coordinates ffmpeg capture + deck-state pollers +
JSONL append + SQL mirroring + periodic heartbeats. The live lifecycle
is threads-based so tests can drive the loop deterministically; the
CLI wraps ``start`` / ``stop`` / ``resume`` / ``status`` / ``list``.

The recorder is intentionally testable without a real ffmpeg or
djay. Test fixtures pass ``capture_factory`` + ``source_factories``
callables that return stand-in objects.
"""

from __future__ import annotations

from .record_lifecycle import (  # re-exported: public surface on apps.sets.record
    _build_recorder,
    _clear_pid,
    _default_source_factories,
    _write_pid,
    finalize,
    resume,
    start,
    status,
    stop,
)
from .record_recorder import (  # re-exported: public surface on apps.sets.record
    Recorder,
    RecorderConfig,
    _segment_start_from_name,
)
from .record_session import (  # re-exported: public surface on apps.sets.record
    DEFAULT_HEARTBEAT_INTERVAL_S,
    DEFAULT_POLL_INTERVAL_S,
    _SESSION_ID_PATTERN,
    resolve_session_id,
)
from .record_timeline import (  # re-exported: public surface on apps.sets.record
    TimelineCorruptionError,
    TimelineJsonl,
)

__all__ = [
    "DEFAULT_POLL_INTERVAL_S",
    "DEFAULT_HEARTBEAT_INTERVAL_S",
    "resolve_session_id",
    "TimelineCorruptionError",
    "TimelineJsonl",
    "RecorderConfig",
    "Recorder",
    "start",
    "stop",
    "finalize",
    "resume",
    "status",
]
