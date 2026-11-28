"""A held card never swallows his next message (OJ-16266): the held action is set aside and OJ answers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.engine_core.assistant.agent import SET_ASIDE_MESSAGE
from apps.engine_core.assistant.agent_contract import DECLINED_CODE
from tests.engine_core.test_assistant_agent import (
    Page,
    Upstream,
    _held_command,
    call_frames,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
    text_frames,
)


@pytest.mark.requirement("OJ-16266")
def test_a_new_message_sets_the_held_action_aside_and_gets_an_answer(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    """[if] a new message while a card is held hangs or runs the action [then] OJ goes silent or acts unasked, [else stop]."""
    upstream = Upstream(
        script=[call_frames(("p1", "command", json.dumps({"verb": "play 1"}))), text_frames("Sure, here it is.")]
    )
    with rig(tmp_path, clean_env, upstream) as r, Page(r.engine).open() as page:
        _held, history = _held_command(r)
        events = r.run([*history, {"role": "user", "content": "actually, what is on deck 2?"}])
    aside = next(e for e in events if e.type == "tool_result")
    assert (aside.ok, aside.error.code, aside.error.message) == (False, DECLINED_CODE, SET_ASIDE_MESSAGE)
    assert page.orders == []
    assert "".join(e.delta for e in events if e.type == "text") == "Sure, here it is."
    assert events[-1].type == "done" and events[-1].reason == "stop"
