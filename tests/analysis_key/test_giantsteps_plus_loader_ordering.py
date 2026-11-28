"""Ordering contract for GiantSteps+ key-segment rows (issue #13200).

[if] GiantSteps+ segment arrays are already chronological [then] loader rows keep source order, [else stop].

The loader's documented ordering is source order, and source order must already be
chronological: rows come back exactly as written when start times strictly increase,
and any unordered or tied source is refused with a named ``ValueError`` rather than
silently re-sorted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.analysis_key.giantsteps_plus_loader import (
    KeySegment,
    load_segments,
    load_verified_manifest_tracks,
)

pytestmark = pytest.mark.requirement("NATIVE-14212")


def _payload(keys: list[str], starts: list[float], ends: list[float]) -> dict[str, object]:
    """Build a dataset-shaped annotation from parallel arrays."""
    return {"key": keys, "start_times": starts, "end_times": ends}


def test_monotonic_payload_preserves_parallel_key_order() -> None:
    """[if] source rows are already chronological [then] keys stay in parallel order, [else stop]."""
    rows = load_segments(_payload(["C major", "A minor", "G major"], [0, 40, 80], [40, 80, 120]))
    assert rows == (
        KeySegment(start_s=0.0, end_s=40.0, key="C major"),
        KeySegment(start_s=40.0, end_s=80.0, key="A minor"),
        KeySegment(start_s=80.0, end_s=120.0, key="G major"),
    )


def test_unordered_rows_are_refused_not_resorted() -> None:
    """[if] starts are shuffled out of contiguous order [then] load refuses without sorting, [else stop]."""
    with pytest.raises(ValueError, match="adjacent segments must be contiguous"):
        load_segments(_payload(["A", "C", "B"], [0, 45, 20], [20, 90, 45]))


def test_unordered_manifest_fixture_is_refused(tmp_path: Path) -> None:
    """[if] a manifest fixture row has decreasing starts [then] it is refused, [else stop]."""
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "fixtures": [
                    {
                        "id": "fixture-unordered",
                        "key_sequence": ["F major", "D minor"],
                        "start_times_s": [20, 0],
                        "end_times_s": [40, 20],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="strictly increasing"):
        load_verified_manifest_tracks(manifest_path)


@pytest.mark.parametrize(
    ("starts", "ends"),
    [
        ([0, 0], [30, 30]),
        ([0, 0], [10, 30]),
        ([0, 30, 30], [30, 60, 90]),
    ],
    ids=["identical-intervals", "same-start-different-end", "tie-after-first-row"],
)
def test_same_start_timestamp_is_refused_as_ambiguous(starts: list[float], ends: list[float]) -> None:
    """[if] two rows share a start timestamp [then] load refuses as ambiguous, [else stop]."""
    keys = [f"key-{index}" for index in range(len(starts))]

    with pytest.raises(ValueError, match="start_times must be strictly increasing"):
        load_segments(_payload(keys, starts, ends))
