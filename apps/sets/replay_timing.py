"""Sample-clock replay offsets (private-path-redacted section 7).

Replay schedules control events by ``sample`` against the transport, never by
wall-clock text, so an offset depends only on the event and start samples.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class ReplayTimingError(ValueError):
    """An event sample cannot be placed on the replay transport."""


def _whole_sample(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReplayTimingError(f"{name} must be an integer sample, got {value!r}")
    return value


def replay_offset_s(event: Mapping[str, Any], *, start_sample: int, sample_rate: int) -> float:
    """Return seconds from the recording start to ``event['sample']``.

    Rejects an event that precedes ``start_sample``; ignores ``wall_clock``.
    """
    start = _whole_sample("start_sample", start_sample)
    rate = _whole_sample("sample_rate", sample_rate)
    if rate <= 0:
        raise ReplayTimingError(f"sample_rate must be positive, got {rate}")
    sample = _whole_sample("sample", event.get("sample"))
    if sample < start:
        raise ReplayTimingError(f"event sample {sample} precedes the recording start sample {start}")
    return (sample - start) / rate
