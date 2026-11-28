"""OJ's notebook (OJ-16253): a feedback log of record agents poll, and a per-machine memory OJ reads every chat.

Real engine on loopback, real files in a temp data dir, no model.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant import notebook as nb
from apps.engine_core.assistant.agent import NOTEBOOK_PROMPT, system_prompt
from apps.engine_core.assistant.api import ALL_TOOLS
from tests.engine_core.test_assistant_agent import (
    USER,
    Upstream,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
    text_frames,
)

WORDS = "OJ's panel should be resizable and dock beside the decks"


@pytest.mark.requirement("OJ-16253")
def test_feedback_is_stored_verbatim_and_moves_through_states(tmp_path: Path) -> None:
    """[if] his words are paraphrased or an entry cannot be marked built [then] the log is not a feed of record, [else stop]."""
    entry = nb.feedback_add(tmp_path, words=WORDS, context="talking about the panel", kind="feature")
    assert (entry["id"], entry["words"], entry["state"]) == (1, WORDS, "new")
    assert nb.feedback_list(tmp_path, state="new") == [entry]
    moved = nb.feedback_set_state(tmp_path, 1, state="filed", note="PR 99999")
    assert (moved["state"], moved["note"]) == ("filed", "PR 99999")
    assert nb.feedback_list(tmp_path, state="new") == []
    assert nb.feedback_list(tmp_path, since=moved["updated_at"]) == [moved]
    assert json.loads((tmp_path / nb.FEEDBACK_FILENAME).read_text())[0]["words"] == WORDS
    with pytest.raises(nb.NotebookError):
        nb.feedback_set_state(tmp_path, 1, state="done")


@pytest.mark.requirement("OJ-16253")
def test_a_damaged_file_is_refused_never_overwritten(tmp_path: Path) -> None:
    """[if] a damaged log is silently replaced [then] his past feedback is lost, [else stop]."""
    (tmp_path / nb.FEEDBACK_FILENAME).write_text('{"not": "a list"}')
    with pytest.raises(nb.NotebookError):
        nb.feedback_add(tmp_path, words=WORDS, context=None, kind="feature")
    assert (tmp_path / nb.FEEDBACK_FILENAME).read_text() == '{"not": "a list"}'


@pytest.mark.requirement("OJ-16253")
def test_memory_rides_the_system_prompt_with_the_notebook_rule() -> None:
    """[if] memory is stored but never read [then] OJ forgets him every chat, [else stop]."""
    memory = nb.memory_prompt([{"id": 1, "text": "Likes vocal sets\\nbuilt 123 to 129 BPM"}])
    prompt = system_prompt([], ALL_TOOLS, memory)
    assert NOTEBOOK_PROMPT in prompt and "- Likes vocal sets" in prompt
    assert nb.memory_prompt([]) == ""


@pytest.mark.requirement("OJ-16253")
def test_routes_tools_and_the_next_chat_see_the_same_notebook(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] agents and OJ read different stores [then] logged feedback never reaches the team, [else stop]."""
    from apps.engine_core.assistant.notebook_api import router as notebook_router

    upstream = Upstream(script=[text_frames("Hi.")])
    with rig(tmp_path, clean_env, upstream) as r:
        r.app.include_router(notebook_router, prefix="/api/v1")
        base = f"{r.engine}/api/v1/assistant"
        made = httpx.post(f"{base}/feedback", json={"words": WORDS, "kind": "feature"})
        assert made.status_code == 201
        assert httpx.get(f"{base}/feedback", params={"state": "new"}).json()["entries"][0]["words"] == WORDS
        moved = httpx.patch(f"{base}/feedback/1", json={"state": "built", "note": "PR 1"}).json()
        assert moved["state"] == "built"
        assert httpx.patch(f"{base}/feedback/1", json={"state": "nope"}).status_code == 422
        assert httpx.post(f"{base}/memory", json={"text": "Keep Auto DJ on when I play a set"}).status_code == 201
        r.run([USER])
        assert "Keep Auto DJ on when I play a set" in upstream.seen[0]["messages"][0]["content"]
        assert httpx.delete(f"{base}/memory/1").json()["id"] == 1
        assert httpx.get(f"{base}/memory").json() == {"notes": []}


@pytest.mark.requirement("OJ-16253")
def test_notebook_tools_never_wait_for_approval() -> None:
    """[if] logging his words asks for approval [then] OJ keeps saying noted without noting, [else stop]."""
    names = {spec.name: spec for spec in ALL_TOOLS}
    for name in ("feedback_log", "feedback_list", "memory_add", "memory_list", "memory_forget"):
        assert names[name].gate == "read"
