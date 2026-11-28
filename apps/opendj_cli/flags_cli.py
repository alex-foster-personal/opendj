"""``opendj flags``: read the feature flags, or set ONE per-machine override (issue 15163).

    opendj flags                              GET /api/v1/flags
    opendj flags set <flag-id> true|false|default
                                              PUT /api/v1/flags/<flag-id> {"value": true|false|null}

``default`` removes the override so the flag returns to its declared default.
The engine validates with the same strict reader it boots with (declared ids,
booleans only) and refuses when a shipped build profile (the App Store one) is
the source. Flags are read once at engine start, so the answer always carries
``"applies": "next_start"``. The MCP twin is ``feature_flag_set``.

-Claude
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

from apps.opendj_cli import api_cli

FLAGS_PATH = "/api/v1/flags"
USAGE = "usage: opendj flags | opendj flags set <flag-id> true|false|default"
VALUE_TOKENS: dict[str, bool | None] = {"true": True, "false": False, "default": None}


def set_request(flag_id: str, token: str) -> tuple[str, str] | None:
    """The PUT path and JSON body for ``flags set``, or ``None`` for an unknown value token."""
    if token not in VALUE_TOKENS:
        return None
    return f"{FLAGS_PATH}/{flag_id}", json.dumps({"value": VALUE_TOKENS[token]})


def run(rest: Sequence[str], *, as_json: bool = True, lock: Path | None = None) -> int:
    """`as_json` is accepted for dispatch parity; the engine answer is always printed as JSON."""
    del as_json
    if not rest:
        return api_cli.run(["GET", FLAGS_PATH], as_json=True, lock=lock)
    request = set_request(rest[1], rest[2]) if len(rest) == 3 and rest[0] == "set" else None
    if request is None:
        print(USAGE, file=sys.stderr)
        return 2
    path, body = request
    return api_cli.run(["PUT", path, "--json", body], as_json=True, lock=lock)


__all__ = ["FLAGS_PATH", "USAGE", "VALUE_TOKENS", "run", "set_request"]
