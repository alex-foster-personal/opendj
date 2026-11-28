"""CLI twin of the analysis queue HTTP surface (native-analysis PRD Q9, issue #15313).

    python -m apps.webui.analysis_queue_cli queue
    python -m apps.webui.analysis_queue_cli run
    python -m apps.webui.analysis_queue_cli order --stable-id S --kind K
    python -m apps.webui.analysis_queue_cli orders --stable-id S

Talks to the running engine (worktree ports when configured, else the engine
lock file's origin). Prints the JSON response; exits 1 on any non-2xx and on
an engine that does not answer (one line naming the URL), 2 on a usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import quote

import httpx

from apps.shared.engine_origin import EngineNotRunning
from apps.webui.coverage_drain_cli import _backend_base_url

PREFIX: str = "/api/v1/analysis-queue"
REQUEST_TIMEOUT_S: float = 60.0


def request_for(verb: str, stable_id: str | None, kind: str | None) -> tuple[str, str]:
    if verb == "queue":
        return "GET", PREFIX
    if verb == "run":
        return "POST", f"{PREFIX}/run"
    if not stable_id:
        raise ValueError(f"{verb} needs --stable-id")
    track = quote(stable_id, safe="")
    if verb == "orders":
        return "GET", f"{PREFIX}/orders/{track}"
    if verb == "order":
        if not kind:
            raise ValueError("order needs --kind")
        return "POST", f"{PREFIX}/orders/{track}/{quote(kind, safe='')}"
    raise ValueError(f"unhandled verb {verb!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="analysis_queue_cli", description=__doc__.splitlines()[0])
    parser.add_argument("verb", choices=("queue", "run", "order", "orders"))
    parser.add_argument("--stable-id")
    parser.add_argument("--kind")
    args = parser.parse_args(argv)
    try:
        method, path = request_for(args.verb, args.stable_id, args.kind)
    except ValueError as error:
        parser.error(str(error))
    try:
        base_url = _backend_base_url()
    except EngineNotRunning as error:
        print(f"analysis_queue_cli: {error}", file=sys.stderr)
        return 1
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
            response = client.request(method, f"{base_url}{path}")
    except httpx.TransportError as error:
        print(f"analysis_queue_cli: no engine answered at {base_url} ({type(error).__name__})", file=sys.stderr)
        return 1
    try:
        document = response.json()
    except ValueError:
        document = {"status_code": response.status_code, "text": response.text[:500]}
    sys.stdout.write(json.dumps(document, indent=2) + "\n")
    return 0 if response.is_success else 1


if __name__ == "__main__":
    raise SystemExit(main())
