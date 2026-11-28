"""B2BBOOTH-16134f: the owner's shared-booth walk on two real hosts, as a test for the two-host lane.

the maintainer, Wed 18 Nov 2026: "two linked sessions having four shared channels/decks and the config and
track is sent to the partner during playback ... Both have their own CUE headphone sound ... tracks
coming through from the other DJ go purple". ``tests/webui/b2b_two_host_walk.py`` walks it end to
end (steps a to g, see its docstring) on two hosts reached over ssh; this test runs it when the
two-host lane names them, and is UNAVAILABLE (not a pass) anywhere else, per-PR CI included.

    ODJ_B2B_TWO_HOST="--a-ssh megamac --a-repo ... --b-ssh nucbox-wsl ..." \\
        uv run pytest tests/webui/test_b2b_two_host_walk.py -s

- [if] the walk exits non-zero (any step failed) [then] fail and name walk.json, [else stop]
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest

from tests.webui import b2b_two_host_walk

pytestmark = [
    pytest.mark.requirement("B2BBOOTH-16134f"),
    pytest.mark.skipif(
        not os.environ.get("ODJ_B2B_TWO_HOST"),
        reason="UNAVAILABLE: ODJ_B2B_TWO_HOST names no two hosts (the two-host lane sets it). Not a pass.",
    ),
]


def test_the_shared_booth_walk_passes_on_two_hosts(tmp_path: Path) -> None:
    out = tmp_path / "walk"
    code = b2b_two_host_walk.main(["--out", str(out), *shlex.split(os.environ["ODJ_B2B_TWO_HOST"])])
    assert code == 0, f"the two-host walk failed; see {out / 'walk.json'}"
