"""DL-2 (#9429): set_layout_size and reset_layout CLI parity with the bus and mirror.

[if] parse builds wrong commands or refuses in-range px [then ⛔] agents cannot drive layout.
[if] out-of-range px does not name 220..520 [then ⛔] the refusal is not actionable.
[if] catalog observes drift from prefs constants [then ⛔] Python and TS can disagree silently.

The page model here is conftest ``PerformancePage``; browser proof lives in
``layout-regions.test.mjs`` and ``performance-ipc.test.mjs``.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.catalog import VERBS
from apps.opendj_cli.confirm import checks_for, verdict
from apps.opendj_cli.kinds import LAYOUT_REGION_BOUNDS
from apps.opendj_cli.verbs import InvocationError, parse_invocation
from tests.opendj_cli import ts_contract
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401
from tests.opendj_cli.test_cli_end_to_end import SETTLE_CONFIRM, _argv, _await_mirror

REPO_ROOT = Path(__file__).resolve().parents[2]
PREFS_SVELTE = REPO_ROOT / "apps/webui/frontend/src/lib/rb/prefs.svelte.ts"


def test_parse_invocation_builds_set_layout_size_and_reset_layout() -> None:
    assert parse_invocation(["set_layout_size", "browser.tree", "300"]).command == {
        "type": "set_layout_size",
        "region": "browser.tree",
        "px": 300,
    }
    assert parse_invocation(["set_layout_size", "region=browser.tree", "px=400"]).command == {
        "type": "set_layout_size",
        "region": "browser.tree",
        "px": 400,
    }
    assert parse_invocation(["reset_layout"]).command == {"type": "reset_layout"}
    assert parse_invocation(["reset_layout", "browser.tree"]).command == {
        "type": "reset_layout",
        "region": "browser.tree",
    }


def test_refusals_name_range_or_region_domain() -> None:
    for tokens in (
        ["set_layout_size", "region=browser.tree", "px=9999"],
        ["set_layout_size", "browser.tree", "219"],
        ["set_layout_size", "browser.tree", "521"],
        ["set_layout_size", "browser.tree", "300.5"],
    ):
        with pytest.raises(InvocationError, match=r"220\.\.520"):
            parse_invocation(tokens)
    with pytest.raises(InvocationError, match=r"browser\.tree"):
        parse_invocation(["set_layout_size", "region=browser.nope", "px=300"])


def test_cli_refuses_before_engine_with_missing_lock(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.lock"
    code = main(["--lock", str(missing), "set_layout_size", "region=browser.tree", "px=9999"])
    assert code == EXIT_FAILED
    err = capsys.readouterr().err
    assert "220..520" in err


def test_catalog_observe_and_verdict_against_layout_mirror() -> None:
    verb = VERBS["set_layout_size"]
    command = parse_invocation(["set_layout_size", "browser.tree", "300"]).command
    checks = checks_for(verb, command)
    assert len(checks) == 1
    assert checks[0].path == ("layout", "regions", "browser.tree", "px")
    good = {
        "layout": {
            "regions": {"browser.tree": {"px": 300}},
        }
    }
    assert verdict(checks, good)[0] == "confirmed"
    bad = {
        "layout": {
            "regions": {"browser.tree": {"px": 220}},
        }
    }
    assert verdict(checks, bad)[0] == "unconfirmed"
    assert "layout" in ts_contract.mirror_top_level_keys()


def test_prefs_constants_match_catalog_and_defaults() -> None:
    text = PREFS_SVELTE.read_text(encoding="utf-8")
    min_m = re.search(r"PLAYLIST_TREE_WIDTH_MIN = (\d+)", text)
    max_m = re.search(r"PLAYLIST_TREE_WIDTH_MAX = (\d+)", text)
    def_m = re.search(r"PLAYLIST_TREE_WIDTH_DEFAULT = (\d+)", text)
    assert min_m and max_m and def_m
    low, high = int(min_m.group(1)), int(max_m.group(1))
    default_px = int(def_m.group(1))

    assert LAYOUT_REGION_BOUNDS["browser.tree"] == (low, high)
    assert default_px == 300


def test_set_then_reset_updates_ui_mirror(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    page = engine.page()
    page.start()
    try:
        assert (
            main(_argv(engine, "--settle", SETTLE_CONFIRM, "set_layout_size", "browser.tree", "400")) == EXIT_CONFIRMED
        )
        _await_mirror(
            page,
            lambda m: m.get("layout", {}).get("regions", {}).get("browser.tree", {}).get("px") == 400,
            "layout.regions.browser.tree.px == 400 after set_layout_size",
        )
        out = capsys.readouterr().out
        assert "layout.regions.browser.tree.px == 400" in out

        assert main(_argv(engine, "--settle", SETTLE_CONFIRM, "reset_layout", "browser.tree")) == EXIT_CONFIRMED
        baseline = page.publishes_started()
        page.wait_for_publish_after(baseline, "reset_layout mirror refresh")
        response = httpx.get(f"{page.base_url}/api/v1/state/ui-mirror", timeout=5.0)
        assert response.status_code == 200
        px = response.json()["layout"]["regions"]["browser.tree"]["px"]
        assert px == 300
    finally:
        page.stop()
