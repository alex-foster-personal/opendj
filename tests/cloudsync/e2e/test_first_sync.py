"""Real-process first-sync acceptance matrix for issue #11307.

[if] a fresh spoke syncs [then] fleet digests match, [else stop].
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.cloudsync.e2e.harness import (
    Fleet,
    assert_digest_match,
    fleet_fixture,
    live_tracks,
    negative_digest_control,
    round_robin,
    seed_track,
    sync,
)

pytestmark = [
    pytest.mark.requirement("CLOUDSYNC-16738"),
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("CLOUDSYNC_DOCKER_E2E") != "1",
        reason="real-process CloudSync lane is opt-in",
    ),
]


@pytest.fixture
def fleet(tmp_path: Path) -> Iterator[Fleet]:
    yield from fleet_fixture(tmp_path)


def test_fresh_spoke_into_empty_hub(fleet: Fleet) -> None:
    """[if] a fresh spoke syncs into an empty hub [then] rows and digests match, [else stop]."""
    assert live_tracks(fleet.hub_dir) == {}
    assert live_tracks(fleet.spoke_dirs["b"]) == {}
    seed_track(
        fleet.spoke_dirs["a"],
        "fresh-song",
        title="fresh",
        content_hash="sha256:" + "1" * 64,
    )
    round_robin(fleet)
    expected = {
        "fresh-song": {
            "title": "fresh",
            "isrc": None,
            "content_hash": "sha256:" + "1" * 64,
            "audio_hash": None,
        }
    }
    for data_dir in (fleet.hub_dir, *fleet.spoke_dirs.values()):
        assert live_tracks(data_dir) == expected
    assert_digest_match(fleet)
    negative_digest_control(fleet)


def test_fresh_spoke_into_populated_hub(fleet: Fleet) -> None:
    """[if] a fresh spoke meets a populated hub [then] it pulls and converges, [else stop]."""
    seed_track(
        fleet.spoke_dirs["a"],
        "populated-song",
        title="populated",
        content_hash="sha256:" + "2" * 64,
    )
    # This is the population pass. B remains untouched until it is the fresh spoke.
    sync(fleet, "a")
    assert live_tracks(fleet.hub_dir)
    assert live_tracks(fleet.spoke_dirs["b"]) == {}
    sync(fleet, "b")
    sync(fleet, "a")
    expected = {
        "populated-song": {
            "title": "populated",
            "isrc": None,
            "content_hash": "sha256:" + "2" * 64,
            "audio_hash": None,
        }
    }
    for data_dir in (fleet.hub_dir, *fleet.spoke_dirs.values()):
        assert live_tracks(data_dir) == expected
    assert_digest_match(fleet)
    negative_digest_control(fleet)
