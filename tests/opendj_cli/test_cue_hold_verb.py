"""DECKUX-16904: agent parity for CUE hold-to-preview, `opendj cue_hold <deck> true|false`.

[if] the verb does not build the same bus command the deck CUE button sends, or accepts a non-boolean held [then] fail, [else stop].
"""

from __future__ import annotations

import pytest

from apps.opendj_cli.verbs import InvocationError, parse_invocation

pytestmark = [pytest.mark.requirement("DECKUX-16904")]


@pytest.mark.parametrize(("raw", "held"), [("true", True), ("false", False)])
def test_cue_hold_builds_the_bus_command(raw: str, held: bool) -> None:
    """[if] `opendj cue_hold 2 <raw>` does not build {type: cue_hold, deck: 2, held} [then] fail."""
    assert parse_invocation(["cue_hold", "2", raw]).command == {"type": "cue_hold", "deck": 2, "held": held}


def test_cue_hold_refuses_a_non_boolean_held() -> None:
    """[if] a held other than true or false reaches the bus [then] fail."""
    with pytest.raises(InvocationError, match="true or false"):
        parse_invocation(["cue_hold", "1", "maybe"])
