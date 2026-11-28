"""Importable beatgrid lane payload builder for tests.

Moved out of ``tests/analysis_contract/conftest.py`` so helpers outside
that directory can build a contract-valid payload without hand-copying
keys. ``beatgrid_payload`` in the contract conftest is a re-export.

Keyword overrides: ``bpm``, ``beats``, ``first_downbeat_s``,
``beats_per_bar_status``, ``static_grid_untrusted``. ``tempo_changes``
and ``grid_span_s`` stay for existing contract-test callers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# ``own_record``'s duration_s is 300.0. The default grid ends EXACTLY
# there -- not past it -- because ``beats_within_duration`` now refuses
# a grid that outlives the record. Ending exactly on the boundary,
# rather than short of it, keeps a tempo change legally placeable at
# the boundary itself (``at_s == duration_s``).
_FIXTURE_GRID_SPAN_S = 300.0

BEATGRID_LANE_REQUIRED_KEYS: tuple[str, ...] = (
    "beats",
    "beats_per_bar",
    "beats_per_bar_status",
    "bpm",
    "bpm_confidence",
    "octave_reason",
    "first_downbeat_s",
    "tempo_changes",
    "static_grid_untrusted",
)


def _default_beats(bpm: float, grid_span_s: float) -> list[dict[str, Any]]:
    """A 1-2-3-4 cadence spanning ``[0, grid_span_s]``.

    The next-to-last beat falls out of the regular ``interval`` cadence;
    the LAST beat is then pinned to exactly ``grid_span_s`` regardless of
    where that cadence lands, so the grid never exceeds it (whatever
    ``bpm`` is) and a caller can still place a marker on the boundary
    itself. Pass a ``grid_span_s`` past ``own_record``'s 300.0 to build a
    grid that deliberately outlives the record, for a test of
    ``beats_within_duration`` itself.
    """
    interval = 60.0 / bpm
    beats: list[dict[str, Any]] = []
    n = 1
    i = 0
    while i * interval < grid_span_s:
        beats.append({"t": round(i * interval, 3), "n": n, "bpm": bpm})
        n = 1 if n == 4 else n + 1
        i += 1
    if beats[-1]["t"] < grid_span_s:
        # Rounding the regular cadence to 3 decimals can itself land
        # exactly on grid_span_s (e.g. 299.9996 rounds to 300.0); only
        # append the boundary beat when that has not already happened,
        # or the two would tie and fail the strictly-increasing check.
        beats.append({"t": grid_span_s, "n": n, "bpm": bpm})
    return beats


def _tempo_change_markers(
    beats: Sequence[Mapping[str, Any]],
    tempo_changes: int,
    bpm: float,
) -> list[dict[str, Any]]:
    # A tempo change is only ever a real one when it sits AT a beat
    # (P2, PR #1562): the producer, apps.analysis_beatgrid.tempo_change
    # .detect_tempo_changes, emits every marker at ``beats[split]``.
    # Spreading ``tempo_changes`` interior beats evenly across the grid
    # (never the first or last -- the boundary tests exercise those
    # directly) keeps this fixture a payload the contract actually
    # accepts.
    marker_indices = [round((i + 1) * (len(beats) - 1) / (tempo_changes + 1)) for i in range(tempo_changes)]
    return [
        {
            "at_s": beats[idx]["t"],
            "bpm_before": bpm,
            "bpm_after": bpm * 1.03,
            "confidence": 0.8,
        }
        for idx in marker_indices
    ]


def beatgrid_payload(
    bpm: float = 128.0,
    tempo_changes: int | Sequence[Mapping[str, Any]] = 0,
    grid_span_s: float = _FIXTURE_GRID_SPAN_S,
    *,
    beats: list[dict[str, Any]] | None = None,
    first_downbeat_s: float | None = None,
    beats_per_bar_status: str = "measured",
    static_grid_untrusted: bool | None = None,
) -> dict[str, Any]:
    """A beatgrid payload accepted by ``validate_lane_payload("beatgrid", ...)``.

    ``beats``, ``first_downbeat_s``, ``beats_per_bar_status`` and
    ``static_grid_untrusted`` override the generated defaults when given.
    An ``int`` ``tempo_changes`` still means "spread that many markers";
    a sequence is used as the ``tempo_changes`` list as-is.
    """
    built_beats = _default_beats(bpm, grid_span_s) if beats is None else beats
    if isinstance(tempo_changes, int):
        changes: list[dict[str, Any]] = _tempo_change_markers(built_beats, tempo_changes, bpm)
        untrusted_default = tempo_changes > 0
    else:
        changes = list(tempo_changes)
        untrusted_default = len(changes) > 0
    return {
        "beats": built_beats,
        "beats_per_bar": 4,
        "beats_per_bar_status": beats_per_bar_status,
        "bpm": bpm,
        "bpm_confidence": 0.93,
        "octave_reason": "beat interval admits only one octave in 60..200",
        "first_downbeat_s": 0.0 if first_downbeat_s is None else first_downbeat_s,
        "tempo_changes": changes,
        "static_grid_untrusted": (untrusted_default if static_grid_untrusted is None else static_grid_untrusted),
    }
