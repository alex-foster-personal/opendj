"""The browser match-score fixture stays generated from apps/shared/harmonic.py (issue #10407).

[if] the match-score fixture drifts from the Python scorer, or a hand edit passes --check [then] the Match column and server disagree, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import gen_match_fixture

pytestmark = pytest.mark.requirement("HARMONIC-15937")


def test_check_passes_on_the_committed_fixture() -> None:
    """[if] gen_match_fixture --check runs on the committed fixture [then] it exits 0, [else stop]."""
    assert gen_match_fixture.main(["--check"]) == 0


def test_check_fails_on_a_hand_edited_fixture(tmp_path: Path) -> None:
    """[if] the fixture is edited by hand [then] gen_match_fixture --check exits non-zero, [else stop]."""
    edited = tmp_path / "match-score.json"
    text = gen_match_fixture.FIXTURE_PATH.read_text(encoding="utf-8")
    edited.write_text(text.replace('"score": 0.0', '"score": 0.5', 1), encoding="utf-8")
    assert edited.read_text(encoding="utf-8") != text
    assert gen_match_fixture.main(["--check", "--fixture", str(edited)]) == 1
    edited.unlink()
    assert gen_match_fixture.main(["--check", "--fixture", str(edited)]) == 1, "a missing fixture is stale too"
