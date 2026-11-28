"""``/api/v1/assistant/skills``: OJ's skills over HTTP.

The same routes serve the skill editor, OJ's skill tools, ``opendj oj skills`` and the MCP
tool ``assistant_skills``. Store: :mod:`apps.engine_core.assistant.skills`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from apps.engine_core.assistant import skills
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.webui.server.deps import get_library_data_dir

SKILLS_ROUTE: str = "/assistant/skills"

router = APIRouter(tags=["assistant"])


class SkillIn(BaseModel):
    description: str
    body: str
    expected_updated_at: str | None = None
    by: str = "user"


class SkillFileIn(BaseModel):
    text: str


class SkillRenameIn(BaseModel):
    to: str


class SkillRestoreIn(BaseModel):
    version: int | None = None
    file: str = skills.SKILL_FILENAME


class SkillLintIn(BaseModel):
    name: str
    description: str
    body: str


@lru_cache(maxsize=1)
def _known_tools() -> frozenset[str]:
    return frozenset(spec.name for spec in ALL_TOOLS)


def _store(data_dir: Path) -> skills.SkillStore:
    return skills.SkillStore(data_dir, known_tools=_known_tools())


def _refuse(exc: skills.SkillError) -> HTTPException:
    if isinstance(exc, skills.SkillConflict):
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc), "current": exc.current}
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    code = {
        "not_found": status.HTTP_404_NOT_FOUND,
        "builtin_readonly": status.HTTP_409_CONFLICT,
        "name_taken": status.HTTP_409_CONFLICT,
        "store_damaged": status.HTTP_409_CONFLICT,
    }.get(exc.code, status.HTTP_422_UNPROCESSABLE_ENTITY)
    return HTTPException(status_code=code, detail={"code": exc.code, "message": str(exc), "lint": exc.lint})


def _guard(call: Any) -> Any:
    try:
        return call()
    except skills.SkillError as exc:
        raise _refuse(exc) from exc


@router.get(SKILLS_ROUTE)
def skills_list(data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008  # FastAPI DI
    """Every skill with its links and lint, and how full the prompt index is."""
    store = _store(data_dir)
    rows = _guard(store.list_all)
    text, _ = _guard(store.index)
    return {"skills": rows, "index_chars": len(text), "index_cap": skills.INDEX_CAP}


@router.post(SKILLS_ROUTE + "/lint")
def skills_lint(payload: SkillLintIn, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    store = _store(data_dir)
    return {"lint": _guard(lambda: store.lint(payload.name, description=payload.description, body=payload.body))}


@router.get(SKILLS_ROUTE + "/{name}")
def skill_show(name: str, count_use: bool = False, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """One skill with its body and exact file text; ``count_use`` is OJ's read (counts a use)."""
    store = _store(data_dir)
    return _guard(lambda: store.read_for_use(name) if count_use else store.get(name))


@router.put(SKILLS_ROUTE + "/{name}")
def skill_save(name: str, payload: SkillIn, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    store = _store(data_dir)
    return _guard(
        lambda: store.save(
            name,
            description=payload.description,
            body=payload.body,
            expected_updated_at=payload.expected_updated_at,
            by=payload.by,
        )
    )


@router.delete(SKILLS_ROUTE + "/{name}")
def skill_delete(name: str, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """To trash; for a copy of a built-in this resets to the built-in."""
    return _guard(lambda: _store(data_dir).delete(name))


@router.get(SKILLS_ROUTE + "/{name}/files/{path}")
def skill_file_read(name: str, path: str, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    return {"text": _guard(lambda: _store(data_dir).read_file(name, path))}


@router.put(SKILLS_ROUTE + "/{name}/files/{path}")
def skill_file_write(
    name: str,
    path: str,
    payload: SkillFileIn,
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    return _guard(lambda: _store(data_dir).write_file(name, path, payload.text))


@router.delete(SKILLS_ROUTE + "/{name}/files/{path}")
def skill_file_delete(name: str, path: str, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    return _guard(lambda: _store(data_dir).delete_file(name, path))


@router.post(SKILLS_ROUTE + "/{name}/rename")
def skill_rename(name: str, payload: SkillRenameIn, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """Rename a user skill; answers the renamed skill and which other skills had links rewritten."""
    return _guard(lambda: _store(data_dir).rename(name, to=payload.to))


@router.get(SKILLS_ROUTE + "/{name}/history")
def skill_history(
    name: str,
    file: str = skills.SKILL_FILENAME,
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008  # FastAPI DI
) -> list[dict[str, Any]]:
    """Saved versions of one file (``SKILL.md`` unless named), newest first."""
    return _guard(lambda: _store(data_dir).history(name, file=file))


@router.post(SKILLS_ROUTE + "/{name}/restore")
def skill_restore(name: str, payload: SkillRestoreIn, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """Undo: bring a deleted skill back, then (with ``version``) save that earlier version again."""
    return _guard(lambda: _store(data_dir).restore(name, version=payload.version, file=payload.file))


__all__ = ["SKILLS_ROUTE", "router"]
