"""``/api/v1/assistant/feedback`` and ``/api/v1/assistant/memory``: OJ's notebook over HTTP.

The same routes serve OJ's notebook tools, ``opendj oj feedback`` /
``opendj oj memory`` and the MCP tools ``assistant_feedback`` /
``assistant_memory``. Agents poll ``GET /assistant/feedback?state=new`` on a
schedule and move entries along with ``PATCH``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from apps.engine_core.assistant import notebook
from apps.webui.server.deps import get_library_data_dir

FEEDBACK_ROUTE: str = "/assistant/feedback"
MEMORY_ROUTE: str = "/assistant/memory"

router = APIRouter(tags=["assistant"])


class FeedbackIn(BaseModel):
    words: str
    context: str | None = None
    kind: str = "feature"


class FeedbackStateIn(BaseModel):
    state: str
    note: str | None = None


class MemoryIn(BaseModel):
    text: str


def _refuse(exc: notebook.NotebookError) -> HTTPException:
    code = {
        "not_found": status.HTTP_404_NOT_FOUND,
        "notebook_damaged": status.HTTP_409_CONFLICT,
        "memory_full": status.HTTP_409_CONFLICT,
    }.get(exc.code, status.HTTP_422_UNPROCESSABLE_ENTITY)
    return HTTPException(status_code=code, detail={"code": exc.code, "message": str(exc)})


@router.get(FEEDBACK_ROUTE)
def feedback_read(
    since: str | None = None,
    state: str | None = None,
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    """Feedback entries logged or moved at or after ``since`` (ISO UTC), optionally in one state."""
    try:
        return {"entries": notebook.feedback_list(data_dir, since=since, state=state)}
    except notebook.NotebookError as exc:
        raise _refuse(exc) from exc


@router.post(FEEDBACK_ROUTE, status_code=status.HTTP_201_CREATED)
def feedback_write(payload: FeedbackIn, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    try:
        return notebook.feedback_add(data_dir, words=payload.words, context=payload.context, kind=payload.kind)
    except notebook.NotebookError as exc:
        raise _refuse(exc) from exc


@router.patch(FEEDBACK_ROUTE + "/{entry_id}")
def feedback_move(
    entry_id: int,
    payload: FeedbackStateIn,
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    try:
        return notebook.feedback_set_state(data_dir, entry_id, state=payload.state, note=payload.note)
    except notebook.NotebookError as exc:
        raise _refuse(exc) from exc


@router.get(MEMORY_ROUTE)
def memory_read(data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    try:
        return {"notes": notebook.memory_list(data_dir)}
    except notebook.NotebookError as exc:
        raise _refuse(exc) from exc


@router.post(MEMORY_ROUTE, status_code=status.HTTP_201_CREATED)
def memory_write(payload: MemoryIn, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    try:
        return notebook.memory_add(data_dir, text=payload.text)
    except notebook.NotebookError as exc:
        raise _refuse(exc) from exc


@router.delete(MEMORY_ROUTE + "/{note_id}")
def memory_drop(note_id: int, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    try:
        return notebook.memory_forget(data_dir, note_id)
    except notebook.NotebookError as exc:
        raise _refuse(exc) from exc


__all__ = ["FEEDBACK_ROUTE", "MEMORY_ROUTE", "router"]
