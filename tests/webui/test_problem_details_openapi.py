"""[if] the OpenAPI contract is regenerated [then] shared ErrorBody stays RFC 9457, [else stop]."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from apps.webui.server.app import create_app
from apps.webui.server.errors import PROBLEM_DETAILS_MEDIA_TYPE

_ERROR_BODY_REF_SUFFIX = "/ErrorBody"

pytestmark = pytest.mark.requirement("PLATFORM-14356")

ROOT = Path(__file__).resolve().parents[2]
OPENAPI = ROOT / "apps" / "webui" / "openapi.json"
_RFC_FIELDS = frozenset({"type", "title", "status", "detail"})


def _error_body_ref(schema: object) -> bool:
    if not isinstance(schema, dict):
        return False
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.endswith(_ERROR_BODY_REF_SUFFIX):
        return True
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        return any(
            isinstance(shape, dict)
            and isinstance(shape.get("$ref"), str)
            and shape["$ref"].endswith(_ERROR_BODY_REF_SUFFIX)
            for shape in any_of
        )
    return False


def _problem_error_declarations(document: dict[str, Any]) -> dict[tuple[str, str, str], set[str]]:
    found: dict[tuple[str, str, str], set[str]] = {}
    for path, path_item in document.get("paths", {}).items():
        if not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            if method == "parameters" or not isinstance(operation, dict):
                continue
            responses = operation.get("responses")
            if not isinstance(responses, dict):
                continue
            for status, response in responses.items():
                if not isinstance(response, dict):
                    continue
                content = response.get("content")
                if not isinstance(content, dict):
                    continue
                for media_type, body in content.items():
                    if not isinstance(body, dict):
                        continue
                    schema = body.get("schema")
                    if _error_body_ref(schema):
                        key = (path, method.upper(), str(status))
                        found.setdefault(key, set()).add(media_type)
    return found


@pytest.mark.requirement("PLATFORM-14356")
def test_openapi_error_body_schema_carries_rfc9457_fields() -> None:
    """[if] the generated OpenAPI document omits the problem schema [then] fail, [else stop]."""
    schema = create_app(mount_frontend=False).openapi()["components"]["schemas"]["ErrorBody"]
    properties = schema.get("properties", {})
    missing = sorted(_RFC_FIELDS - set(properties))
    assert not missing, f"ErrorBody is missing RFC 9457 fields: {missing}"


@pytest.mark.requirement("PLATFORM-14356")
def test_documented_error_body_responses_use_problem_media_type() -> None:
    """[if] a documented error response uses a non-problem content type [then] fail, [else stop]."""
    declarations = _problem_error_declarations(create_app(mount_frontend=False).openapi())
    assert declarations, "expected at least one documented ErrorBody response"
    wrong = {
        key: media_types for key, media_types in declarations.items() if PROBLEM_DETAILS_MEDIA_TYPE not in media_types
    }
    assert not wrong, f"ErrorBody responses must declare {PROBLEM_DETAILS_MEDIA_TYPE}: {wrong}"


@pytest.mark.requirement("PLATFORM-14356")
def test_committed_openapi_matches_regenerated_problem_details() -> None:
    """[if] OpenAPI is regenerated from the application [then] the problem contract drifts, [else stop]."""
    committed = json.loads(OPENAPI.read_text(encoding="utf-8"))
    fresh = create_app(mount_frontend=False).openapi()
    assert committed["components"]["schemas"]["ErrorBody"] == fresh["components"]["schemas"]["ErrorBody"]
    assert _problem_error_declarations(committed) == _problem_error_declarations(fresh)
