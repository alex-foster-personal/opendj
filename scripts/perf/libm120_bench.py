"""Re-run the LIBM-120 L2, L4 and L12 walks on the synthetic library and time them.

Mini-PRD
--------
The LIBM-120 floors were captured by hand (``private-path-redacted/*.json``, Tue 30 Sep and
Thu 1 Oct 2026), so the fixes for L2 (#9728), L12 (#9729) and L4 (#9730) had no command a
lane could re-run to show a delta. This is that command (issue #9979).

Requirements:
- [ ] [if] ``--tracks 300 --repeats 2 --json`` runs on a temp dir [then] it prints ``L2``,
  ``L4`` and ``L12`` objects with ``p50_ms``, ``p95_ms``, ``rows`` (and ``pages`` for L2 and
  L4) and exits 0.
- [ ] [if] a page is missing or a page is short [then] the walk is an error, never a smaller walk.
- [ ] [if] ``--enforce`` is set and a p50 is over its acceptable budget in
  ``private-path-redacted`` [then] it exits 1 naming the target.
- [ ] [if] ``MDT_DATA_DIR`` or ``OPENDJ_DATA_DIR`` is set [then] that dir is unchanged: the
  fixture lives in a fresh temp dir and both point there for the run.

Targets, in-process through the ASGI app (no socket, no browser):
  L2  every cursor page of ``GET /api/v1/tracks?limit=500``
  L4  every ``limit=30`` offset page of ``GET /api/v1/playlists/{id}/tracks`` on the
      playlist holding every track
  L12 one ``GET /api/v1/playlists/{id}`` of that playlist

Usage::

    uv run python -m scripts.perf.libm120_bench --tracks 10000 --json
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from scripts.perf.generate_library_scale_fixture import build

REPO = Path(__file__).resolve().parents[2]
BUDGETS_ADR = REPO / "docs" / "decisions" / "ADR-NEW-libm120-10k-budgets.md"
TARGETS = ("L2", "L4", "L12")
DEFAULT_TRACKS = 10_000
DEFAULT_SEED = 2328
DEFAULT_REPEATS = 5
L2_PAGE = 500
L4_PAGE = 30
DATA_DIR_ENVS = ("MDT_DATA_DIR", "OPENDJ_DATA_DIR")


class WalkError(RuntimeError):
    """A walk that did not read exactly the pages and rows the fixture holds."""


@contextlib.contextmanager
def _isolated_data_dir() -> Iterator[Path]:
    """A fresh temp data dir with every data-dir variable pointing at it, restored afterwards."""
    previous = {name: os.environ.get(name) for name in DATA_DIR_ENVS}
    with tempfile.TemporaryDirectory(prefix="libm120-bench-") as raw:
        data_dir = Path(raw).resolve() / "library"
        for name in DATA_DIR_ENVS:
            os.environ[name] = os.fspath(data_dir)
        try:
            yield data_dir
        finally:
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def _to_ms(text: str) -> float:
    match = re.search(r"([\d.]+)\s*(ms|s)\b", text)
    if match is None:
        raise ValueError(f"no budget in {text!r}")
    value = float(match.group(1))
    return value if match.group(2) == "ms" else value * 1_000


def read_budgets(path: Path = BUDGETS_ADR) -> dict[str, float]:
    """The acceptable budget in ms of each target, from its ADR table row (5th column)."""
    budgets: dict[str, float] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and cells[0] in TARGETS:
            budgets[cells[0]] = _to_ms(cells[4])
    missing = [target for target in TARGETS if target not in budgets]
    if missing:
        raise ValueError(f"{path.name} has no budget row for {missing}")
    return budgets


def check_pages(target: str, page_rows: list[int], total: int, page_size: int) -> None:
    """Refuse a walk that is not exactly ceil(total / page_size) full pages and one remainder."""
    expected = math.ceil(total / page_size)
    if len(page_rows) != expected:
        raise WalkError(f"{target}: {len(page_rows)} pages for {total} rows, expected {expected}")
    for index, rows in enumerate(page_rows):
        want = page_size if index < expected - 1 else total - page_size * (expected - 1)
        if rows != want:
            raise WalkError(f"{target}: page {index} has {rows} rows, expected {want}")


def _get(client: Any, url: str) -> dict[str, Any]:
    response = client.get(url)
    if response.status_code != 200:
        raise WalkError(f"GET {url}: {response.status_code} {response.text[:200]}")
    return response.json()


def walk_l2(client: Any) -> list[int]:
    page_rows: list[int] = []
    cursor: str | None = None
    while True:
        url = f"/api/v1/tracks?limit={L2_PAGE}" + ("" if cursor is None else f"&cursor={cursor}")
        body = _get(client, url)
        cursor = body.get("next_cursor")
        # A full last page still hands out a cursor; the page after it is empty and ends the walk.
        if body["items"] or cursor is not None:
            page_rows.append(len(body["items"]))
        if cursor is None:
            return page_rows


def walk_l4(client: Any, playlist_id: str) -> list[int]:
    page_rows: list[int] = []
    offset: int | None = 0
    while offset is not None:
        body = _get(client, f"/api/v1/playlists/{playlist_id}/tracks?limit={L4_PAGE}&offset={offset}")
        if not body["tracks"]:
            break
        page_rows.append(len(body["tracks"]))
        offset = body.get("next_offset")
    return page_rows


def walk_l12(client: Any, playlist_id: str) -> list[int]:
    return [len(_get(client, f"/api/v1/playlists/{playlist_id}")["tracks"])]


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))]


def _timed(walk: Callable[[], list[int]], repeats: int) -> tuple[list[float], list[int]]:
    wall_ms: list[float] = []
    page_rows: list[int] = []
    for _ in range(repeats):
        started = time.perf_counter()
        page_rows = walk()
        wall_ms.append((time.perf_counter() - started) * 1_000)
    return wall_ms, page_rows


def run_bench(*, tracks: int, seed: int, repeats: int) -> dict[str, dict[str, Any]]:
    """Build the synthetic library in a temp dir and time each target over ``repeats`` walks."""
    if tracks < 1 or repeats < 1:
        raise ValueError("--tracks and --repeats must be at least 1")
    with _isolated_data_dir() as data_dir:
        build(data_dir, tracks=tracks, seed=seed)
        # Imported here, once the data-dir variables point at the temp dir.
        from fastapi.testclient import TestClient

        from apps.webui.server.app import create_app
        from apps.webui.server.sqlite_backend import SqliteBackend

        state_db = data_dir / "state" / "state.db"
        app = create_app(
            backend=SqliteBackend(state_db),
            hostname="perf-host",
            state_db_path=str(state_db),
            mount_frontend=False,
        )
        playlist_id = f"libm120-scale-{tracks}"
        result: dict[str, dict[str, Any]] = {}
        with TestClient(app, base_url="http://127.0.0.1") as client:
            walks: dict[str, tuple[Callable[[], list[int]], int | None]] = {
                "L2": (lambda: walk_l2(client), L2_PAGE),
                "L4": (lambda: walk_l4(client, playlist_id), L4_PAGE),
                "L12": (lambda: walk_l12(client, playlist_id), None),
            }
            for target, (walk, page_size) in walks.items():
                wall_ms, page_rows = _timed(walk, repeats)
                if page_size is not None:
                    check_pages(target, page_rows, tracks, page_size)
                elif page_rows != [tracks]:
                    raise WalkError(f"{target}: {page_rows[0]} rows, expected {tracks}")
                entry: dict[str, Any] = {
                    "p50_ms": round(_percentile(wall_ms, 0.5), 1),
                    "p95_ms": round(_percentile(wall_ms, 0.95), 1),
                    "rows": sum(page_rows),
                }
                if page_size is not None:
                    entry["pages"] = len(page_rows)
                result[target] = entry
    return result


def over_budget(result: dict[str, dict[str, Any]], budgets: dict[str, float]) -> list[str]:
    return [
        f"{t} p50 {result[t]['p50_ms']} ms over {budgets[t]:g} ms" for t in TARGETS if result[t]["p50_ms"] > budgets[t]
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tracks", type=int, default=DEFAULT_TRACKS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    parser.add_argument("--enforce", action="store_true", help="exit 1 when a p50 is over its acceptable budget")
    args = parser.parse_args(argv)
    budgets = read_budgets(BUDGETS_ADR)
    result = run_bench(tracks=args.tracks, seed=args.seed, repeats=args.repeats)
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        for target in TARGETS:
            entry = result[target]
            print(f"[OK] {target} p50={entry['p50_ms']} ms p95={entry['p95_ms']} ms rows={entry['rows']}")
    misses = over_budget(result, budgets)
    if args.enforce and misses:
        for miss in misses:
            print(f"[ERROR] {miss}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
