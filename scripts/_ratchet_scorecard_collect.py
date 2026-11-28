"""Collect GitHub Actions runs for the ratchet scorecard.

Split out of ``scripts.ratchet_scorecard`` to drop that file's total cyclomatic
complexity. Behaviour is unchanged; ``collect`` is re-exported from there.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor

from scripts.ratchet_scorecard import (
    NON_GATE_JOBS,
    PYTEST_JOBS,
    QUALITY_JOB,
    REPO,
    SLICE_H,
    WORKFLOWS,
    Api,
    Collected,
    Head,
    UnreadLogs,
    _api_json,
    _branch_key,
    _e2e_required_for_run,
    _first_by_reason,
    _in_main_window,
    _is_main_report,
    _is_queue_draft,
    _iso,
    _job_log,
    _main_report_gaps,
    _main_report_job,
    _main_report_keys,
    _pull_labels,
    _run_pr_number,
    _selection_branches,
    _selection_logs,
    _skips_after_a_failure,
    guard_proof,
    judge_jobs,
    list_runs,
    read_zero_jobs,
    run_aggregate_verdict,
    run_gave_verdict,
    run_selection,
    runs_to_read,
    skipped_jobs,
    skips_behind_a_failure,
    unread_selections,
)


def _runs_in_window(api: Api, since: dt.datetime, until: dt.datetime) -> list[tuple[str, dict]]:
    raw: list[tuple[str, dict]] = []
    start = since.replace(minute=0, second=0, hour=since.hour - since.hour % SLICE_H)
    while start <= until:
        for workflow in WORKFLOWS:
            raw += [(workflow, r) for r in list_runs(api, workflow, start)]
        start += dt.timedelta(hours=SLICE_H)
    # The listing selects by creation time, so a run created in the window can finish after
    # it; its verdict belongs to the next window, never to both.
    return [(w, r) for w, r in raw if since <= _iso(r["created_at"]) and _iso(r["updated_at"]) <= until]


def _restrict_to_finished_shas(
    raw: list[tuple[str, dict]], finished_since: dt.datetime | None
) -> list[tuple[str, dict]]:
    # The look-behind exists to catch the runs of a sha whose verdict lands in the window, so
    # a sha with nothing finishing from `finished_since` on is never read: its jobs would cost
    # API calls and could belong to no window being scored.
    if finished_since is None:
        return raw
    live = {r["head_sha"] for _, r in raw if finished_since <= _iso(r["updated_at"])}
    return [(w, r) for w, r in raw if r["head_sha"] in live]


def _wanted_runs(raw: Sequence[tuple[str, dict]]) -> list[tuple[str, dict]]:
    return [
        (w, r)
        for w, r in raw
        if r["event"] == "pull_request"
        or (r["event"] == "push" and r["head_branch"] == "main" and r["conclusion"] != "cancelled")
    ]


def _pr_numbers(wanted: Sequence[tuple[str, dict]]) -> set[int]:
    pr_numbers: set[int] = set()
    for _, run in wanted:
        if run["event"] != "pull_request":
            continue
        if (number := _run_pr_number(run)) is not None:
            pr_numbers.add(number)
    return pr_numbers


def _log_jobs_to_read(jobs: Mapping[int, list[dict]], main_reports: set[int]) -> list[dict]:
    return [
        j
        for run_id, js in jobs.items()
        for j in js
        if (
            j["conclusion"] == "failure"
            and j["name"].split(" (")[0] not in NON_GATE_JOBS
            and j["name"].split(" (")[0] in PYTEST_JOBS | {QUALITY_JOB}
        )
        or (run_id in main_reports and _main_report_job(j))
    ]


def collect(
    api: Api,
    since: dt.datetime,
    until: dt.datetime,
    workers: int = 8,
    main_window: tuple[dt.datetime, dt.datetime] | None = None,
    finished_since: dt.datetime | None = None,
) -> Collected:
    raw = _restrict_to_finished_shas(_runs_in_window(api, since, until), finished_since)
    wanted = _wanted_runs(raw)
    pr_labels = _pull_labels(api, _pr_numbers(wanted))
    # A cancelled main push leaves no report, and its per-sha concurrency group means no
    # rerun replaces it. The quality gate measures main's whole tree against the committed
    # baseline, so a later main push that did report covers it; one with none after it is
    # a gap.
    cancelled_main = [
        r for w, r in raw if _is_main_report(w, r) and r["head_branch"] == "main" and r["conclusion"] == "cancelled"
    ]
    failed = runs_to_read(wanted)

    def jobs_of(item: tuple[str, dict]) -> tuple[int, list[dict]]:
        run = item[1]
        body = _api_json(api, f"repos/{REPO}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100")
        return run["id"], body["jobs"]

    with ThreadPoolExecutor(workers) as pool:
        jobs = dict(pool.map(jobs_of, failed))

    # A skip after an in-job failure is only the failure's shadow if the workflow that ran
    # proves the step has no condition of its own. GitHub does not publish the merge commit a
    # pull_request run executed, so the proof is what its head and base revisions agree on
    # (`guard_proof`); a push run reads its own head. Read once per such run, and only where a
    # shadow is even possible. A refused or unparseable file leaves the entry at None, and that
    # run is then reported as unproven skip evidence (`guard_unread`), never a silent skip.
    shadow_runs = {r["id"]: (w, r) for w, r in failed if any(_skips_after_a_failure(j) for j in jobs.get(r["id"], []))}

    def guards_of(item: tuple[str, dict]) -> tuple[int, dict[str, dict[str, bool]] | None]:
        workflow, run = item
        return run["id"], guard_proof(api, workflow, run)

    with ThreadPoolExecutor(workers) as pool:
        step_guards = dict(pool.map(guards_of, shadow_runs.values()))

    main_reports = {r["id"] for w, r in wanted if _is_main_report(w, r)}
    log_jobs = _log_jobs_to_read(jobs, main_reports)

    unread_logs = UnreadLogs()
    with ThreadPoolExecutor(workers) as pool:
        logs = dict(pool.map(lambda j: _job_log(api, j, unread_logs), log_jobs))

    verdicts = {run["id"]: judge_jobs(jobs.get(run["id"], []), logs) for _, run in wanted}
    selection = _selection_logs(api, wanted, jobs, verdicts, logs, workers, unread_logs)
    logs = {**logs, **selection}
    consulted = _selection_branches(wanted, verdicts)

    heads: list[Head] = []
    main_red: Counter[str] = Counter()
    unreadable = 0
    main_unread = 0
    guard_unreads = 0
    log_ids = {j["id"] for j in log_jobs}
    reported: list[dt.datetime] = []
    for workflow, run in wanted:
        red, measured, missing, unread_jobs = verdicts[run["id"]]
        measured = measured and run_gave_verdict(run["conclusion"], jobs.get(run["id"], []))
        unreadable += missing
        if run["event"] == "push":
            report_unread = sum(
                j["id"] in log_ids and _main_report_job(j) and not logs.get(j["id"]) for j in jobs.get(run["id"], [])
            )
            # Only ci.yml holds the quality job; an e2e.yml main push's jobs are never read.
            gaps = _main_report_gaps(jobs.get(run["id"], []), red) if _is_main_report(workflow, run) else 0
            if _is_main_report(workflow, run) and not (missing or report_unread or gaps):
                reported.append(_iso(run["created_at"]))
            # Main's reds are counted for the scored window only, never its look-behind.
            if _in_main_window(run, main_window):
                main_red.update(red | _main_report_keys(jobs.get(run["id"], []), logs))
                unreadable += report_unread + gaps
                main_unread += missing + report_unread + gaps
            continue
        skipped = skipped_jobs(jobs.get(run["id"], []))
        # The workflow that ran could not be read, so a skip behind a failure in the same job
        # cannot be told from one whose own `if:` was false. The run's skip evidence is
        # unproven: count it and leave the run unmeasured rather than reading it as independent.
        guard_unread = run["id"] in step_guards and step_guards[run["id"]] is None
        if guard_unread:
            measured = False
            guard_unreads += 1
        # A shard's unread or missing selection report would read as "ran no modules", so it
        # is an unread log like any other: it fails the window rather than dropping a clear.
        failed_logs = logs if _branch_key(run) in consulted else {}
        sel_missing = unread_selections(jobs.get(run["id"], []), selection, failed_logs)
        unreadable += sel_missing
        missing += sel_missing
        # A selection report is read from the pytest job's own log, so losing it loses a
        # pytest shard's evidence exactly as an unread failure log does: the run gave no
        # verdict, so the head leaves every count instead of scoring the reds it did name.
        lost_jobs = set(unread_jobs)
        if sel_missing:
            measured = False
            lost_jobs |= PYTEST_JOBS
        needed = sum(j["id"] in log_ids or j["id"] in selection for j in jobs.get(run["id"], []))
        heads.append(
            Head(
                workflow,
                _branch_key(run),
                run["head_sha"],
                _iso(run["updated_at"]),
                red,
                measured,
                skipped,
                needed,
                missing,
                run_selection(jobs.get(run["id"], []), logs),
                _is_queue_draft(run),
                run["conclusion"] == "cancelled",
                _iso(run["created_at"]),
                run["id"],
                status=run.get("status"),
                conclusion=run.get("conclusion"),
                unread_jobs=frozenset(lost_jobs),
                zero_jobs=read_zero_jobs(run, jobs),
                aggregate=run_aggregate_verdict(jobs.get(run["id"], [])),
                guard_unread=guard_unread,
                e2e_required=_e2e_required_for_run(workflow, run, pr_labels),
                skipped_behind_failure=skips_behind_a_failure(jobs.get(run["id"], []), step_guards.get(run["id"])),
            )
        )
    uncovered = sum(
        _in_main_window(r, main_window) and not any(t > _iso(r["created_at"]) for t in reported) for r in cancelled_main
    )
    unreadable += uncovered
    main_unread += uncovered
    return Collected(
        heads,
        main_red,
        len(wanted),
        unreadable,
        len(log_jobs),
        main_unread,
        guard_unreads,
        unread_logs.counts(),
        _first_by_reason(unread_logs.entries),
    )
