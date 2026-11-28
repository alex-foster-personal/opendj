"""Atomic JSON write helper for apps.vocals on-disk state.

[if] write_json_atomically is used for on-disk JSON [then] readers see a full parseable file, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.vocals.json_io import write_json_atomically

pytestmark = pytest.mark.requirement("CAT-05")


def test_write_json_atomically_round_trips(tmp_path: Path) -> None:
    """[if] write_json_atomically stores JSON [then] the file parses to the same payload, [else stop]."""
    target = tmp_path / "nested" / "entry.json"
    target.parent.mkdir(parents=True)
    payload = {"schema": 1, "n": 3, "tag": "demo"}
    write_json_atomically(target, payload, fsync=True, indent=1)
    assert json.loads(target.read_text(encoding="utf-8")) == payload
