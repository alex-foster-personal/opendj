"""OJ's conversation kept by the engine (OJ-16264): recorded as it streams, read whole, archived on New chat."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant import conversation as conv
from apps.engine_core.assistant.agent_contract import AgentIn
from tests.engine_core.test_assistant_agent import (
    AGENT,
    USER,
    Upstream,
    call_frames,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
    text_frames,
)


@pytest.mark.requirement("OJ-16264")
def test_a_turn_is_kept_whole_with_its_tool_calls_and_joined_text(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    """[if] the engine keeps only the last 30 clipped items [then] a reload or an agent loses the chat, [else stop]."""
    upstream = Upstream(script=[call_frames(("s", "status", "{}")), text_frames("All ", "good.")])
    from apps.engine_core.assistant.conversation_api import router

    with rig(tmp_path, clean_env, upstream) as r:
        r.app.include_router(router, prefix="/api/v1")
        r.run([USER])
        records = httpx.get(f"{r.engine}/api/v1/assistant/conversation").json()["records"]
    assert records[0]["kind"] == "user" and records[0]["text"] == USER["content"]
    kinds = [rec["event"]["type"] for rec in records[1:]]
    assert kinds[0] == "tier" and "tool_call" in kinds and "tool_result" in kinds and kinds[-1] == "done"
    texts = [rec["event"]["delta"] for rec in records[1:] if rec["event"]["type"] == "text"]
    assert texts == ["All good."]


@pytest.mark.requirement("OJ-16264")
def test_a_tool_call_is_on_disk_before_the_reply_ends(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the chat is written only at the end [then] an action before a reload has no record, [else stop]."""
    upstream = Upstream(script=[call_frames(("s", "status", "{}")), text_frames("Done.")])
    with rig(tmp_path, clean_env, upstream) as r:
        body = {"messages": [USER], "approved_tool_call_ids": []}
        with httpx.stream("POST", f"{r.engine}{AGENT}", json=body, timeout=60.0) as response:
            for line in response.iter_lines():
                if json.loads(line)["type"] == "tool_result":
                    break
        on_disk = [rec.get("event", {}).get("type") for rec in conv.read(tmp_path)]
    assert "tool_call" in on_disk


@pytest.mark.requirement("OJ-16264")
def test_resume_and_retry_are_told_apart_from_new_words() -> None:
    """[if] a retry is stored as a second message [then] the restored chat shows his words twice, [else stop]."""
    asked = AgentIn.model_validate({"messages": [USER], "approved_tool_call_ids": []})
    assert conv.opening(asked, [])["kind"] == "user"
    failed = [{"kind": "user", "text": USER["content"]}, {"kind": "event", "event": {"type": "error"}}]
    assert conv.opening(asked, failed) == {"kind": "retry"}
    resumed = AgentIn.model_validate(
        {
            "messages": [USER, {"role": "assistant", "content": None, "tool_calls": [{"id": "c", "name": "x"}]}],
            "approved_tool_call_ids": ["c"],
        }
    )
    assert conv.opening(resumed, failed) == {"kind": "resume", "approved": ["c"]}


@pytest.mark.requirement("OJ-16264")
def test_new_chat_archives_and_a_torn_line_is_dropped(tmp_path: Path) -> None:
    """[if] New chat deletes the old chat or a torn line breaks reading [then] his chat is lost, [else stop]."""
    conv.append(tmp_path, {"kind": "user", "text": "hi"})
    with conv.path(tmp_path).open("a") as handle:
        handle.write('{"kind": "event", "ev')
    assert [r["kind"] for r in conv.read(tmp_path)] == ["user"]
    name = conv.new_chat(tmp_path)
    assert name is not None and (tmp_path / conv.ARCHIVE_DIR / name).exists()
    assert conv.read(tmp_path) == []
