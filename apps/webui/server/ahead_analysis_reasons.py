"""How the ahead-of-time drain reads a lane failure's reason (split from ahead_analysis.py, #16890).

A queue run reports one reason string per failed track. These helpers decide
whether a reason names the host (every track fails the same way, so the lane
closes here), one track (the track fails, never the lane), a while-playing
retry, or a queue timeout. Pure functions over strings: no I/O, no state.
``ahead_analysis`` re-exports every name under its old spelling, so callers
and tests are unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

#: Host-level causes worth naming verbatim when ffmpeg buries them in stderr.
KNOWN_HOST_CAUSES: tuple[str, ...] = (
    "Requested resampling engine is unavailable",
    "cannot run the pinned resample",
)


def reason_kind(reason: str) -> str:
    """A failure with its track-specific part removed, so a host-wide cause
    (every track failing the same way) is recognisable across a chunk.

    A known host cause anywhere in the text wins (``Cls: <cause>``); else
    ``Cls: <file>: <what failed>: <stderr...>`` becomes ``Cls: <what failed>``;
    anything shaped otherwise
    (e.g. ``TrackVanished: <path> was gone``) is kept whole, i.e. per track.
    """
    # Queue-process failures are already batch-wide. Argparse diagnostics are
    # colon-delimited, so normalizing them would discard the actionable flag.
    if reason.startswith("queue run exit "):
        return reason
    parts = reason.split(": ")
    causes = [cause for cause in KNOWN_HOST_CAUSES if cause in reason]
    if causes:
        label = parts[0] if len(parts) > 1 and " " not in parts[0] else None
        joined = "; ".join(causes)
        return f"{label}: {joined}" if label else joined
    if len(parts) < 3:
        return reason
    return f"{parts[0]}: {parts[2]}"


def is_known_host_cause(reason: str) -> bool:
    return any(cause in reason for cause in KNOWN_HOST_CAUSES)


#: Queue admission refusals name one track's own facts (its length), never the
#: host: a chunk of duration-less tracks closed beatgrid, loudness and waveform
#: library-wide on silver (Wed 4 Nov 2026). They fail the track, never the lane.
#: ``already_current_version`` is the runner skipping a track the drain thought
#: was not done: a disagreement about one track, never a host fault.
PER_TRACK_REASON_PREFIXES: tuple[str, ...] = ("duration_unknown", "already_current_version")
#: Idle scheduling treats these as terminal for a track. While a deck plays, the
#: same reasons on set next tracks still get another attempt on that lane.
PLAYING_RETRY_REASONS: dict[str, tuple[str, ...]] = {
    "beatgrid": PER_TRACK_REASON_PREFIXES,
    "key": ("no_tonal_center",),
}


def is_per_track_reason(reason: str) -> bool:
    return reason.startswith(PER_TRACK_REASON_PREFIXES)


def is_playing_retry_reason(lane: str, reason: str) -> bool:
    return any(reason.startswith(prefix) for prefix in PLAYING_RETRY_REASONS.get(lane, ()))


#: How ``run_lane_via_queue`` words a queue call that outlived QUEUE_TIMEOUT_S.
TIMEOUT_REASON: str = "queue call timed out"


def batch_timed_out(chunk: Sequence[str], errors: Mapping[str, str]) -> bool:
    """A multi-track batch whose every track carries the queue-timeout reason."""
    return len(chunk) > 1 and all(errors.get(sid, "").startswith(TIMEOUT_REASON) for sid in chunk)


def shared_reason(chunk: Sequence[str], errors: Mapping[str, str]) -> str | None:
    """The one reason kind every track of a multi-track chunk failed with, else None."""
    distinct = {reason_kind(why) for why in errors.values()}
    if len(chunk) > 1 and len(errors) == len(chunk) and len(distinct) == 1:
        return distinct.pop()
    return None
