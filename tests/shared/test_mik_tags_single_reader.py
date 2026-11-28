"""One Mixed In Key GEOB reader (issue #8744).

[if] a second module decodes MIK GEOB payloads itself instead of calling apps.shared.mik_tags.mik_geob_json
[then] fail, [else stop].
[if] the shared reader accepts a non-mixedinkey or non-JSON frame [then] fail, [else stop].
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

from apps.analysis_beatgrid.mik_grid import parse_mik_beatgrid
from apps.shared.mik_tags import mik_geob_json, values_from_geob

REPO = Path(__file__).resolve().parents[2]
READER = "apps/shared/mik_tags.py"
CALLERS = ("apps/analysis_beatgrid/mik_grid.py", "apps/webui/server/rb_vendor_pkg/grid_phase_overlay.py")
_DECODE = re.compile(r"\bb64decode\b")


def _frame(description: str, body: object) -> tuple[str, str, str, bytes]:
    return ("application/octet-stream", "", description, base64.b64encode(json.dumps(body).encode()))


def test_only_the_shared_reader_decodes_geob_payloads() -> None:
    """[if] a caller decodes base64 GEOB payloads itself [then] fail."""
    assert _DECODE.search((REPO / READER).read_text(encoding="utf-8"))
    for caller in CALLERS:
        assert not _DECODE.search((REPO / caller).read_text(encoding="utf-8")), f"{caller} parses GEOB itself"
    assert "mik_geob_json" in (REPO / CALLERS[0]).read_text(encoding="utf-8")
    assert "read_mik_beatgrid" in (REPO / CALLERS[1]).read_text(encoding="utf-8")


def test_both_readers_agree_on_one_frame_set() -> None:
    """[if] the key/tempo reader and the grid reader disagree on the same frames [then] fail."""
    beats = [0.5 + i * 60 / 124 for i in range(32)]
    frames = [
        _frame("Key", {"key": "9A", "source": "mixedinkey"}),
        _frame("BeatGrid", {"tempo": 124.0, "beats": beats, "source": "mixedinkey"}),
    ]
    grid = parse_mik_beatgrid(frames)
    assert grid is not None and grid.tempo == 124.0
    assert values_from_geob(frames).bpm == grid.tempo
    assert values_from_geob(frames).key == "9A"


def test_foreign_or_broken_frames_are_none() -> None:
    """[if] a non-mixedinkey, non-object or non-base64 frame reads as MIK [then] fail."""
    assert mik_geob_json([_frame("BeatGrid", {"tempo": 124.0, "source": "other"})], "BeatGrid") is None
    assert mik_geob_json([_frame("BeatGrid", [1, 2])], "BeatGrid") is None
    assert mik_geob_json([("", "", "BeatGrid", b"not base64 json")], "BeatGrid") is None
    assert mik_geob_json([], "Key") is None
    assert values_from_geob([_frame("Key", {"key": "13C", "source": "mixedinkey"})]).key is None
