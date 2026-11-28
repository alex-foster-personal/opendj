"""What `score_raveform.py` refuses to call a passing run (DATASETS-14828).

`_report` is tested rather than `main` because `main` imports `mir_eval`,
which is absent from the repo venv.
"""

from __future__ import annotations

import argparse
from typing import Any

import pytest

from scripts.beatbench.gates import fixtures_digest_argument
from scripts.beatbench.score_raveform import _report


def _summary(**overrides: Any) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "n_scored_with_empty_estimate": 0,
        "unscorable_by_reason": {"no_result": 0, "runner_error": 0, "no_reference": 0},
        "f_measure_mean": 0.85,
        "cmlt_mean": 0.8,
        "amlt_mean": 0.88,
        "downbeat_agreement_mean": 0.9,
        "our_scorer_f_mean": 0.849,
        "our_scorer_max_abs_gap_vs_mir_eval": 0.02,
        "our_scorer_clips_disagreeing_over_1e_3": 2,
        "offset_vs_human_median_ms": -8.0,
        "global_shift_ms": -8.0,
    }
    for name in ("cmlt", "amlt"):
        summary |= {
            f"our_{name}_n_comparable": 10,
            f"our_{name}_n_declined": 0,
        }
    return summary | overrides


def _unscorable(**overrides: list[str]) -> dict[str, list[str]]:
    return {"no_result": [], "runner_error": [], "no_reference": []} | overrides


ARGS = argparse.Namespace(out="out.json")
PER_CLIP: dict[str, Any] = {"0019.track": {}}
DIGEST = "b" * 64


def test_a_fully_measured_run_passes() -> None:
    """[if] controls measured [then] exit 0, [else stop]."""
    assert _report(ARGS, _summary(), PER_CLIP, _unscorable(), DIGEST) == 0


def test_an_unexpected_runner_error_is_fatal() -> None:
    """[if] analyzer error without allowlist [then] refuse pass, [else stop]."""
    unscorable = _unscorable(runner_error=["0019.track"])
    assert _report(ARGS, _summary(), PER_CLIP, unscorable, DIGEST) == 1


@pytest.mark.parametrize("metric", ["cmlt", "amlt"])
def test_an_unmeasured_continuity_control_is_fatal(metric: str) -> None:
    """[if] continuity UNMEASURED [then] refuse pass, [else stop]."""
    summary = _summary(
        **{
            f"our_{metric}_n_comparable": 0,
            f"our_{metric}_note": "UNMEASURED: no clip produced a comparable value.",
        }
    )
    assert _report(ARGS, summary, PER_CLIP, _unscorable(), DIGEST) == 1


def test_an_unimportable_scorer_is_fatal() -> None:
    """[if] repo scorer UNMEASURED [then] refuse pass, [else stop]."""
    summary = _summary(our_scorer_f_mean=None, our_scorer_note="UNMEASURED: no import.")
    assert _report(ARGS, summary, PER_CLIP, _unscorable(), DIGEST) == 1


def test_an_unparseable_fixtures_digest_is_refused() -> None:
    """[if] digest flag malformed [then] argparse refuses, [else stop]."""
    with pytest.raises(argparse.ArgumentTypeError):
        fixtures_digest_argument("not-a-digest")
