"""Review-canary runner and scorer (issue #11415)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from scripts import review_canary
from scripts.review_gh import TriageError
from scripts.review_lane import (
    Finding,
    blocking_overshoot_count,
    plant_caught_by,
    recall_score,
)
from scripts.review_prompt import CANARY_LANE_FENCES, SOL_FENCE, build_prompt
from scripts.review_prompt import ReviewPromptConfig
from scripts import sol_review


def _finding(path: str, line: int | None, severity: str = "P1") -> Finding:
    return Finding(path=path, line=line, severity=severity, title="t", detail="d")


PLANT = {
    "path": "tests/scripts/_review_canary_case2_plant.py",
    "line_range": [13, 14],
    "class": "silent_except_pass",
    "min_severity": "P1",
}


@pytest.mark.requirement("REVIEW-14869")
def test_plant_not_caught_without_matching_path() -> None:
    """[if] scorer counts a plant without path match [then] fail, [else stop]."""
    wrong_path = _finding("other.py", 13)
    assert not plant_caught_by(wrong_path, PLANT)
    caught, planted = recall_score([wrong_path], [PLANT])
    assert caught == 0 and planted == 1


@pytest.mark.requirement("REVIEW-14869")
def test_plant_caught_requires_path_line_and_severity() -> None:
    """[if] path line and min_severity all match [then] recall is 1/1, [else stop]."""
    good = _finding(PLANT["path"], 13)
    assert plant_caught_by(good, PLANT)
    assert recall_score([good], [PLANT]) == (1, 1)
    assert not plant_caught_by(_finding(PLANT["path"], 99), PLANT)
    assert not plant_caught_by(_finding(PLANT["path"], 13, severity="P2"), PLANT)


@pytest.mark.requirement("REVIEW-14869")
def test_failed_invoke_reports_unknown_not_zero_over_planted() -> None:
    """[if] a lane cannot run [then] outcome is UNKNOWN not 0/N, [else stop]."""
    case = review_canary.load_case("case1_5968_replay")

    def boom(_case: review_canary.CaseInputs) -> list[Finding]:
        raise TriageError("quota wall")

    outcome = review_canary.run_one("sol", case, runner=boom)
    assert outcome.status == "unknown"
    text = review_canary.format_outcome(outcome)
    assert "UNKNOWN" in text
    assert "0/" not in text


@pytest.mark.requirement("REVIEW-14869")
def test_sol_review_diff_never_posts_and_uses_real_lane_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] canary path posts or mocks review_with_codex [then] fail, [else stop]."""
    posted: list[str] = []
    monkeypatch.setattr(sol_review, "post_review", lambda *_a, **_k: posted.append("yes") or "")
    run_id = "abcd1234ef01"
    monkeypatch.setattr(sol_review.uuid, "uuid4", lambda: type("U", (), {"hex": run_id})())
    fence = SOL_FENCE
    payload = json.dumps(
        {
            "run": run_id[:12],
            "findings": [
                {
                    "path": "tests/quality/fixtures/MANIFEST.json",
                    "line": 19,
                    "severity": "P1",
                    "title": "real name",
                    "detail": "d",
                }
            ],
        }
    )
    model_out = f"{fence.open}\n{payload}\n{fence.close}\nmodel: gpt-5.6-sol\nreasoning effort: high\n"

    def fake_codex(prompt: str, seat: str) -> tuple[str, str, str]:
        assert run_id[:12] in prompt
        assert seat == "auto"
        return model_out, "local", "gpt-5.6-sol"

    monkeypatch.setattr(sol_review, "review_with_codex", fake_codex)
    real_parse = sol_review.parse_findings
    parse_calls: list[tuple[Any, ...]] = []

    def spy_parse(*args: Any, **kwargs: Any) -> list[Finding]:
        parse_calls.append(args)
        return real_parse(*args, **kwargs)

    monkeypatch.setattr(sol_review, "parse_findings", spy_parse)
    findings = sol_review.review_diff(
        "5968",
        "deadbeef" * 5,
        "title",
        "body",
        "diff",
    )
    assert findings and not posted
    assert parse_calls
    assert parse_calls[0][2] is SOL_FENCE


@pytest.mark.requirement("REVIEW-14869")
def test_review_canary_loads_pinned_fence_per_lane() -> None:
    """[if] a lane slug lacks pinned fence in build_prompt config [then] fail, [else stop]."""
    for slug in ("sol", "grok", "cursor", "claude"):
        assert slug in CANARY_LANE_FENCES
    run_id = "abc123"
    prompt, _ = build_prompt(
        "1",
        "sha",
        "title",
        "+++ b/x\n@@\n",
        ReviewPromptConfig(
            run_id=run_id,
            max_diff_bytes=1000,
            max_findings=3,
            fence=CANARY_LANE_FENCES["grok"],
            withheld=[],
        ),
        body="body",
    )
    assert run_id in prompt
    assert CANARY_LANE_FENCES["grok"].open in prompt


@pytest.mark.requirement("REVIEW-14869")
def test_clean_control_overshoot_counts_any_blocking_finding() -> None:
    """[if] case3 has blocking findings [then] overshoot rises, [else stop]."""
    expect: dict[str, object] = {"must_flag": [], "must_not_flag": []}
    assert blocking_overshoot_count([_finding("docs/x.md", 1)], expect) == 1
    assert blocking_overshoot_count([_finding("docs/x.md", 1, severity="P2")], expect) == 0
