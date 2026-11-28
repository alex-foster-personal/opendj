"""Build timing/verdict contract tests for private-path-redacted (DEVOPS-04, #1505).

Split out of private-path-redacted (review round 4, P1:
"split the tests before crossing the size gate" -- that file crossed the
600-line file-size ratchet). This module owns `_run_build`'s timing-row
correlation, verdict recognition, and TIMING_BUDGET_S flagging contracts;
private-path-redacted keeps the rest of run.sh's contracts.

[if] a build's timing row is correlated, parsed, and budget-checked [then] the ledger reflects it correctly, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.scripts.dmg_smoke_harness import (
    run_smoke,
    setup_layout,
    success_env,
    write_gh_fixtures,
)

pytestmark = pytest.mark.requirement("DEVOPS-04")


def test_flag_on_slow_build_verdict(tmp_path: Path) -> None:
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    timing = paths["build_root"] / "DMG_SMOKE_TIMING_LOG"
    timing.write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=800 rc=0 verdict=FLAG_SOFT\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 0
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FLAG" in body
    assert "\n- result: PASS\n" not in body
    # The recipe's own measurement reached the ledger, not the wall clock.
    assert "build_s: 800 (verdict=FLAG_SOFT)" in body


def test_flag_on_slow_wrapper_even_when_the_recipe_reports_ok(tmp_path: Path) -> None:
    """[if] the full $HEADLESS invocation's wall time exceeds
    TIMING_BUDGET_S (setup work the recipe's own build_total timer never
    sees: checkout, uv sync, the frontend build, dmg-preflight) while
    `just dmg` itself still measures a fast, in-budget build_total with
    verdict=OK [then] the run still FLAGs -- checking only the narrower
    recipe-reported seconds would silently PASS a run that took too long
    end to end (review round 4, P1: "preserve the full headless wall time
    for flagging")."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_HEADLESS_SLEEP_S").write_text("3", encoding="utf-8")
    # An explicit low recipe-reported value, comfortably UNDER the budget
    # below on its own -- proving a flag can only come from the wrapper's
    # wall time (the sleep above), never from this number.
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=1 rc=0 verdict=OK\n",
        encoding="utf-8",
    )
    proc = run_smoke(
        home,
        paths,
        extra_env={**success_env(), "MDT_DMG_SMOKE_TIMING_BUDGET_S": "2"},
        force=True,
    )
    assert proc.returncode == 0
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FLAG" in body
    assert "\n- result: PASS\n" not in body
    # The recipe's own fast, in-budget measurement still reaches the
    # ledger's build_s display -- only the flag decision considers the
    # wrapper's wall time too.
    assert "build_s: 1 (verdict=OK)" in body


def test_build_timing_reads_the_line_the_real_recipe_writes(tmp_path: Path) -> None:
    """[if] the build appends the justfile's real `phase=build_total` line
    [then] the ledger carries that line's seconds and verdict, never UNKNOWN.
    Before the fix run.sh grepped `[TIMING] total=`, a stdout-only form that
    never reaches ops/logs/ship-dmg.log, so every real run read UNKNOWN."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 0
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "build_s: 60 (verdict=OK)" in body
    assert "verdict=UNKNOWN" not in body


def test_build_timing_ignores_a_previous_runs_line(tmp_path: Path) -> None:
    """[if] ship-dmg.log already holds an earlier run's FLAG_HARD line
    [then] this run reads only the line its own build appended."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    log_dir = paths["build_root"] / "ops" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "ship-dmg.log").write_text(
        "2025-12-31T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=3000 rc=0 verdict=FLAG_HARD\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 0
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "build_s: 60 (verdict=OK)" in body
    assert "result: PASS" in body
    assert "FLAG_HARD" not in body


def test_build_timing_fails_when_build_appends_no_line(tmp_path: Path) -> None:
    """[if] the build returns 0 but appends no correlated build_total line,
    with an earlier run's FLAG_HARD line sitting in the log [then] the run
    FAILS with verdict UNKNOWN_FAILED -- an unmeasured "successful" build is
    not a verified success, and the stale line's verdict/seconds are never
    reported as this run's (review round 4, P1: "fail when the new timing
    row is absent or malformed"; supersedes the pre-round-4 contract, which
    reported this exact shape as verdict=UNKNOWN with result: PASS)."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    log_dir = paths["build_root"] / "ops" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "ship-dmg.log").write_text(
        "2025-12-31T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=3000 rc=0 verdict=FLAG_HARD\n",
        encoding="utf-8",
    )
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text("", encoding="utf-8")
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "verdict=UNKNOWN_FAILED)" in body
    assert "FLAG_HARD" not in body
    assert "build_s: 3000" not in body


def test_build_timing_fails_on_an_unrecognized_verdict(tmp_path: Path) -> None:
    """[if] the build returns 0 and appends a correlated row whose verdict
    field is not one record_build_time.sh can actually produce [then] the
    run FAILS rather than publishing the garbage value as though it were a
    measured result (review round 4, P1: "fail when the new timing row is
    absent or malformed")."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=60 rc=0 verdict=GARBAGE\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "verdict=UNKNOWN_FAILED)" in body
    assert "GARBAGE" not in body


def test_build_timing_ignores_a_concurrent_runs_line_with_a_different_run_id(
    tmp_path: Path,
) -> None:
    """[if] a genuinely OTHER run's phase=build_total row lands in the shared
    BUILD_WORKTREE log AFTER this run's own correlated row -- the LAST line,
    the one a position-only ("whichever line is newest") filter would pick
    -- [then] this run still reads only the row carrying its OWN run_id, not
    the newer-but-foreign one (review round 4, P1: "correlate the timing row
    with this build")."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_EXTRA_TIMING_LOG").write_text(
        "2026-01-01T00:00:01Z run=just-dmg mode=direct run_id=some-other-run"
        " phase=build_total seconds=9999 rc=0 verdict=FLAG_HARD\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 0
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: PASS" in body
    assert "build_s: 60 (verdict=OK)" in body
    assert "9999" not in body
    assert "FLAG_HARD" not in body


def test_failed_build_does_not_double_the_failed_suffix(tmp_path: Path) -> None:
    """[if] the build fails after the real recipe's own EXIT trap already
    appended _FAILED to a parsed verdict (e.g. `verdict=OK_FAILED`) [then]
    run.sh's own failure handling does not append a second one -- publishing
    `verdict=OK_FAILED_FAILED` is not a real verdict (P2, PR #4481 review)."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_BUILD_FAIL").write_text("1", encoding="utf-8")
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=1393 rc=1 verdict=OK_FAILED\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "build_s: 1393 (verdict=OK_FAILED)" in body
    assert "OK_FAILED_FAILED" not in body


def test_failed_build_with_no_timing_line_still_gets_failed_suffix(tmp_path: Path) -> None:
    """[if] the build fails and no build_total line was ever appended (the
    build died before the recipe's trap could measure anything) [then] the
    default UNKNOWN verdict still gets exactly one _FAILED suffix -- the
    control for the test above, proving the guard skips the suffix only when
    one is already present, never unconditionally."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_BUILD_FAIL").write_text("1", encoding="utf-8")
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "verdict=UNKNOWN_FAILED)" in body


def test_failed_build_with_a_malformed_verdict_reports_unknown_not_the_garbage(
    tmp_path: Path,
) -> None:
    """[if] the build fails and its correlated row has a parseable seconds
    but an unrecognized verdict field [then] the ledger reports
    verdict=UNKNOWN_FAILED, never the malformed value carried through with a
    _FAILED suffix appended (e.g. GARBAGE_FAILED) -- the malformed-verdict
    check applies regardless of build_rc (review round 4, P2: "reject
    malformed verdicts on failed builds")."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_BUILD_FAIL").write_text("1", encoding="utf-8")
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=1393 rc=1 verdict=GARBAGE\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "verdict=UNKNOWN_FAILED)" in body
    assert "GARBAGE" not in body


def test_build_timing_fails_when_wrapper_succeeds_but_the_row_says_failed(
    tmp_path: Path,
) -> None:
    """[if] $HEADLESS returns 0 (the wrapper "succeeded") but the correlated
    row itself records rc=1 verdict=OK_FAILED [then] the run still FAILS --
    the row's own rc/verdict is authoritative, not the wrapper's exit
    status, which could diverge from what `just dmg` itself actually
    recorded (review round 4, P1: "reject failed timing verdicts when the
    wrapper returns zero")."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=60 rc=1 verdict=OK_FAILED\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "verdict=OK_FAILED)" in body
    assert "OK_FAILED_FAILED" not in body


def test_build_timing_fails_when_the_row_has_no_rc_field(tmp_path: Path) -> None:
    """[if] the build returns 0 and appends a correlated row with a
    parseable seconds and a recognized verdict but NO rc field at all
    [then] the run still FAILS -- accepting the row on verdict_recognized
    alone would let a row missing rc entirely publish a PASS the same way a
    missing seconds field already cannot (review round 4, P2: "require rc
    before accepting timing rows")."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=60 verdict=OK\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "verdict=UNKNOWN_FAILED)" in body


def test_build_timing_fails_when_rc_disagrees_with_the_verdict_suffix(
    tmp_path: Path,
) -> None:
    """[if] the build returns 0 and appends a correlated row whose rc=0 but
    whose verdict carries a _FAILED suffix (rc and verdict disagree -- a
    shape record_build_time.sh itself never produces) [then] the run still
    FAILS rather than trusting either field alone (review round 4, P2:
    "require rc before accepting timing rows")."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"], merge_count=60)
    (paths["build_root"] / "DMG_SMOKE_TIMING_LOG").write_text(
        "2026-01-01T00:00:00Z run=just-dmg mode=direct phase=build_total seconds=60 rc=0 verdict=OK_FAILED\n",
        encoding="utf-8",
    )
    proc = run_smoke(home, paths, extra_env=success_env(), force=True)
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "verdict=UNKNOWN_FAILED)" in body
