"""Shared error response schemas + exception handlers.

``_request`` throughout: FastAPI's exception-handler contract is
``(request, exc)`` and both are passed positionally, so the first parameter has
to exist whether or not a handler reads it. The underscore says "required by
the framework, deliberately unused" instead of leaving four ARG001s that read
as coupling debt.
"""

from __future__ import annotations

import http
import math
import re
import sqlite3
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from apps.shared.rekordbox_writeback import RekordboxWritebackDisabled
from apps.shared.state.db import StateStoreBusyError, is_sqlite_busy
from apps.shared.telemetry.scrub import scrub_string

from .backend import BackendError, ConflictError, NotFoundError
from .playlist_add import AlreadyExistsError, BulkLimitError, SmartlistImmutableError
from .playlist_move import SliceNotContiguousError, TargetInsideSliceError
from .request_id import current_request_id

PROBLEM_DETAILS_MEDIA_TYPE = "application/problem+json"
_PROBLEM_TYPE_PREFIX = "https://opendj.dev/problems/"
_ERROR_BODY_REF_SUFFIX = "/ErrorBody"


class ErrorBody(BaseModel):
    error: str
    message: str
    details: dict[str, Any] | None = None
    type: str = ""
    title: str = ""
    status: int = 0
    detail: str = ""
    request_id: str | None = None


class ConflictBody(BaseModel):
    error: str = "conflict"
    message: str
    current: dict[str, Any]
    etag: str
    type: str = ""
    title: str = ""
    status: int = 0
    detail: str = ""
    request_id: str | None = None


def _http_title(status_code: int) -> str:
    try:
        return http.HTTPStatus(status_code).phrase
    except ValueError:
        return "Error"


def _problem_type(error_code: str) -> str:
    slug = error_code.replace("_", "-")
    return f"{_PROBLEM_TYPE_PREFIX}{slug}"


_GENERIC_PUBLIC_ERROR = "An internal error occurred."
_SQLITE_PREFIX = re.compile(r"sqlite3\.\w+", re.IGNORECASE)
_SQL_TABLE = re.compile(r"no such table:\s*\S+", re.IGNORECASE)
_SQL_COLUMN = re.compile(r"no such column:\s*\S+", re.IGNORECASE)
_SQL_KEYWORD = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE)\b", re.IGNORECASE)
_PLACEHOLDER_STRIP = re.compile(
    r"<path(?:\.[a-z0-9]{1,8})?>|\[filtered\]|<sql>",
    re.IGNORECASE,
)


def _public_error_message(raw: str) -> str:
    """Strip paths, tokens, SQL, and tracebacks before they reach API clients."""
    text = raw.strip()
    if not text:
        return _GENERIC_PUBLIC_ERROR
    if "Traceback" in text:
        return _GENERIC_PUBLIC_ERROR
    text = scrub_string(text)
    text = _SQLITE_PREFIX.sub("<sql>", text)
    text = _SQL_TABLE.sub("no such table: <sql>", text)
    text = _SQL_COLUMN.sub("no such column: <sql>", text)
    text = _SQL_KEYWORD.sub("<sql>", text)
    stripped = text.strip()
    if not stripped:
        return _GENERIC_PUBLIC_ERROR
    remainder = _PLACEHOLDER_STRIP.sub("", stripped).strip(" \t:-")
    if not remainder:
        return _GENERIC_PUBLIC_ERROR
    return text


def _enrich_error_body(
    status_code: int,
    *,
    error: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    message = _public_error_message(message)
    return ErrorBody(
        error=error,
        message=message,
        details=details,
        type=_problem_type(error),
        title=_http_title(status_code),
        status=status_code,
        detail=message,
        request_id=current_request_id(),
    ).model_dump()


def _enrich_conflict_body(
    status_code: int,
    *,
    message: str,
    current: dict[str, Any],
    etag: str,
) -> dict[str, Any]:
    message = _public_error_message(message)
    return ConflictBody(
        message=message,
        current=current,
        etag=etag,
        type=_problem_type("conflict"),
        title=_http_title(status_code),
        status=status_code,
        detail=message,
        request_id=current_request_id(),
    ).model_dump()


def _error_response(
    status_code: int,
    *,
    error: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        media_type=PROBLEM_DETAILS_MEDIA_TYPE,
        content=_enrich_error_body(status_code, error=error, message=message, details=details),
    )


async def handle_not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
    return _error_response(
        status.HTTP_404_NOT_FOUND,
        error="not_found",
        message=str(exc),
    )


async def handle_conflict(_request: Request, exc: ConflictError) -> JSONResponse:
    message = "If-Match does not match the current row etag"
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        media_type=PROBLEM_DETAILS_MEDIA_TYPE,
        headers={"ETag": exc.etag},
        content=_enrich_conflict_body(
            status.HTTP_409_CONFLICT,
            message=message,
            current=exc.current,
            etag=exc.etag,
        ),
    )


async def handle_already_exists(
    _request: Request,
    exc: AlreadyExistsError,
) -> JSONResponse:
    return _error_response(
        status.HTTP_409_CONFLICT,
        error="already_exists",
        message=str(exc),
    )


async def handle_smartlist_immutable(
    _request: Request,
    exc: SmartlistImmutableError,
) -> JSONResponse:
    return _error_response(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        error="smartlist_immutable",
        message=str(exc),
    )


async def handle_slice_not_contiguous(
    _request: Request,
    exc: SliceNotContiguousError,
) -> JSONResponse:
    return _error_response(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        error="slice_not_contiguous",
        message=str(exc),
    )


async def handle_target_inside_slice(
    _request: Request,
    exc: TargetInsideSliceError,
) -> JSONResponse:
    return _error_response(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        error="target_inside_slice",
        message=str(exc),
    )


async def handle_bulk_limit(_request: Request, exc: BulkLimitError) -> JSONResponse:
    return _error_response(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        error="bulk_limit",
        message=str(exc),
    )


def _json_safe(value: Any) -> Any:
    """Replace NaN and Infinity, which JSON cannot encode, with their string form."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


async def handle_request_validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's default 422, but still a 422 when the rejected input is non-finite (PREF-2163)."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": jsonable_encoder(_json_safe(list(exc.errors())))},
    )


async def handle_backend_error(_request: Request, exc: BackendError) -> JSONResponse:
    return _error_response(
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        error="invalid_patch",
        message=str(exc),
    )


STATE_STORE_BUSY_CODE = "STATE_STORE_BUSY"


def _state_store_busy_body(exc: BaseException) -> dict[str, Any]:
    message = _public_error_message(str(exc).strip() or "database is locked")
    if "busy" not in message.lower() and "locked" not in message.lower():
        message = f"state store is busy: {message}"
    elif not message.lower().startswith("state store"):
        message = f"state store is busy: {message}"
    return {
        "detail": {
            "code": STATE_STORE_BUSY_CODE,
            "message": message,
        },
    }


async def handle_state_store_busy(
    _request: Request,
    exc: StateStoreBusyError,
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=_state_store_busy_body(exc),
    )


async def handle_sqlite_busy_operational_error(
    _request: Request,
    exc: sqlite3.OperationalError,
) -> JSONResponse:
    if not is_sqlite_busy(exc):
        raise exc
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=_state_store_busy_body(exc),
    )


async def handle_rekordbox_writeback_disabled(_request: Request, exc: RekordboxWritebackDisabled) -> JSONResponse:
    """One-way import mode refused this write. 403, never a fake 200.

    The body carries the machine-readable ``rekordbox_writeback_disabled``
    code plus the mapped surface id, so an agent driving the API learns
    exactly which write surface it hit and why nothing happened.
    """
    return _error_response(
        status.HTTP_403_FORBIDDEN,
        error=exc.code,
        message=_public_error_message(exc.message),
        details={"surface": exc.surface_id},
    )


def precondition_failed(exc: ConflictError) -> JSONResponse:
    """412 for a stale If-Match on a route whose contract is RFC 9110, not 409."""
    message = "If-Match does not match the current row etag"
    return JSONResponse(
        status_code=status.HTTP_412_PRECONDITION_FAILED,
        media_type=PROBLEM_DETAILS_MEDIA_TYPE,
        headers={"ETag": exc.etag},
        content=_enrich_conflict_body(
            status.HTTP_412_PRECONDITION_FAILED,
            message=message,
            current=exc.current,
            etag=exc.etag,
        ),
    )


def precondition_required(message: str) -> JSONResponse:
    return _error_response(
        status.HTTP_428_PRECONDITION_REQUIRED,
        error="precondition_required",
        message=_public_error_message(message),
    )


def _schema_ref_name(schema: object) -> str | None:
    if not isinstance(schema, dict):
        return None
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.endswith(_ERROR_BODY_REF_SUFFIX):
        return ref
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        for shape in any_of:
            if isinstance(shape, dict):
                ref = shape.get("$ref")
                if isinstance(ref, str) and ref.endswith(_ERROR_BODY_REF_SUFFIX):
                    return ref
    return None


def _rewrite_response_content(content: dict[str, Any]) -> None:
    json_body = content.get("application/json")
    if not isinstance(json_body, dict):
        return
    schema = json_body.get("schema")
    if not isinstance(schema, dict):
        return
    error_ref = _schema_ref_name(schema)
    if error_ref is None:
        return
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        error_shapes = [
            shape
            for shape in any_of
            if isinstance(shape, dict)
            and isinstance(shape.get("$ref"), str)
            and shape["$ref"].endswith(_ERROR_BODY_REF_SUFFIX)
        ]
        other_shapes = [shape for shape in any_of if shape not in error_shapes]
        content[PROBLEM_DETAILS_MEDIA_TYPE] = {"schema": {"$ref": error_ref}}
        del content["application/json"]
        if other_shapes:
            content["application/json"] = {"schema": {"anyOf": other_shapes}}
        return
    content[PROBLEM_DETAILS_MEDIA_TYPE] = json_body
    del content["application/json"]


def _patch_openapi_problem_details(schema: dict[str, Any]) -> None:
    for path_item in schema.get("paths", {}).values():
        if not isinstance(path_item, dict):
            continue
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            responses = operation.get("responses")
            if not isinstance(responses, dict):
                continue
            for response in responses.values():
                if not isinstance(response, dict):
                    continue
                content = response.get("content")
                if isinstance(content, dict):
                    _rewrite_response_content(content)


def install_problem_details_openapi(app: FastAPI) -> None:
    """Declare ``ErrorBody`` error responses as ``application/problem+json`` in OpenAPI."""
    if getattr(app, "_problem_details_openapi_installed", False):
        return
    app._problem_details_openapi_installed = True
    original_openapi = app.openapi

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = original_openapi()
        _patch_openapi_problem_details(schema)
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


__all__ = [
    "ConflictBody",
    "ErrorBody",
    "PROBLEM_DETAILS_MEDIA_TYPE",
    "STATE_STORE_BUSY_CODE",
    "handle_already_exists",
    "handle_backend_error",
    "handle_bulk_limit",
    "handle_conflict",
    "handle_not_found",
    "handle_rekordbox_writeback_disabled",
    "handle_slice_not_contiguous",
    "handle_smartlist_immutable",
    "handle_sqlite_busy_operational_error",
    "handle_state_store_busy",
    "handle_target_inside_slice",
    "install_problem_details_openapi",
    "precondition_required",
]
