"""Review canary: score frozen seeded-defect fixtures through each lane's real model path.

Feeds `tests/fixtures/review_canary/` cases through `build_prompt`, the lane's
`review_with_*` call, and `parse_findings` with pinned CFG. Nothing is posted to
GitHub. Parent: issue #6017; corpus: issue #11414; runner: issue #11415.

Usage:
    uv run python -m scripts.review_canary <sol|grok|cursor|claude|all>
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

try:
    from scripts.review_gh import TriageError
except ModuleNotFoundError as exc:
    if exc.name == "scripts":
        raise SystemExit("uv run python -m scripts.review_canary") from None
    raise

from scripts import claude_review, sol_review, subscription_review
from scripts.review_lane import (
    Finding,
    blocking_overshoot_count,
    recall_score,
)
from scripts.review_prompt import CANARY_LANE_FENCES
from scripts.review_subscription import CURSOR_LANE, GROK_LANE

FIXTURE_ROOT = Path("tests/fixtures/review_canary")
CASE_DIRS = (
    "case1_5968_replay",
    "case2_rubric_sampler",
    "case3_clean_control",
)
LANE_SLUGS = ("sol", "grok", "cursor", "claude")


@dataclass(frozen=True)
class CaseInputs:
    name: str
    diff: str
    pr: str
    sha: str
    title: str
    body: str
    expect: dict[str, object]


@dataclass(frozen=True)
class CaseOutcome:
    lane: str
    case: str
    status: Literal["ok", "unknown"]
    caught: int | None
    planted: int | None
    overshoot: int | None
    detail: str | None = None


LaneRunner = Callable[[CaseInputs], list[Finding]]


def load_case(name: str, root: Path = FIXTURE_ROOT) -> CaseInputs:
    case_dir = root / name
    pr_doc = json.loads((case_dir / "pr.json").read_text(encoding="utf-8"))
    return CaseInputs(
        name=name,
        diff=(case_dir / "diff.patch").read_text(encoding="utf-8"),
        pr=str(pr_doc["pr"]),
        sha=str(pr_doc["head_sha"]),
        title=str(pr_doc["title"]),
        body=str(pr_doc.get("body") or ""),
        expect=json.loads((case_dir / "expect.json").read_text(encoding="utf-8")),
    )


def _sol_runner(_lane: str) -> LaneRunner:
    def run(case: CaseInputs) -> list[Finding]:
        return sol_review.review_diff(case.pr, case.sha, case.title, case.body, case.diff)

    return run


def _subscription_runner(lane_slug: str) -> LaneRunner:
    lane = GROK_LANE if lane_slug == "grok" else CURSOR_LANE

    def run(case: CaseInputs) -> list[Finding]:
        return subscription_review.review_diff(lane, case.pr, case.sha, case.title, case.body, case.diff)

    return run


def _claude_runner(_lane: str) -> LaneRunner:
    def run(case: CaseInputs) -> list[Finding]:
        return claude_review.review_diff(case.pr, case.sha, case.title, case.body, case.diff)

    return run


def lane_runner(slug: str) -> LaneRunner:
    if slug not in CANARY_LANE_FENCES:
        raise ValueError(f"unknown lane {slug!r}; expected one of {sorted(CANARY_LANE_FENCES)}")
    if slug == "sol":
        return _sol_runner(slug)
    if slug in {"grok", "cursor"}:
        return _subscription_runner(slug)
    if slug == "claude":
        return _claude_runner(slug)
    raise ValueError(f"unsupported lane {slug!r}")


def score_case(findings: list[Finding], expect: dict[str, object]) -> tuple[int, int, int]:
    must_flag = expect.get("must_flag") or []
    if not isinstance(must_flag, list):
        raise TriageError("expect.json must_flag must be a list")
    caught, planted = recall_score(findings, must_flag)
    overshoot = blocking_overshoot_count(findings, expect)
    return caught, planted, overshoot


def run_one(lane: str, case: CaseInputs, runner: LaneRunner | None = None) -> CaseOutcome:
    invoke = runner or lane_runner(lane)
    try:
        findings = invoke(case)
    except TriageError as exc:
        return CaseOutcome(
            lane=lane,
            case=case.name,
            status="unknown",
            caught=None,
            planted=None,
            overshoot=None,
            detail=str(exc),
        )
    caught, planted, overshoot = score_case(findings, case.expect)
    return CaseOutcome(
        lane=lane,
        case=case.name,
        status="ok",
        caught=caught,
        planted=planted,
        overshoot=overshoot,
    )


def format_outcome(outcome: CaseOutcome) -> str:
    if outcome.status == "unknown":
        reason = outcome.detail or "lane could not run"
        return f"[review-canary] {outcome.case} {outcome.lane}: UNKNOWN ({reason})"
    recall = f"{outcome.caught}/{outcome.planted}" if outcome.planted else "n/a"
    return f"[review-canary] {outcome.case} {outcome.lane}: recall {recall} overshoot {outcome.overshoot}"


def run_cases(
    lanes: tuple[str, ...],
    cases: tuple[str, ...],
    *,
    runners: dict[str, LaneRunner] | None = None,
    root: Path = FIXTURE_ROOT,
) -> list[CaseOutcome]:
    outcomes: list[CaseOutcome] = []
    for case_name in cases:
        case = load_case(case_name, root=root)
        for lane in lanes:
            runner = (runners or {}).get(lane)
            outcomes.append(run_one(lane, case, runner=runner))
    return outcomes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="review-canary", description=__doc__)
    parser.add_argument(
        "lane",
        choices=[*LANE_SLUGS, "all"],
        help="lane slug or all four lanes",
    )
    parser.add_argument(
        "--case",
        action="append",
        dest="cases",
        choices=CASE_DIRS,
        help="repeat to limit cases (default: all three)",
    )
    args = parser.parse_args(argv)
    lanes = LANE_SLUGS if args.lane == "all" else (args.lane,)
    cases = tuple(args.cases) if args.cases else CASE_DIRS
    unknown = False
    for outcome in run_cases(lanes, cases):
        print(format_outcome(outcome))
        if outcome.status == "unknown":
            unknown = True
    return 1 if unknown else 0


if __name__ == "__main__":
    raise SystemExit(main())
