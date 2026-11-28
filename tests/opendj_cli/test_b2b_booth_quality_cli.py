"""``opendj b2b_booth quality|quality-clear`` (B2BBOOTH-98 agent parity for the quality route).

[if] quality does not GET /booth/quality, or quality-clear does not DELETE it [then] fail
[if] either verb takes extra arguments instead of a usage error [then] fail, [else stop].
"""

from __future__ import annotations

import pytest

from apps.opendj_cli import b2b_booth_cli

pytestmark = [pytest.mark.requirement("B2BBOOTH-98")]


@pytest.mark.parametrize(
    ("rest", "expected"),
    [
        (["quality"], ("GET", "/api/v1/b2b/booth/quality", None)),
        (["quality-clear"], ("DELETE", "/api/v1/b2b/booth/quality", None)),
    ],
)
def test_quality_verbs_map_to_the_quality_route(rest: list[str], expected: tuple) -> None:
    assert b2b_booth_cli.request_for(rest) == expected


@pytest.mark.parametrize("rest", [["quality", "now"], ["quality-clear", "all"]])
def test_quality_verbs_take_no_arguments(rest: list[str]) -> None:
    with pytest.raises(b2b_booth_cli.BoothUsage):
        b2b_booth_cli.request_for(rest)
