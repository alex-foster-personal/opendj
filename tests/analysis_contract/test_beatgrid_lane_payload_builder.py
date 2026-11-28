"""One importable beatgrid lane payload builder (#15973).

[if] the builder's default payload, and one built with each documented override, is passed to the beatgrid lane validation in apps.analysis.lane_payloads [then] it is accepted with no LaneContractError, [else stop].
[if] a key from the required list in _validate_beatgrid is deleted from the builder's payload [then] the new test sees LaneContractError naming that key, [else stop].
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.analysis.lane_payloads import validate_lane_payload
from apps.analysis.lanes import LaneContractError
from tests.fixtures.beatgrid_lane_payload import BEATGRID_LANE_REQUIRED_KEYS, beatgrid_payload

_OVERRIDE_BEATS = [{"n": (i % 4) + 1, "bpm": 140.0, "t": round(i * 0.42857, 5)} for i in range(8)]

# One documented override at a time. Values are themselves contract-valid.
_DOCUMENTED_OVERRIDES: tuple[dict[str, Any], ...] = (
    {"bpm": 140.0},
    {"beats": _OVERRIDE_BEATS},
    {"first_downbeat_s": 1.25},
    {"beats_per_bar_status": "unmeasured"},
    {"static_grid_untrusted": True},
)


@pytest.mark.parametrize(
    "overrides",
    [pytest.param({}, id="default"), *[pytest.param(o, id=",".join(o)) for o in _DOCUMENTED_OVERRIDES]],
)
def test_builder_payload_is_accepted_by_beatgrid_lane_validation(
    overrides: dict[str, Any],
) -> None:
    payload = beatgrid_payload(**overrides)
    validate_lane_payload("beatgrid", payload)


@pytest.mark.parametrize("key", BEATGRID_LANE_REQUIRED_KEYS)
def test_deleting_a_required_key_is_rejected_by_name(key: str) -> None:
    payload = beatgrid_payload()
    del payload[key]
    with pytest.raises(LaneContractError, match=rf"missing required keys \[{key!r}\]"):
        validate_lane_payload("beatgrid", payload)
