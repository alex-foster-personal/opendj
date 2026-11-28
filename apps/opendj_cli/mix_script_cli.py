"""``opendj mix-script run|stop|status``: drive the scripted mix loop (MIXSCRIPT-16451).

    opendj mix-script run <file|->   post the script text; a run already going is replaced
    opendj mix-script stop           stop the run (idempotent)
    opendj mix-script status         the run's status document

Wraps ``POST /api/v1/mix-script/run``, ``POST /api/v1/mix-script/stop`` and
``GET /api/v1/mix-script``. Each prints the status document: a one-line
summary by default, the raw document with ``--json``.

Requirements (mini-PRD):

- ✔︎ ``run`` posts the file's text (stdin for ``-``) as ``{"text": ...}``.
- ✔︎ A 422 (script does not parse), 409 (no performance page) or any other
  non-2xx exits 1 with the server's detail; 2 when no engine is running.

Acceptance tests (tests/opendj_cli/test_mix_script_cli.py):

- [if] ``mix-script run a.mix`` runs [then] the body carries a.mix's text, else ⛔️
- [if] the server answers 422 [then] its detail is printed and the exit is 1, else ⛔️
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.origin import EngineNotRunning, resolve_origin
from apps.opendj_cli.refusal import fail as _fail

MIX_SCRIPT_PATH = "/api/v1/mix-script"
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NO_ENGINE = 2
TIMEOUT_S = 10.0
USAGE = "usage: opendj mix-script run <file|-> | stop | status"


class MixScriptRefused(RuntimeError):
    """The server answered non-2xx; ``code`` names why, ``message`` is its detail."""

    def __init__(self, code: str, message: str, status_code: int) -> None:
        super().__init__(message)
        self.code, self.message, self.status_code = code, message, status_code


# ----- engine round trip --------------------------------------------------------
def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:500]
    if isinstance(body, dict) and "detail" in body:
        return str(body["detail"])
    if isinstance(body, dict) and body.get("client_open") is False:
        return "no performance page is open; open it first"
    return json.dumps(body)[:500]


def call_mix_script(base_url: str, action: str, *, client: httpx.Client, text: str | None = None) -> dict[str, Any]:
    """Run one mix-script request (``run``, ``stop`` or ``status``) and return its status document."""
    if action == "run":
        response = client.post(f"{base_url}{MIX_SCRIPT_PATH}/run", json={"text": text}, timeout=TIMEOUT_S)
    elif action == "stop":
        response = client.post(f"{base_url}{MIX_SCRIPT_PATH}/stop", json={}, timeout=TIMEOUT_S)
    elif action == "status":
        response = client.get(f"{base_url}{MIX_SCRIPT_PATH}", timeout=TIMEOUT_S)
    else:
        raise ValueError(f"unknown mix-script action {action!r}")
    if not response.is_success:
        code = {422: "script_invalid", 409: "no_performance_page"}.get(response.status_code, "engine_error")
        raise MixScriptRefused(code, _detail(response), response.status_code)
    status: dict[str, Any] = response.json()["status"]
    return status


def summary(status: dict[str, Any]) -> str:
    if not status.get("running"):
        error = status.get("last_error")
        return f"mix-script idle (commands sent {status.get('commands_sent', 0)}){f'; last error: {error}' if error else ''}"
    return (
        f"mix-script running {status.get('name') or '(unnamed)'}: pass {status.get('pass')}, "
        f"beat {float(status.get('beat') or 0):.1f}, commands sent {status.get('commands_sent')}"
    )


# ----- CLI ------------------------------------------------------------------------
def _read_text(source: str) -> str:
    return sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")


def run(tokens: Sequence[str], *, as_json: bool, lock: Path | None = None, client: httpx.Client | None = None) -> int:
    """Dispatch ``opendj mix-script run|stop|status``."""
    if tokens[:1] == ["run"] and len(tokens) == 2:
        action, text = "run", None
        try:
            text = _read_text(tokens[1])
        except OSError as error:
            return _fail(as_json, "script_unreadable", str(error), EXIT_FAILED)
    elif list(tokens) in (["stop"], ["status"]):
        action, text = tokens[0], None
    else:
        return _fail(as_json, "usage", USAGE, EXIT_FAILED)
    try:
        origin = resolve_origin(lock)
    except EngineNotRunning as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    owned = client is None
    http = client or httpx.Client()
    try:
        status = call_mix_script(origin.base_url, action, client=http, text=text)
    except MixScriptRefused as error:
        return _fail(as_json, error.code, error.message, EXIT_FAILED)
    except httpx.TransportError as error:
        return _fail(as_json, "engine_unreachable", str(error), EXIT_FAILED)
    finally:
        if owned:
            http.close()
    print(json.dumps(status, indent=2, sort_keys=True) if as_json else summary(status))
    return EXIT_OK


__all__ = ["MixScriptRefused", "call_mix_script", "run", "summary"]
