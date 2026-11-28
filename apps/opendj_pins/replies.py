"""Reply thread helpers for comment pins."""

from __future__ import annotations

from typing import Any, Literal

from apps.opendj_pins.ids import new_short_hex_id

ReplyAuthor = Literal["operator", "agent"]


def _blank_text(value: object) -> bool:
    return not isinstance(value, str) or value.strip() == ""


def reply_document(
    *,
    author: ReplyAuthor,
    text: str,
    created_at: str,
    agent_kind: str | None,
) -> dict[str, Any]:
    return {
        "id": new_short_hex_id(),
        "author": author,
        "text": text,
        "created_at": created_at,
        "agent_kind": agent_kind,
    }


def seed_replies_from_agent_note(item: dict[str, Any], now: str) -> None:
    replies = item.get("replies")
    if isinstance(replies, list) and replies:
        return
    agent_note = item.get("agent_note")
    if not isinstance(agent_note, str) or agent_note.strip() == "":
        return
    created_at = item.get("updated_at") or item.get("created_at") or now
    item["replies"] = [
        reply_document(
            author="agent",
            text=agent_note,
            created_at=created_at,
            agent_kind=item.get("agent_kind"),
        )
    ]


def append_agent_note_to_replies(item: dict[str, Any], note: str, now: str) -> None:
    if _blank_text(note):
        return
    seed_replies_from_agent_note(item, now)
    replies = item.setdefault("replies", [])
    last_agent_text: str | None = None
    for reply in reversed(replies):
        if reply.get("author") == "agent":
            last_agent_text = reply.get("text")
            break
    if last_agent_text == note:
        return
    replies.append(
        reply_document(
            author="agent",
            text=note,
            created_at=now,
            agent_kind=item.get("agent_kind"),
        )
    )
