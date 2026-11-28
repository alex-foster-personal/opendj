"""Compare supplied, like-for-like live-generation-on/off XRUN measurements.

This policy neither collects samples nor enables a runtime generator. Counts must
come from the same machine, deck count, and tracks (private-path-redacted).
"""

from __future__ import annotations

from typing import Final

from apps.stems.live_capability import LiveStemsCapabilityError

S1_XRUN_DELTA_MAX: Final[int] = 0


def _require_xrun_count(name: str, count: int | None) -> int:
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise LiveStemsCapabilityError(f"{name} requires a nonnegative integer XRUN count, got {count!r}")
    return count


def evaluate_live_generation_xruns(*, live_off_xruns: int | None, live_on_xruns: int | None) -> bool:
    """Refuse any added XRUNs; callers must honor False, never downgrade it to a warning.

    Equal or lower live-on counts pass this delta check, even when nonzero; this
    does not certify that a baseline with existing glitches is otherwise healthy.
    Invalid or missing counts raise rather than becoming a default success.
    """
    off_count = _require_xrun_count("live_off_xruns", live_off_xruns)
    on_count = _require_xrun_count("live_on_xruns", live_on_xruns)
    return on_count - off_count <= S1_XRUN_DELTA_MAX
