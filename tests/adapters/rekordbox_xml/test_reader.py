"""rekordbox XML exports read into an OpenDjLibrary (DJIMPORT-06).

[if] a DJ_PLAYLISTS export is read [then] its tracks, cues, grid and playlists come back intact, [else stop].
Every track here is invented.

Sibling modules hold the tests; this file is the public import surface (issue #11019, parent #1390).

Split across ``reader_test_support.py``, ``test_reader_tracks.py``, and ``test_reader_playlists.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest_plugins = ["tests.adapters.rekordbox_xml.reader_test_support"]

from tests.adapters.rekordbox_xml.reader_test_support import (  # noqa: F401
    XML,
    _one_track,
    _playlists,
    parsed,
)

pytestmark = pytest.mark.requirement("DJIMPORT-06")

__all__ = ["XML", "_one_track", "_playlists", "parsed"]


def test_sibling_modules_hold_the_reader_contract_tests() -> None:
    """[if] CI still targets test_reader.py [then] the split siblings exist beside it, [else stop]."""
    root = Path(__file__).resolve().parent
    for name in ("test_reader_tracks.py", "test_reader_playlists.py", "reader_test_support.py"):
        assert (root / name).is_file(), name
