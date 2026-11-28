"""scripts/ratchet_scorecard.py: gate keys, classes, fix kinds, scoring and verdicts.

The quality line and the pytest summary line are copied from real ci.yml job logs
(quality job 116355559982 and a pytest fast lane shard, Thu 15 Oct 2026).
"""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from scripts import ratchet_scorecard as rs
from tests.scripts.ratchet_scorecard_helpers import (
    RATCHET_MODULE,
    REPO_ROOT,
    T0,
    _actions_replay,
    _complete,
    _fake_gh,
    _fake_gh_bad_body,
    _fake_gh_bad_version,
    _gate,
    _gh_api_child,
    _head,
    _job,
    _main_api,
    _posix_fake_gh,
    _read_through_fake_gh,
    _scoping_api,
    _scoping_fix_files,
)


def test_a_head_red_on_behavior_in_the_other_workflow_is_not_sole_red() -> None:
    e2e = rs.Head("e2e.yml", "a", "s1", T0, frozenset({"e2e:smoke"}), True)
    heads = [_head("a", "s1", 0, "quality:ruff.style"), e2e, _head("a", "s2", 3)]
    gate = rs.score(heads, {}, lambda a, b: [], T0 + dt.timedelta(hours=10))["quality:ruff.style"]
    assert (gate.sole_red_heads, gate.held_hours) == (0, 0.0)
    # Control: without the e2e red the same head is sole red and charges its 3 h.
    gate = rs.score(_complete(heads[::2]), {}, lambda a, b: [], T0 + dt.timedelta(hours=10))["quality:ruff.style"]
    assert (gate.sole_red_heads, gate.held_hours) == (1, 3.0)


def test_a_later_head_without_the_red_workflow_does_not_clear_it() -> None:
    e2e = rs.Head("e2e.yml", "a", "s1", T0, frozenset({"e2e:smoke"}), True)
    gate = rs.score([e2e, _head("a", "s1", 0), _head("a", "s2", 3)], {}, lambda a, b: [], T0 + dt.timedelta(hours=10))[
        "e2e:smoke"
    ]
    assert (gate.unresolved, sum(gate.fixes.values())) == (1, 0)


def test_a_gate_red_only_on_main_is_still_scored() -> None:
    scores = rs.score([], {"quality:ruff.style": 2}, lambda a, b: [], T0)
    assert scores["quality:ruff.style"].red_on_main == 2


def test_gh_missing_from_path_fails_loud(tmp_path: Path) -> None:
    """Run the real entry point in a child whose PATH holds no gh."""
    proc = subprocess.run(
        [sys.executable, "-c", "from scripts import ratchet_scorecard as rs; rs._gh_api('rate_limit')"],
        cwd=REPO_ROOT,
        env={"PATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "gh is not on PATH" in proc.stderr


@_posix_fake_gh
def test_a_job_log_is_read_with_its_escape_sequences(tmp_path: Path) -> None:
    """A colored log is refused by `gh api` unless the escapes are kept, and the refusal is read
    as an unreadable log: on main every such log voided the window it belonged to."""
    log_body, json_body = _read_through_fake_gh(_fake_gh(tmp_path, "2.97.0").parent)
    # The log carries the escapes, so it must be asked for with the flag. The body then comes
    # back with the control bytes stripped before any parser sees it (the merged stripper), so
    # the text survives and the escape does not.
    assert "--allow-escape-sequences" in log_body.split()
    assert "red" in log_body
    assert "\x1b" not in log_body
    # Control: a JSON body keeps gh's own protection against control bytes.
    assert "--allow-escape-sequences" not in json_body.split()


@_posix_fake_gh
def test_a_gh_older_than_the_flag_fails_instead_of_reading_unflagged(tmp_path: Path) -> None:
    """`--allow-escape-sequences` arrives with gh 2.97.0, while scripts/gh_version_guard.py still
    permits 2.64.0 upward for `--slurp`. An older gh's unflagged job-log request is refused by gh's
    own escape guard and reads as an unreadable log -- which voids the window, the very defect this
    flag fixes -- so that gh is an explicit version error and the request is never made."""
    proc = _gh_api_child(_fake_gh(tmp_path, "2.96.0").parent, "rs._gh_api('repos/o/r/actions/jobs/7/logs')")
    assert proc.returncode != 0
    # Named: the measured version, the version that has the flag, and what to do about it.
    assert "gh 2.96.0" in proc.stderr
    assert "2.97.0" in proc.stderr
    assert "Upgrade gh" in proc.stderr
    # The defective request was not made: the fake echoes its argv, and none reached it.
    assert "actions/jobs/7/logs" not in proc.stdout


@_posix_fake_gh
def test_a_gh_that_cannot_be_measured_fails_rather_than_guessing(tmp_path: Path) -> None:
    """A `--version` that fails or will not parse cannot say whether the flag exists, and the
    unflagged read is the defect: that is an explicit error, not a silent fall-back."""
    for fake_name in ("failing", "unparsable"):
        directory = tmp_path / fake_name
        directory.mkdir()
        _fake_gh_bad_version(directory, mode=fake_name)
        proc = _gh_api_child(directory, "rs._gh_api('repos/o/r/actions/jobs/7/logs')")
        assert proc.returncode != 0
        assert "--version" in proc.stderr
        assert "unreadable log" in proc.stderr
        assert "actions/jobs/7/logs" not in proc.stdout


@_posix_fake_gh
def test_an_older_gh_still_reads_the_paths_that_do_not_need_the_flag(tmp_path: Path) -> None:
    """The 2.97.0 requirement is this read's, not the shared floor's: a JSON body on the same gh
    is read as before, so a scorecard on 2.64-2.96 still scores everything but job logs."""
    body = _gh_api_child(_fake_gh(tmp_path, "2.96.0").parent, "print(rs._gh_api('repos/o/r/runs?per_page=1'))")
    assert body.returncode == 0, body.stderr


@_posix_fake_gh
def test_an_undecodable_log_is_a_collection_failure_not_a_rewritten_key(tmp_path: Path) -> None:
    """`errors="replace"` rewrote invalid UTF-8 into U+FFFD before `failed_identities` parsed it,
    which can mint or mangle a gate key from bytes no run printed. The read is strict instead, and
    the failure is explicit: strict decoding, and a `GhReadError` no unreadable-log fallback takes."""
    directory = tmp_path / "undecodable"
    directory.mkdir()
    _fake_gh_bad_body(directory)
    proc = _gh_api_child(directory, "print(rs._gh_api('repos/o/r/actions/jobs/7/logs'))")
    assert proc.returncode != 0
    assert "not valid UTF-8" in proc.stderr
    assert "actions/jobs/7/logs" in proc.stderr
    # The decode error is propagated, position and all, rather than swallowed into a body.
    assert "at byte " in proc.stderr
    assert "FAILED" not in proc.stdout


def test_a_read_this_run_cannot_make_never_counts_as_an_unreadable_log() -> None:
    """The fallback is `except RuntimeError` -> None, and an unreadable log voids the window. A
    refused flag or a decode failure must therefore escape it, or the window goes on being voided
    for a reason the run could have named."""
    job = _job(rs.QUALITY_JOB, "failure", 7)
    with pytest.raises(rs.GhReadError):
        rs._job_log(lambda _path: (_ for _ in ()).throw(rs.GhReadError("gh 2.96.0 cannot read a job log")), job)

    # Control: an ordinary refusal (an expired log's 404) is still an unreadable log.
    def refused(_path: str) -> str:
        raise RuntimeError("gh api ... failed: 404 Not Found")

    assert rs._job_log(refused, job) == (7, None)


def test_a_gating_job_that_timed_out_leaves_the_run_unmeasured() -> None:
    red, measured, _, _ = rs.judge_jobs([_job("Bundle budgets", "timed_out")], {})
    assert (red, measured) == (frozenset(), False)
    # Control: the same job passing is a measured, clean verdict.
    assert rs.judge_jobs([_job("Bundle budgets", "success")], {})[:2] == (frozenset(), True)


def test_an_unknown_quality_line_is_unmeasured_and_never_demotable() -> None:
    log = "[quality] UNKNOWN: base_compare: no base\n"
    red, measured, _, _ = rs.judge_jobs([_job(rs.QUALITY_JOB, "failure", 7)], {7: log})
    assert (red, measured) == (frozenset({"quality-unknown:base_compare"}), False)
    gate = _gate("unmeasured", 9, sole=4)
    assert gate.verdict()[0] == "KEEP"


def test_repeated_reds_before_one_green_count_one_fix() -> None:
    heads = _complete([_head("a", f"s{i}", i, "quality:ruff.style") for i in range(3)] + [_head("a", "g", 3)])
    calls: list[tuple[str, str]] = []

    def files(red: str, fix: str) -> list[str]:
        calls.append((red, fix))
        return ["private-path-redacted"]

    gate = rs.score(heads, {}, files, T0 + dt.timedelta(hours=10))["quality:ruff.style"]
    assert (sum(gate.fixes.values()), calls) == (1, [("s2", "g")])


def test_a_sha_missing_its_e2e_verdict_is_never_scored() -> None:
    """A superseded sha whose e2e run was cancelled has only half a verdict, so it adds no
    branch, hold or fix: three of them with paperwork fixes must not make AFTER-MERGE. The gate
    it could have moved is listed UNKNOWN instead of taking a verdict from the rest."""
    heads = [_head(b, "s1" + b, 0, "quality:ruff.style") for b in "abc"]
    heads += [_head(b, "s2" + b, 3) for b in "abc"]
    half = rs.score(heads, {}, lambda a, b: [".planning/x.md"], T0 + dt.timedelta(hours=10))["quality:ruff.style"]
    assert (len(half.branches), half.red_heads, half.sole_red_heads, sum(half.fixes.values())) == (0, 0, 0, 0)
    assert half.verdict()[0] == "UNKNOWN"
    # Control: with their e2e verdicts the same shas are scored, sole red, cleared by paperwork.
    gate = rs.score(_complete(heads), {}, lambda a, b: [".planning/x.md"], T0 + dt.timedelta(hours=10))[
        "quality:ruff.style"
    ]
    assert (gate.sole_red_heads, dict(gate.fixes)) == (3, {"paperwork": 3})


def test_a_trunk_telemetry_job_is_not_a_gate() -> None:
    """The real job name carries a suffix; it is matched after normalizing."""
    job = {"id": 1, "name": "Trunk quarantined tests (list)", "conclusion": "failure", "steps": []}
    assert rs.judge_jobs([job], {})[:2] == (frozenset(), True)


def test_a_run_with_no_verdict_is_never_read_as_green() -> None:
    assert not rs.run_gave_verdict("startup_failure", [])
    assert not rs.run_gave_verdict("action_required", [])
    assert not rs.run_gave_verdict("failure", [])
    # Controls: a passing run, and a failed run whose jobs can be judged.
    assert rs.run_gave_verdict("success", [])
    assert rs.run_gave_verdict("failure", [_job("Bundle budgets", "failure")])


def test_the_headline_counts_one_verdict_per_head_across_workflows() -> None:
    """ci.yml red on a ratchet and e2e.yml red on behavior, same sha: one red head, not ratchet-only."""
    e2e = rs.Head("e2e.yml", "a", "s1", T0, frozenset({"e2e:smoke"}), True)
    assert rs.head_summary([_head("a", "s1", 0, "quality:ruff.style"), e2e]) == (1, 0)
    # Control: with a green e2e verdict the same head is ratchet-only.
    assert rs.head_summary(_complete([_head("a", "s1", 0, "quality:ruff.style")])) == (1, 1)


def test_a_window_with_no_full_measured_verdict_is_unknown_not_an_empty_scorecard() -> None:
    at = dt.datetime(2026, 10, 15, tzinfo=dt.UTC)

    def sha(name: str, *workflows: str, measured: bool = True) -> list[rs.Head]:
        return [rs.Head(w, "b", name * 40, at, frozenset(), measured) for w in workflows]

    def unknown(heads: list[rs.Head]) -> str | None:
        return rs.unmeasured_window(rs.Collected(heads, Counter(), len(heads), 0, 0))

    assert unknown(sha("a", *rs.WORKFLOWS, measured=False))
    assert unknown([])
    # Every sha with a measured ci.yml but its e2e.yml cancelled: nothing can be scored.
    assert unknown(sha("a", "ci.yml") + sha("b", "ci.yml"))
    # A full verdict outside the window does not make the window measured.
    window = (at + dt.timedelta(hours=1), at + dt.timedelta(hours=2))
    assert rs.unmeasured_window(rs.Collected(sha("c", *rs.WORKFLOWS), Counter(), 2, 0, 0), window)
    # Control: one sha with a measured verdict from every workflow can be scored.
    assert unknown(sha("a", "ci.yml") + sha("c", *rs.WORKFLOWS)) is None


def test_unread_logs_are_scoped_to_the_branch_that_holds_them() -> None:
    """An unread PR log no longer voids the window: it drops out of the counts of the gates
    its own branch was red on. A look-ahead head outside the window scopes nothing, and a main
    log still voids the window because no PR head can stand in for main's red count."""
    window = (T0, T0 + dt.timedelta(hours=2))
    good = _complete([_head("a", "s1", 1, "quality:ruff.style")])
    unread = [
        rs.Head(
            w,
            "b",
            "t1",
            T0 + dt.timedelta(hours=1),
            frozenset({"quality:ruff.style"}) if w == "ci.yml" else frozenset(),
            False,
            frozenset(),
            1,
            1,
        )
        for w in rs.WORKFLOWS
    ]
    late = [
        rs.Head(h.workflow, h.branch, h.sha, h.at + dt.timedelta(hours=5), h.red, h.measured, h.skipped, 1, 1)
        for h in unread
    ]

    def unknown(heads: list[rs.Head], main_unread: int = 0) -> str | None:
        return rs.unmeasured_window(rs.Collected(heads, Counter(), len(heads), 1, 0, main_unread), window)

    assert unknown(good + unread) is None
    assert rs.unread_scopes(good + unread, window) == {"quality:ruff.style": 1}
    assert rs.unread_scopes(good + late, window) == {}
    assert unknown(good + unread, main_unread=1) == "1 main pytest/quality job log(s) in the window were unreadable"


def test_one_unreadable_pr_log_no_longer_voids_the_window() -> None:
    """The old rule failed the whole day on one unread PR log. It now narrows to the gates that
    log's branch was red on, so readable reds elsewhere are still scored; a window with no
    measured head at all is still an outage."""
    window = (T0, T0 + dt.timedelta(hours=2))
    read = [
        rs.Head(
            w,
            "b",
            "t1",
            T0 + dt.timedelta(hours=1),
            frozenset({"quality:ruff.style"}),
            True,
            frozenset(),
            1,
            0,
        )
        for w in rs.WORKFLOWS
    ]
    unread = [
        rs.Head(w, "c", "u1", T0 + dt.timedelta(hours=1), frozenset(), False, frozenset(), 1, int(w == "ci.yml"))
        for w in rs.WORKFLOWS
    ]

    def unknown(heads: list[rs.Head]) -> str | None:
        return rs.unmeasured_window(rs.Collected(heads, Counter(), len(heads), 1, 3), window)

    assert unknown(read + unread) is None
    # Control: with every log read, the same window is scored.
    assert unknown(read) is None
    # A window where nothing measured a verdict is still an outage, not an empty scorecard.
    assert unknown(unread) is not None


def test_an_unread_selection_report_leaves_the_head_out_of_every_count() -> None:
    """A consulted shard whose selection report cannot be read is an unread log: a head that
    lost one has no verdict, so it leaves every count and the family it lost reads UNKNOWN.
    Left measured, the same head's named quality red is scored as a sole red and the pytest
    gate reads WARN on the other branches' evidence alone."""
    window = (T0, T0 + dt.timedelta(hours=2))

    def scores(report: str) -> tuple[dict[str, rs.GateScore], rs.Collected]:
        data = rs.collect(_scoping_api(report), *window, workers=1)
        return rs.score(data.heads, data.main_red, _scoping_fix_files, window[1], window=window), data

    read, decided = scores("2026-10-15T06:30:00.0000000Z PR TEST SELECTION: shard 1 of 5 runs mode=FULL\n")
    # Control: with the report read the head is measured, so the pytest gate is decidable and
    # reads WARN on its held reds, and the quality red the same head named is scored.
    assert (rs.unmeasured_heads(decided.heads, window), read["pytest:" + RATCHET_MODULE].verdict()[0]) == (0, "WARN")
    assert read["quality:complexity.blocks_over_limit"].red_heads == 1
    lost, data = scores("2026-10-15T06:30:00.0000000Z 12 passed in 3.1s\n")  # report gone
    # One head in the window no longer has a measured verdict from every workflow.
    assert rs.unmeasured_heads(data.heads, window) == 1
    assert rs.unmeasured_window(data, window) is None  # the other branches still scored
    gate = lost["pytest:" + RATCHET_MODULE]
    assert (gate.blind_heads, gate.verdict()[0]) == (1, "UNKNOWN")
    # It leaves every count: the quality red it named is neither scored nor demotable.
    quality = lost["quality:complexity.blocks_over_limit"]
    assert (quality.red_heads, quality.blind_heads, quality.verdict()[0]) == (0, 1, "UNKNOWN")


def test_report_totals_count_only_heads_with_a_full_verdict() -> None:
    """A ci-only red head (its e2e run cancelled) is not scored, so the headline skips it too."""
    half = [_head("a", "s1", 0, "quality:ruff.style")]
    assert (rs.head_summary(half), len(rs.owned_shas(half, None))) == ((0, 0), 0)
    # Control: with its e2e verdict it is one red head, red on ratchets alone.
    assert (rs.head_summary(_complete(half)), len(rs.owned_shas(_complete(half), None))) == ((1, 1), 1)


def test_every_red_gets_the_same_fix_horizon() -> None:
    """A fix 30 h after its red is past a one-day horizon wherever the red fell in the window."""
    heads = _complete([_head("a", "s1", 0, "quality:ruff.style"), _head("a", "s2", 30)])
    heads += _complete([_head("b", "t1", 0, "quality:ruff.style"), _head("b", "t2", 20)])
    end = T0 + dt.timedelta(hours=48)
    gate = rs.score(heads, {}, lambda a, b: [".planning/x.md"], end, horizon=dt.timedelta(days=1))["quality:ruff.style"]
    assert (gate.unresolved, dict(gate.fixes)) == (1, {"paperwork": 1})
    # Control: with no horizon both fixes count.
    gate = rs.score(heads, {}, lambda a, b: [".planning/x.md"], end)["quality:ruff.style"]
    assert (gate.unresolved, dict(gate.fixes)) == (0, {"paperwork": 2})


def test_heads_left_unscored_for_want_of_a_full_verdict_are_counted() -> None:
    window = (T0, T0 + dt.timedelta(hours=2))
    heads = [_head("a", "s1", 1, "quality:ruff.style"), *_complete([_head("b", "t1", 1)])]
    heads += [_head("trunk-merge/pr-1/x", "q1", 1)]  # a queue draft is not a PR head
    assert rs.incomplete_heads(heads, window) == 1
    # Control: the same sha with its e2e verdict is complete.
    assert rs.incomplete_heads(_complete(heads[:1]), window) == 0


def test_measuring_steps_name_real_ci_steps() -> None:
    """A renamed test or ratchet step would make every run look skipped and clear nothing."""
    import yaml

    names = [
        step.get("name", "")
        for job in yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"].values()
        for step in job.get("steps", [])
    ]
    for prefix in rs.MEASURING_STEPS.values():
        assert sum(n.startswith(prefix) for n in names) >= 1, prefix
    assert not any(n.startswith("No such step") for n in names)  # control: the scan can miss


def test_daily_windows_tile_whatever_time_the_run_starts() -> None:
    """Runs fired at 05:21 one day and 05:36 or 04:10 the next score adjoining days."""
    day = dt.datetime(2026, 10, 16, 5, 21, tzinfo=dt.UTC)
    first = rs.scored_window(day, 1.0)
    assert first == (dt.datetime(2026, 10, 14, tzinfo=dt.UTC), dt.datetime(2026, 10, 15, tzinfo=dt.UTC))
    for late in (dt.timedelta(days=1, minutes=15), dt.timedelta(hours=22, minutes=49)):
        assert rs.scored_window(day + late, 1.0)[0] == first[1]
    # The window still ends at least LOOKAHEAD before the run, so every red gets its horizon.
    assert rs.scored_window(dt.datetime(2026, 10, 16, 0, 0, 1, tzinfo=dt.UTC), 1.0)[1] <= dt.datetime(
        2026, 10, 15, 0, 0, 1, tzinfo=dt.UTC
    )


def test_the_daily_run_reads_one_day_by_default() -> None:
    assert rs.DEFAULT_DAYS == 1.0


def test_a_run_that_skipped_the_gate_job_does_not_clear_it() -> None:
    """A failed `scope` skips the quality job: that run passed nothing, so it fixes nothing."""
    skipped = rs.skipped_jobs([_job(rs.QUALITY_JOB, "skipped"), _job("ci gate", "skipped")])
    assert skipped == {rs.QUALITY_JOB}
    red = _head("a", "s1", 0, "quality:ruff.style")
    later = rs.Head("ci.yml", "a", "s2", T0 + dt.timedelta(hours=3), frozenset(), True, skipped)
    gate = rs.score(_complete([red, later]), {}, lambda a, b: [".planning/x.md"], T0 + dt.timedelta(hours=10))
    assert (gate["quality:ruff.style"].unresolved, dict(gate["quality:ruff.style"].fixes)) == (1, {})
    # Control: the same later run with the quality job run and passed clears it.
    ran = rs.Head("ci.yml", "a", "s2", T0 + dt.timedelta(hours=3), frozenset(), True)
    gate = rs.score(_complete([red, ran]), {}, lambda a, b: [".planning/x.md"], T0 + dt.timedelta(hours=10))
    assert dict(gate["quality:ruff.style"].fixes) == {"paperwork": 1}


def test_a_step_skipped_after_an_earlier_failure_does_not_clear_its_red() -> None:
    """A Svelte-check failure skips the budget step behind it: the budget red is not fixed."""
    steps = [
        {"name": "Run Svelte checks", "conclusion": "failure"},
        {"name": "Bundle budgets", "conclusion": "skipped"},
    ]
    skipped = rs.skipped_jobs([{**_job("frontend", "failure"), "steps": steps}])
    assert skipped == {"frontend: Bundle budgets"}
    red = _head("a", "s1", 0, "frontend: Bundle budgets")
    later = rs.Head(
        "ci.yml", "a", "s2", T0 + dt.timedelta(hours=3), frozenset({"frontend: Run Svelte checks"}), True, skipped
    )
    gate = rs.score(_complete([red, later]), {}, lambda a, b: [".planning/x.md"], T0 + dt.timedelta(hours=10))
    assert gate["frontend: Bundle budgets"].unresolved == 1
    # Control: the budget step run and passed beside the Svelte failure does clear it.
    ran = rs.Head("ci.yml", "a", "s2", T0 + dt.timedelta(hours=3), frozenset({"frontend: Run Svelte checks"}), True)
    gate = rs.score(_complete([red, ran]), {}, lambda a, b: [".planning/x.md"], T0 + dt.timedelta(hours=10))
    assert dict(gate["frontend: Bundle budgets"].fixes) == {"paperwork": 1}
    # A pytest job whose test step never ran (setup failed) judged none of its tests.
    run = "Run fast pytest lane shard (full suite + coverage live in Full CI, on-demand)"
    pytest_steps = [{"name": "Setup Python", "conclusion": "failure"}, {"name": run, "conclusion": "skipped"}]
    test_job = next(iter(rs.PYTEST_JOBS))
    assert test_job in rs.skipped_jobs([{**_job(test_job, "failure"), "steps": pytest_steps}])
    # Controls: a pytest job that ran its tests, failing one module and skipping an upload
    # and a ledger download, still judged every other module.
    ancillary = [
        {"name": "Download the main-side durations ledger", "conclusion": "skipped"},
        {"name": run, "conclusion": "failure"},
        {"name": "Upload the PR test selection record (DEVOPS-20 escape measurement)", "conclusion": "skipped"},
    ]
    for conclusion in ("failure", "success"):
        assert test_job not in rs.skipped_jobs([{**_job(test_job, conclusion), "steps": ancillary}])
    # A job whose measuring step is not listed at all proves nothing ran: fail closed.
    assert test_job in rs.skipped_jobs([{**_job(test_job, "failure"), "steps": ancillary[:1]}])
    # A step its own `if:` skipped in a passing job did not judge its rule either.
    assert rs.skipped_jobs([{**_job("frontend", "success"), "steps": steps[1:]}]) == {"frontend: Bundle budgets"}


def test_an_unreadable_fix_blocks_every_demotion() -> None:
    """Three paperwork fixes beside twenty unreadable ones are not evidence for AFTER-MERGE."""
    assert _gate("ratchet", 9, sole=1, paperwork=3, unreadable=20).verdict()[0] == "KEEP"
    assert _gate("ratchet", 9, sole=4, code=1, tests=2, unreadable=1).verdict()[0] == "KEEP"
    # Controls: without them the same gates demote, and code fixes still read as a catch.
    assert _gate("ratchet", 9, sole=1, paperwork=3).verdict()[0] == "AFTER-MERGE"
    assert _gate("ratchet", 9, sole=4, code=1, tests=2).verdict()[0] == "WARN"
    assert "product code" in _gate("ratchet", 9, sole=4, code=3, unreadable=1).verdict()[1]


def test_a_success_on_a_branch_with_a_red_has_its_jobs_read() -> None:
    """A docs-only success skips the quality job and still concludes success, so its jobs are
    read whenever it could clear a red; a success on a branch with no red is not."""

    def run(n: int, branch: str, conclusion: str, event: str = "pull_request") -> tuple[str, dict]:
        return "ci.yml", {
            "id": n,
            "head_branch": branch,
            "head_repository": {"full_name": rs.REPO},
            "conclusion": conclusion,
            "event": event,
        }

    wanted = [
        run(1, "a", "failure"),
        run(2, "a", "success"),
        run(3, "b", "success"),
        run(4, "main", "failure", "push"),
        run(5, "main", "success", "push"),
    ]
    # A passing main push is read too: its report-only quality job can still log debt.
    assert sorted(r["id"] for _, r in rs.runs_to_read(wanted)) == [1, 2, 4, 5]
    # A failed main push is read once, and is a report: its quality job may have passed.
    assert [r["id"] for _, r in rs.runs_to_read(wanted)].count(4) == 1
    assert rs._is_main_report("ci.yml", wanted[3][1])
    # Control: a passing e2e main push has no quality job, so it is not read.
    assert rs.runs_to_read([("e2e.yml", wanted[4][1])]) == []


def test_a_passing_main_run_counts_the_debt_its_quality_job_logged() -> None:
    """Main runs the quality gate report-only, so its quality job passes while logging a
    REGRESSION. That debt is main's red on the gate, the signal a demoted gate is watched by."""
    calls: list[str] = []
    since, until = dt.datetime(2026, 10, 16, 11, 0, tzinfo=dt.UTC), dt.datetime(2026, 10, 16, 12, 0, tzinfo=dt.UTC)
    data = rs.collect(_main_api(calls), since, until, workers=1)
    assert dict(data.main_red) == {"quality:mypy.errors_tests": 1}
    assert (data.heads, data.unreadable_logs) == ([], 0)
    # Control: outside the scored main window, the same run adds nothing.
    later = (until, until + dt.timedelta(days=1))
    assert not rs.collect(_main_api([]), since, until, workers=1, main_window=later).main_red


def test_a_red_main_run_still_counts_its_report_only_quality_debt() -> None:
    """A main push red on an unrelated job still ran the quality gate report-only, so the
    debt its passing quality job logged is counted. Captured: ci.yml run 39004860947
    (Sat 17 Oct 2026), red, whose quality job logged a mypy.errors_tests regression."""
    since = dt.datetime(2026, 10, 17, 5, 0, tzinfo=dt.UTC)
    calls: list[str] = []
    data = rs.collect(_actions_replay("main-red", calls), since, since + dt.timedelta(hours=1), workers=1)
    assert dict(data.main_red) == {
        "pytest:<beyond tests>": 1,
        "pytest:tests/cloudsync/test_hub_deploy.py": 1,
        "quality:mypy.errors_tests": 1,
    }
    # The same push's e2e.yml run was red as well, so it is read; it has no quality job,
    # and that is no missing quality report.
    assert any("/runs/39004860989/" in c for c in calls)
    assert (data.unreadable_logs, data.main_unread_logs) == (0, 0)
