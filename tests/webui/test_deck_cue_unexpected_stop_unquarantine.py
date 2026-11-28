"""Issue #11672: unquarantine the #8530 deck-cue unexpected-stop real-engine cases (PR #15077)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "apps/webui/frontend"
CUE_UNIT = FRONTEND / "tests/unit/deck-cue-unexpected-stop.test.mjs"


@pytest.mark.requirement("AUDIOLIVE-15077")
def test_deck_cue_unexpected_stop_has_no_8530_quarantine_skip() -> None:
    """[if] deck-cue-unexpected-stop.test.mjs still carries a #8530 quarantine skip [then] fail, [else stop].

    The unquarantined cases themselves run in the frontend unit job, which has node_modules.
    """
    text = CUE_UNIT.read_text(encoding="utf-8")
    assert not re.search(r"skip:\s*['\"].*#8530", text), (
        "deck-cue-unexpected-stop.test.mjs must not carry a #8530 quarantine skip"
    )
