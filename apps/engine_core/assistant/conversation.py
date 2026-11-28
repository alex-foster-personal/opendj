"""OJ's conversation, kept by the engine: it survives a window reload or an app restart, and agents read all of it.

Every ``/agent`` request appends to ``<data dir>/oj-conversation.jsonl`` as
it streams, one JSON record per line: first what started it (``user`` with
his words, ``resume`` after he answered held cards, or ``retry``), then each
event the panel received, in order, as it is sent (text deltas are joined
into one ``text`` event at the next other event). A tool call that ran just
before a reload is therefore on disk. The panel rebuilds its session from
these records with the same reducer it folds live events with. New chat
moves the file to ``oj-conversations/<time>.jsonl``.

Mimicked: Claude Code's session transcript (an append-only JSONL file per
session, written as events happen, resumed by replaying it).
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from apps.engine_core.assistant.agent_contract import AgentIn

FILENAME: str = "oj-conversation.jsonl"
ARCHIVE_DIR: str = "oj-conversations"


def path(data_dir: Path | str) -> Path:
    return Path(data_dir) / FILENAME


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def append(data_dir: Path | str, record: dict[str, Any]) -> None:
    target = path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": _now(), **record}, ensure_ascii=False) + "\n")


def read(data_dir: Path | str) -> list[dict[str, Any]]:
    """Every record of the current chat; a torn last line (a crash mid-write) is dropped, never fatal."""
    target = path(data_dir)
    if not target.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def new_chat(data_dir: Path | str) -> str | None:
    """Start a new chat: the current one moves to the archive folder; answers its archived name."""
    target = path(data_dir)
    if not target.exists():
        return None
    archive = Path(data_dir) / ARCHIVE_DIR
    archive.mkdir(parents=True, exist_ok=True)
    name = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + ".jsonl"
    target.rename(archive / name)
    return name


def opening(payload: AgentIn, earlier: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """What this request is: his new words, a resume after held cards, or a retry of a failed turn."""
    last = payload.messages[-1] if payload.messages else None
    if last is None or last.role != "user":
        return {"kind": "resume", "approved": list(payload.approved_tool_call_ids)}
    users = [r for r in earlier if r.get("kind") == "user"]
    tail = earlier[-1] if earlier else None
    failed = tail is not None and tail.get("kind") == "event" and tail["event"].get("type") == "error"
    if users and users[-1].get("text") == last.content and failed:
        return {"kind": "retry"}
    return {"kind": "user", "text": last.content or ""}


async def recorded(stream: AsyncIterator[bytes], data_dir: Path | str, payload: AgentIn) -> AsyncIterator[bytes]:
    """Pass the NDJSON stream through unchanged, appending each event as it goes out."""
    append(data_dir, opening(payload, read(data_dir)))
    text: list[str] = []
    try:
        async for line in stream:
            yield line
            event = json.loads(line)
            if event.get("type") == "text":
                text.append(event["delta"])
                continue
            if text:
                append(data_dir, {"kind": "event", "event": {"type": "text", "delta": "".join(text)}})
                text = []
            append(data_dir, {"kind": "event", "event": event})
    finally:
        if text:
            append(data_dir, {"kind": "event", "event": {"type": "text", "delta": "".join(text)}})


__all__ = ["append", "new_chat", "opening", "read", "recorded"]
