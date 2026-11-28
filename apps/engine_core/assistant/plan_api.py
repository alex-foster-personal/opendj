"""``/api/v1/assistant/plan``: the plan OJ keeps, for the panel's checklist, the duty, the CLI and MCP."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from apps.engine_core.assistant import plan as pl
from apps.webui.server.deps import get_library_data_dir

PLAN_ROUTE: str = "/assistant/plan"

router = APIRouter(tags=["assistant"])


class PlanIn(BaseModel):
    title: str | None = None
    steps: list[dict[str, Any]]


class TickIn(BaseModel):
    state: str
    note: str | None = None


def _refuse(exc: pl.PlanError) -> HTTPException:
    code = {"not_found": status.HTTP_404_NOT_FOUND, "plan_damaged": status.HTTP_409_CONFLICT}.get(
        exc.code, status.HTTP_422_UNPROCESSABLE_ENTITY
    )
    return HTTPException(status_code=code, detail={"code": exc.code, "message": str(exc)})


@router.get(PLAN_ROUTE)
def plan_read(data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    try:
        return pl.read_plan(data_dir)
    except pl.PlanError as exc:
        raise _refuse(exc) from exc


@router.put(PLAN_ROUTE)
def plan_replace(payload: PlanIn, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    try:
        return pl.write_plan(data_dir, payload.title, payload.steps)
    except pl.PlanError as exc:
        raise _refuse(exc) from exc


@router.patch(PLAN_ROUTE + "/steps/{step_id}")
def plan_tick(
    step_id: int,
    payload: TickIn,
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    try:
        return pl.tick(data_dir, step_id, payload.state, payload.note)
    except pl.PlanError as exc:
        raise _refuse(exc) from exc


@router.delete(PLAN_ROUTE)
def plan_clear(data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    return pl.clear(data_dir)


__all__ = ["PLAN_ROUTE", "router"]
