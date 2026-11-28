"""``opendj room``: what the room hears, from ``GET /api/v1/state/room``.

Prints whether the master output is audible and why, the live decks, Auto DJ
arming, and per deck the time left, an ended flag and the stems state. The
same document as the MCP tool ``room_state`` and the OJ tool ``room_read``.

-Claude
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail

ROOM_PATH = "/api/v1/state/room"
USAGE = "usage: opendj room [--json]"


def _seconds(ms: Any) -> str:
    return "?" if not isinstance(ms, int) else f"{ms // 60000}:{(ms // 1000) % 60:02d}"


def room_text(doc: Mapping[str, Any]) -> str:
    """The room in a few plain lines."""
    lines = [f"{'AUDIBLE' if doc['audible'] else 'SILENT'}: {doc['audible_reason']}"]
    lines.append(
        f"auto dj: {'on' if doc['autoplay_on'] else 'off'}, next transition "
        f"{'armed' if doc['next_transition_armed'] else 'not armed'}"
    )
    for number, deck in sorted(doc["decks"].items()):
        if deck["stable_id"] is None:
            lines.append(f"deck {number}: empty")
            continue
        state = "ENDED" if deck["ended"] else "playing" if deck["playing"] else "stopped"
        stems = deck["stems"]["state"] if deck["stems"] else "?"
        lines.append(
            f"deck {number}: {state} {_seconds(deck['position_ms'])}/{_seconds(deck['duration_ms'])} "
            f"left {_seconds(deck['remaining_ms'])} stems {stems} - {deck['title']}"
        )
    return "\n".join(lines)


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    as_json = as_json or "--json" in rest
    if [token for token in rest if token != "--json"]:
        return _fail(as_json, "usage", USAGE, EXIT_FAILED)
    try:
        target = resolve_backend_base_url(lock_path=lock)
        response = httpx.get(f"{target.base_url}{ROOM_PATH}", timeout=10.0)
    except UsageError as error:
        return _fail(as_json, "usage", str(error), EXIT_FAILED)
    except EngineNotRunning as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    if response.status_code == 409:
        return _fail(as_json, "no_performance_page", "open the performance page first", EXIT_FAILED)
    if not response.is_success:
        return _fail(as_json, "request_failed", f"{response.status_code}: {response.text[:300]}", EXIT_FAILED)
    document = response.json()
    print(json.dumps(document, indent=2, sort_keys=True) if as_json else room_text(document))
    return EXIT_CONFIRMED
