"""The LIBM-120 L2, L4 and L12 bench command (scripts/perf/libm120_bench.py, issue #9979).

Regression lines:
  - if a 300-track run does not print L2, L4 and L12 with p50_ms, p95_ms, rows and pages then broken
  - if the L2 or L4 page count is not ceil(tracks / page size) then broken
  - if a missing or short page passes as a smaller walk then broken
  - if --enforce over a 1 ms budget table exits 0 or does not name the target then broken
  - if the bench changes the dir MDT_DATA_DIR or OPENDJ_DATA_DIR names then broken
"""

from __future__ import annotations

import contextlib
import io
import json
import math
import os
from pathlib import Path

import pytest

from scripts.perf import libm120_bench as bench

TRACKS = 300


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, object]:
    sentinel = tmp_path_factory.mktemp("user-data")
    (sentinel / "state").mkdir()
    (sentinel / "state" / "state.db").write_bytes(b"the user's library")
    before = _snapshot(sentinel)
    with pytest.MonkeyPatch.context() as mp:
        for name in bench.DATA_DIR_ENVS:
            mp.setenv(name, str(sentinel))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = bench.main(["--tracks", str(TRACKS), "--repeats", "2", "--json"])
        env_after = {name: os.environ.get(name) for name in bench.DATA_DIR_ENVS}
    return {
        "status": status,
        "result": json.loads(out.getvalue()),
        "unchanged": _snapshot(sentinel) == before,
        "env_after": env_after,
        "sentinel": str(sentinel),
    }


def test_a_small_run_prints_every_target_and_exits_0(run: dict) -> None:
    """[if] --tracks 300 --repeats 2 --json runs [then] L2, L4 and L12 carry p50, p95 and rows, exit 0, [else stop]."""
    assert run["status"] == 0
    result = run["result"]
    assert set(result) == {"L2", "L4", "L12"}
    for target in ("L2", "L4", "L12"):
        assert {"p50_ms", "p95_ms", "rows"} <= set(result[target])
        assert result[target]["rows"] == TRACKS
    assert "pages" in result["L2"] and "pages" in result["L4"]


def test_page_counts_match_the_page_sizes(run: dict) -> None:
    """[if] the walks finish [then] L4 pages are ceil(tracks/30) and L2 pages ceil(tracks/500), [else stop]."""
    assert run["result"]["L4"]["pages"] == math.ceil(TRACKS / 30)
    assert run["result"]["L2"]["pages"] == math.ceil(TRACKS / 500)


@pytest.mark.parametrize(
    "page_rows",
    [[30] * 9, [30] * 9 + [29], [30] * 8 + [29, 30], [30] * 11],
    ids=["missing-page", "short-final-page", "short-middle-page", "extra-page"],
)
def test_a_missing_or_short_page_is_an_error(page_rows: list[int]) -> None:
    """[if] a walk misses a page or reads a short one [then] it raises, never a smaller walk, [else stop]."""
    with pytest.raises(bench.WalkError):
        bench.check_pages("L4", page_rows, TRACKS, 30)
    bench.check_pages("L4", [30] * 10, TRACKS, 30)  # control: the exact walk passes


class _Pages:
    """A client whose /tracks walk answers the given page sizes, then an empty page."""

    def __init__(self, sizes: list[int]) -> None:
        self.sizes = sizes

    def get(self, url: str) -> object:
        index = int(url.split("cursor=")[1]) if "cursor=" in url else 0
        items = [{}] * self.sizes[index] if index < len(self.sizes) else []
        cursor = str(index + 1) if index < len(self.sizes) else None
        return type("R", (), {"status_code": 200, "json": lambda _s: {"items": items, "next_cursor": cursor}})()


def test_the_empty_page_after_a_full_last_page_ends_the_l2_walk() -> None:
    """[if] tracks are an exact multiple of 500 [then] the trailing empty page is not counted, [else stop]."""
    assert bench.walk_l2(_Pages([500, 500])) == [500, 500]
    bench.check_pages("L2", bench.walk_l2(_Pages([500, 500])), 1000, 500)


def test_enforce_over_a_one_ms_budget_exits_1_and_names_the_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], run: dict
) -> None:
    """[if] --enforce runs against a 1 ms budget table [then] it exits 1 naming the target, [else stop]."""
    adr = tmp_path / "budgets.md"
    adr.write_text("".join(f"| {t} | walk | user | <= 1 ms | <= 1 ms | not set | test |\n" for t in bench.TARGETS))
    monkeypatch.setattr(bench, "BUDGETS_ADR", adr)
    monkeypatch.setattr(bench, "run_bench", lambda **_kw: run["result"])
    assert bench.main(["--tracks", str(TRACKS), "--json", "--enforce"]) == 1
    assert "L2 p50" in capsys.readouterr().err
    assert bench.main(["--tracks", str(TRACKS), "--json"]) == 0, "without --enforce a miss is reported, not fatal"


def test_the_budgets_come_from_the_adr_rows() -> None:
    """[if] the ADR table is read [then] L2, L4 and L12 get their acceptable column in ms, [else stop]."""
    assert bench.read_budgets() == {"L2": 1000.0, "L4": 1000.0, "L12": 1000.0}


def test_the_users_data_dir_is_untouched(run: dict) -> None:
    """[if] MDT_DATA_DIR and OPENDJ_DATA_DIR name a dir [then] the bench leaves it and the variables unchanged, [else stop]."""
    assert run["unchanged"]
    assert run["env_after"] == dict.fromkeys(bench.DATA_DIR_ENVS, run["sentinel"])
