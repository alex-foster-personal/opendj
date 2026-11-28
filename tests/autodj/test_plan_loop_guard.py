"""#13014 (AUTODJ-14701): live plan validation's engaged-loop guard is deck-specific.

[if] only one deck has an engaged loop [then] the refusal names that deck only, [else stop].
"""

from __future__ import annotations

import pytest

from apps.autodj.plan import parse_plan, validate_plan
from tests.autodj.test_plan_propose_compile import IN, OUT, _live, _plan


@pytest.mark.requirement("AUTODJ-14701")
def test_only_outgoing_loop_does_not_trigger_incoming_loop_refusal() -> None:
    """[if] only the outgoing deck has an engaged loop [then] validation refuses deck 1 only, not deck 2, [else stop]."""
    looped = _live()
    looped["decks"]["1"]["loop_engaged"] = True
    errors = validate_plan(parse_plan(_plan()), OUT, IN, live=looped).errors
    assert any("deck 1" in error and "engaged loop" in error for error in errors)
    assert not any("deck 2" in error and "engaged loop" in error for error in errors)


@pytest.mark.requirement("AUTODJ-14701")
def test_incoming_loop_refusal_names_the_incoming_deck() -> None:
    """[if] the incoming deck has loop_engaged [then] the refusal names deck 2, [else stop]."""
    looped = _live()
    looped["decks"]["2"]["loop_engaged"] = True
    errors = validate_plan(parse_plan(_plan()), OUT, IN, live=looped).errors
    assert any(error.startswith("deck 2 has an engaged loop") for error in errors)
    assert not any("deck 1" in error and "engaged loop" in error for error in errors)


@pytest.mark.requirement("AUTODJ-14701")
def test_validation_unchanged_when_neither_deck_has_an_engaged_loop() -> None:
    """[if] neither deck has an engaged loop [then] the default live plan still validates clean, [else stop]."""
    assert validate_plan(parse_plan(_plan()), OUT, IN, live=_live()).errors == []
