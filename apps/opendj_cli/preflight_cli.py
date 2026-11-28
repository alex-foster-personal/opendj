"""``opendj preflight``: re-check the boot gate from a terminal (issue #15638).

Read-only. One ``GET /api/v1/preflight`` (PREFLIGHT-01); a re-check is the same
GET, so the verb has no watch or poll loop. Text mode prints one line per check
with its status and severity, plus the remediation of every failed row. ``--json``
prints the route body unchanged. Exit 0 when the gate's ``status`` is ``pass``,
1 when it is ``fail``, 2 when no engine is running.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail

PREFLIGHT_PATH = "/api/v1/preflight"
REQUEST_TIMEOUT_S = 30.0


def _check_lines(check: dict[str, Any]) -> list[str]:
    lines = [f"{check.get('status')}  {check.get('id')} ({check.get('severity')}): {check.get('label')}"]
    if check.get("status") == "fail" and check.get("remediation"):
        lines.append(f"    fix: {check.get('remediation')}")
    return lines


def _gate_text(body: dict[str, Any]) -> str:
    lines = [f"preflight: {body.get('status')} ({body.get('advisories', 0)} advisories)"]
    for check in body.get("checks") or []:
        lines.extend(_check_lines(check))
    return "\n".join(lines)


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """Print the boot gate's checks; exit 0 on ``pass`` and non-zero on ``fail``."""
    if rest:
        return _fail(as_json, "usage", f"preflight takes no arguments, got {rest[0]!r}", EXIT_FAILED)
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
            response = client.get(f"{target.base_url.rstrip('/')}{PREFLIGHT_PATH}")
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    if not response.is_success:
        return _fail(as_json, "request_failed", f"GET {PREFLIGHT_PATH} returned {response.status_code}", EXIT_FAILED)
    try:
        body: Any = response.json()
    except ValueError:
        return _fail(as_json, "request_failed", f"GET {PREFLIGHT_PATH} returned a non-JSON body", EXIT_FAILED)
    if not isinstance(body, dict):
        return _fail(as_json, "request_failed", f"GET {PREFLIGHT_PATH} returned no gate object", EXIT_FAILED)
    print(json.dumps(body, indent=2, sort_keys=True) if as_json else _gate_text(body))
    return EXIT_CONFIRMED if body.get("status") == "pass" else EXIT_FAILED
