"""Electron HMR edit-to-update latency probe (#9388).

Each trial appends a marker comment to a throwaway ``.svelte`` fixture and
times how long Vite takes to print ``[vite] hot updated`` in the window's
console, read over CDP. The fixture is restored byte for byte afterwards, even
when a trial times out. Prints one JSON line::

    {"trials": 5, "median_ms": 84, "max_ms": 131}

Usage, with ``just electron-dev`` running::

    python -m scripts.perf.electron_hmr_probe --fixture apps/webui/frontend/src/lib/HmrProbe.svelte
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path

HOT_UPDATED = "[vite] hot updated"
CDP_PORT_ENV = "OPENDJ_REMOTE_DEBUGGING_PORT"


def run_trials(
    fixture: Path,
    trials: int,
    wait: Callable[[float], object],
    clock: Callable[[], float] = time.monotonic,
    *,
    timeout_s: float = 10.0,
) -> dict[str, int]:
    """Run ``trials`` edits of ``fixture``; ``wait(timeout_s)`` returns once the update is seen."""
    original = fixture.read_bytes()
    samples: list[int] = []
    try:
        for n in range(1, trials + 1):
            started = clock()
            fixture.write_bytes(original + f"\n<!-- hmr-probe {n} -->\n".encode())
            wait(timeout_s)
            samples.append(round((clock() - started) * 1000))
    finally:
        fixture.write_bytes(original)
    return {"trials": trials, "median_ms": int(statistics.median(samples)), "max_ms": max(samples)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.perf.electron_hmr_probe", description=__doc__.split("\n")[0]
    )
    parser.add_argument("--fixture", type=Path, required=True, help="a throwaway .svelte file the window renders")
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--timeout-s", type=float, default=10.0, help="per trial")
    parser.add_argument("--cdp-port", type=int, help=f"the window's CDP port (default: ${CDP_PORT_ENV})")
    args = parser.parse_args(argv)

    port = args.cdp_port if args.cdp_port is not None else os.environ.get(CDP_PORT_ENV)
    if not port:
        print(f"[ERROR] no CDP port: pass --cdp-port or set {CDP_PORT_ENV}", file=sys.stderr)
        return 2

    from scripts.perf.cdp_wait import page_ws_url, wait_for_console

    ws_url = page_ws_url(f"http://127.0.0.1:{port}")
    summary = run_trials(
        args.fixture,
        args.trials,
        lambda timeout_s: wait_for_console(ws_url, HOT_UPDATED, timeout_s),
        timeout_s=args.timeout_s,
    )
    print(json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
