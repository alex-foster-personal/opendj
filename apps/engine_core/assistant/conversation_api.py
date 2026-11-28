"""``/api/v1/assistant/conversation``: the whole OJ chat as the engine kept it, and New chat."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from apps.engine_core.assistant import conversation
from apps.webui.server.deps import get_library_data_dir

CONVERSATION_ROUTE: str = "/assistant/conversation"

router = APIRouter(tags=["assistant"])


@router.get(CONVERSATION_ROUTE)
def conversation_read(data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """Every record of the current chat, unclipped: what started each request, then each event in order."""
    return {"records": conversation.read(data_dir)}


@router.delete(CONVERSATION_ROUTE)
def conversation_new(data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """New chat: the current one is archived, not deleted."""
    return {"archived": conversation.new_chat(data_dir)}


__all__ = ["CONVERSATION_ROUTE", "router"]
