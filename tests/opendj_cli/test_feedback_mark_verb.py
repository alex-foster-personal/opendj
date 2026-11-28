"""The ``feedback_mark`` verb's contract: three votes, a refusal before dispatch, a listed hint.

[if] feedback_mark takes a vote outside bad|good|great, drops a good one, or leaves the verb list [then] an agent cannot mark a vote it can read back, [else stop].
"""

from __future__ import annotations

import pytest

from apps.opendj_cli.helptext import print_verbs
from apps.opendj_cli.verbs import InvocationError, parse_invocation

pytestmark = pytest.mark.requirement("AGENT-03")


@pytest.mark.parametrize("vote", ["bad", "good", "great"])
def test_each_allowed_vote_builds_exactly_one_feedback_mark_command(vote: str) -> None:
    """[if] parse_invocation(["feedback_mark", v]) runs for bad, good or great [then] the command is exactly {"type": "feedback_mark", "vote": v}, [else stop]."""
    assert parse_invocation(["feedback_mark", vote]).command == {"type": "feedback_mark", "vote": vote}


def test_an_unknown_vote_is_refused_naming_the_votes() -> None:
    """[if] feedback_mark gets the vote "meh" [then] InvocationError names bad, good and great and no command is built, [else stop]."""
    built = None
    with pytest.raises(InvocationError) as refused:
        built = parse_invocation(["feedback_mark", "meh"])
    assert built is None
    message = str(refused.value)
    for vote in ("bad", "good", "great"):
        assert vote in message, message


def test_a_missing_vote_is_refused_before_any_command() -> None:
    """[if] feedback_mark gets no vote [then] InvocationError names the missing vote argument and no command is built, [else stop]."""
    built = None
    with pytest.raises(InvocationError, match="<vote>"):
        built = parse_invocation(["feedback_mark"])
    assert built is None


def test_the_verb_list_carries_feedback_mark_with_its_vote_hint(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the opendj --list-verbs table is built [then] it has a feedback_mark row with the bad|good|great hint, [else stop]."""
    print_verbs(False)
    rows = [line for line in capsys.readouterr().out.splitlines() if line.startswith("feedback_mark ")]
    assert len(rows) == 1, rows
    assert "bad|good|great" in rows[0]
