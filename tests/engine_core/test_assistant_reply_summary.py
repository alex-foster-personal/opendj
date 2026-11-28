"""A long OJ reply gets a one or two line summary; a short one is left alone (OJ backlog B9).

[if] a long reply has no summary or a short one gets one [then] the thread is cluttered or noisy, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.engine_core.assistant import agent
from tests.engine_core.test_assistant_agent import (
    USER,
    Page,
    Upstream,
    _types,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
    text_frames,
)

pytestmark = pytest.mark.requirement("OJ-16270")

LONG = "Here is the plan for your set. " * 40  # about 1,240 characters


def test_a_long_reply_ends_with_its_summary_before_done(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a long final reply has no summary event [then] the panel cannot fold it, [else stop]."""
    assert len(LONG) >= agent.SUMMARY_MIN_CHARS
    upstream = Upstream(script=[text_frames(LONG), text_frames("A 60 minute plan, opening on the vocal.")])
    with rig(tmp_path, clean_env, upstream) as r, Page(r.engine, playing=False).open():
        events = r.run([USER])
    assert _types(events)[-2:] == ["summary", "done"]
    assert events[-2].text == "A 60 minute plan, opening on the vocal."
    summary_call = upstream.seen[-1]
    assert summary_call["messages"][0]["content"] == agent.SUMMARY_PROMPT
    assert "tools" not in summary_call, "the summary call offers no tools, so it cannot act"


def test_a_short_reply_is_left_alone(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a short reply is summarised [then] every answer costs two model calls, [else stop]."""
    upstream = Upstream(script=[text_frames("Deck 1 is playing.")])
    with rig(tmp_path, clean_env, upstream) as r, Page(r.engine, playing=False).open():
        events = r.run([USER])
    assert "summary" not in _types(events)
    assert len(upstream.seen) == 1
