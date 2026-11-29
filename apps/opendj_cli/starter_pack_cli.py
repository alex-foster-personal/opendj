"""``opendj starter-pack``: the onboarding starter pack, from a terminal (ONBOARD-17120).

    opendj starter-pack                     GET  /api/v1/setup/starter-pack
    opendj starter-pack install [--no-wait] POST /api/v1/setup/starter-pack/install,
                                            then follow GET /api/v1/jobs/<id> to the end

Same job the onboarding button queues. ``install`` waits by default and exits
0 only when the job succeeded; progress goes to stderr, the final job row to
stdout as JSON. MCP twins: ``starter_pack_status`` / ``starter_pack_install``.

-Claude
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import httpx

from apps.opendj_cli import EXIT_NO_ENGINE, api_cli
from apps.opendj_cli.origin import EngineNotRunning

STATUS_PATH = "/api/v1/setup/starter-pack"
INSTALL_PATH = "/api/v1/setup/starter-pack/install"
TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
USAGE = "usage: opendj starter-pack | opendj starter-pack install [--no-wait]"
_POLL_S = 1.0
_TIMEOUT_S = 30.0


def follow_install(base_url: str, *, wait: bool) -> dict[str, object]:
    job = httpx.post(f"{base_url}{INSTALL_PATH}", timeout=_TIMEOUT_S).raise_for_status().json()
    while wait and job["status"] not in TERMINAL:
        time.sleep(_POLL_S)
        job = httpx.get(f"{base_url}/api/v1/jobs/{job['id']}", timeout=_TIMEOUT_S).raise_for_status().json()
        print(f"[{float(job.get('progress') or 0):6.1%}] {job.get('message') or ''}", file=sys.stderr)
    return job


def run(rest: Sequence[str], *, as_json: bool = True, lock: Path | None = None) -> int:
    del as_json
    if not rest or list(rest) == ["status"]:
        return api_cli.run(["GET", STATUS_PATH], as_json=True, lock=lock)
    if rest[0] != "install" or any(arg != "--no-wait" for arg in rest[1:]):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        base_url = api_cli.resolve_backend_base_url(lock_path=lock).base_url
    except EngineNotRunning as error:
        print(json.dumps({"error": "engine_not_running", "message": str(error)}))
        return EXIT_NO_ENGINE
    job = follow_install(base_url, wait="--no-wait" not in rest)
    print(json.dumps(job, indent=2, sort_keys=True))
    return 0 if job["status"] in {"succeeded", "queued", "running"} else 1


__all__ = ["INSTALL_PATH", "STATUS_PATH", "USAGE", "follow_install", "run"]
