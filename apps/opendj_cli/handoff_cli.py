"""``opendj track open-in`` and ``opendj track handoff-apps`` (HANDOFF-01..03).

The CLI twin of the track detail page's "Open in rekordbox / djay" buttons.
Each verb is one call to the running engine's route, so a terminal user or
an agent gets the same hand-off and the same refusals the row menu gets.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

import httpx

from apps.opendj_cli import EXIT_FAILED, EXIT_NO_ENGINE, EXIT_OK
from apps.opendj_cli.api_cli import UsageError, exit_for_status, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning

OPEN_IN_VERB = "open-in"
HANDOFF_APPS_VERB = "handoff-apps"
HANDOFF_APPS_PATH = "/api/v1/handoff/apps"
#: The apps the route accepts (``apps/webui/server/handoff_apps.py``).
HANDOFF_APPS = ("rekordbox", "djay")
REQUEST_TIMEOUT_S = 10.0


def _request(method: str, path: str) -> httpx.Response:
    target = resolve_backend_base_url()
    with httpx.Client(timeout=REQUEST_TIMEOUT_S, trust_env=False) as client:
        return client.request(method, f"{target.base_url.rstrip('/')}{path}")


def _call(method: str, path: str) -> httpx.Response | int:
    """The engine's response, or the exit code after printing why there is none."""
    try:
        return _request(method, path)
    except (UsageError, EngineNotRunning) as error:
        print(f"opendj track: {error}", file=sys.stderr)
        return EXIT_NO_ENGINE
    except httpx.HTTPError as error:
        print(f"opendj track: {method} {path} failed: {error}", file=sys.stderr)
        return EXIT_FAILED


def _refusal(response: httpx.Response, method: str, path: str) -> int:
    """Print the route's ``detail.code`` and ``detail.message`` when it sent them."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, dict) and "code" in detail:
        print(f"opendj track: {detail['code']}: {detail.get('message', '')}", file=sys.stderr)
    else:
        print(f"opendj track: {method} {path} returned {response.status_code}: {response.text}", file=sys.stderr)
    return exit_for_status(response.status_code)


def open_in(args: Sequence[str]) -> int:
    """`POST /api/v1/tracks/{id}:open-in?app=...`: hand one track to rekordbox or djay."""
    parser = argparse.ArgumentParser(prog=f"opendj track {OPEN_IN_VERB}", allow_abbrev=False)
    parser.add_argument("stable_id")
    parser.add_argument("app", choices=HANDOFF_APPS)
    try:
        parsed = parser.parse_args(list(args))
    except SystemExit as error:
        return int(error.code or 0)
    path = f"/api/v1/tracks/{quote(parsed.stable_id, safe='')}:open-in?app={parsed.app}"
    response = _call("POST", path)
    if isinstance(response, int):
        return response
    if not response.is_success:
        return _refusal(response, "POST", path)
    return EXIT_OK


def _app_line(row: dict[str, Any]) -> str:
    if row.get("available"):
        return f"{row.get('app')}: available"
    return f"{row.get('app')}: unavailable ({row.get('reason')})"


def handoff_apps(args: Sequence[str], *, as_json: bool = False) -> int:
    """`GET /api/v1/handoff/apps`: which hand-off apps this machine can open a track in."""
    parser = argparse.ArgumentParser(prog=f"opendj track {HANDOFF_APPS_VERB}", allow_abbrev=False)
    parser.add_argument("--json", action="store_true")
    try:
        parsed = parser.parse_args(list(args))
    except SystemExit as error:
        return int(error.code or 0)
    response = _call("GET", HANDOFF_APPS_PATH)
    if isinstance(response, int):
        return response
    if not response.is_success:
        return _refusal(response, "GET", HANDOFF_APPS_PATH)
    apps = response.json()["apps"]
    if as_json or parsed.json:
        print(json.dumps(apps, indent=2, sort_keys=True))
    else:
        for row in apps:
            print(_app_line(row))
    return EXIT_OK
