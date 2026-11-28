"""OJ finds "the second chorus" as a time (wargame T09).

[if] a track has a phrase map [then] track_sections lists each section with its start time and picks the nth one asked for, [else stop].
[if] a track has no phrase analysis [then] it says so plainly, never a guessed time, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools.sections import sections_answer
from tests.autodj.fixtures import anlz_payload
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

pytestmark = pytest.mark.requirement("OJ-16277")

# DEFAULT_ARRANGEMENT at 128 bpm: intro 16, up 16, chorus 32, down 16, up 16, chorus 16, outro 16 bars; a bar is 1.875 s.
BAR_MS = 1875


def test_second_chorus_is_a_time() -> None:
    """[if] OJ asks for chorus occurrence 2 [then] the match starts at bar 97, 180 s in, [else stop]."""
    answer = sections_answer(anlz_payload("inv-1"), "chorus", 2)
    assert answer["match"] is not None
    assert answer["match"]["raw"] == "Chorus"
    assert answer["match"]["start_ms"] == 96 * BAR_MS
    assert answer["match"]["start"] == "3:00"


def test_sections_are_listed_in_order_with_times() -> None:
    """[if] the track has seven phrases [then] all seven come back in order with start times, [else stop]."""
    rows = sections_answer(anlz_payload("inv-1"))["sections"]
    assert [row["raw"] for row in rows] == ["Intro", "Up", "Chorus", "Down", "Up", "Chorus", "Outro"]
    assert [row["start_ms"] for row in rows] == [
        0,
        16 * BAR_MS,
        32 * BAR_MS,
        64 * BAR_MS,
        80 * BAR_MS,
        96 * BAR_MS,
        112 * BAR_MS,
    ]


def test_a_third_chorus_that_does_not_exist_says_so() -> None:
    """[if] OJ asks for a third chorus in a track with two [then] no match and a plain reason, [else stop]."""
    answer = sections_answer(anlz_payload("inv-1"), "chorus", 3)
    assert answer["match"] is None
    assert "2 section(s)" in answer["reason"]


def test_no_phrase_analysis_says_so() -> None:
    """[if] the track has no phrases [then] sections is empty with the reason, [else stop]."""
    payload = {**anlz_payload("inv-2"), "phrases": []}
    answer = sections_answer(payload, "chorus", 2)
    assert answer["sections"] == [] and "no phrase analysis" in answer["reason"]


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-sections")) as running:
        yield running


def test_a_deck_with_no_page_open_is_no_performance_page(rig: OjRig) -> None:
    """[if] OJ names a deck while no performance page is open [then] no_performance_page, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("track_sections", {"deck": 1, "section": "chorus"})
    assert caught.value.code == "no_performance_page"


def test_both_or_neither_of_stable_id_and_deck_is_refused(rig: OjRig) -> None:
    """[if] neither or both of stable_id and deck are given [then] invalid_arguments, [else stop]."""
    for args in ({}, {"stable_id": "x", "deck": 1}):
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("track_sections", args)
        assert caught.value.code == "invalid_arguments"
