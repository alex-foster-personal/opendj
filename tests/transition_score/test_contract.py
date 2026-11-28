"""#7708: transition_score's closed contract keeps the wire documents, and http.build_service reaches try_pair."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import Any

import pytest
from pydantic import JsonValue

from apps.autodj.http import build_service as build_autodj
from apps.transition_score import contract, tryer
from apps.transition_score.contract import (
    CONTRACT_VERSION,
    SCORER_VERSION,
    Candidate,
    Measured,
    ScoreResult,
    TransitionScoreService,
    TryResult,
    Veto,
)
from apps.transition_score.http import build_service

PLAN = {"style": "long_blend", "bars": 16, "out": {"deck": 1}}
METRICS = {"stretch_pct": 1.5, "in_trim_db": -1.0}
FACTORS = {"alignment": 0.9, "seam_clicks": 0.8}
UNKNOWN = {"vocal_overlap": "no stems"}

CANDIDATE_KEYS = [
    "id",
    "energy",
    "plan",
    "plan_sha256",
    "style",
    "bars",
    "metrics",
    "factors",
    "vetoes",
    "measured",
    "unknown",
    "score",
    "scorer_version",
    "render_ms",
    "score_ms",
    "refused",
    "render_path",
    # PR 10667: the planner's confidence for the plan rides on every candidate.
    "planner_confidence",
    "planner_weakest_factor",
    "planner_confidence_title",
    "rank_group",
]


def _candidate() -> Candidate:
    return Candidate(
        id="c1",
        plan_json=json.dumps(PLAN),
        plan_sha256="0" * 64,
        style="long_blend",
        bars=16,
        metrics_json=json.dumps(METRICS),
        factors_json=json.dumps(FACTORS),
        vetoes=(Veto("clipping", 0.5, -1.0),),
        measured=Measured(k=5, n=7),
        unknown_json=json.dumps(UNKNOWN),
        score=0.0,
        scorer_version=SCORER_VERSION,
        render_ms=10.0,
        score_ms=2.0,
        render_path="mix.wav",
    )


def test_candidate_to_json_keeps_every_key_value_and_order() -> None:
    """[if] a fully populated Candidate serialises [then] the asdict-era document comes back key for key and in
    order with rank_group last, [else stop]."""
    document = _candidate().to_json()
    assert list(document) == CANDIDATE_KEYS, "if Candidate.to_json reorders keys then the try wire format drifts"
    assert document["plan"] == PLAN and document["metrics"] == METRICS
    assert document["factors"] == FACTORS and document["unknown"] == UNKNOWN
    assert document["vetoes"] == [{"name": "clipping", "value": 0.5, "threshold": -1.0}]
    assert document["measured"] == {"k": 5, "n": 7} and document["rank_group"] == "measured"
    assert {
        key: document[key]
        for key in (
            "id",
            "plan_sha256",
            "style",
            "bars",
            "score",
            "scorer_version",
            "render_ms",
            "score_ms",
            "refused",
            "render_path",
        )
    } == {
        "id": "c1",
        "plan_sha256": "0" * 64,
        "style": "long_blend",
        "bars": 16,
        "score": 0.0,
        "scorer_version": SCORER_VERSION,
        "render_ms": 10.0,
        "score_ms": 2.0,
        "refused": None,
        "render_path": "mix.wav",
    }


@pytest.mark.requirement("TRYER-16712")
def test_public_contract_versions_remain_exported() -> None:
    """[if] the public contract is imported [then] both versions stay exported, [else stop]."""
    assert CONTRACT_VERSION == "transition_score/1"
    assert {"CONTRACT_VERSION", "SCORER_VERSION"} <= set(contract.__all__)
    # Issue #11522's historical 0.9.0 predates subsequent scoring rounds on this base.
    assert SCORER_VERSION == "0.14.0"


@pytest.mark.requirement("TRYER-16712")
@pytest.mark.parametrize(
    ("value", "field"),
    [
        (Veto("clipping", 0.5, -1.0), "name"),
        (Measured(4, 7), "k"),
        (ScoreResult("{}", "{}", (), Measured(0, 7), "{}", None), "score"),
        (_candidate(), "id"),
        (TryResult("a", "b", ()), "out_id"),
    ],
)
def test_contract_values_reject_field_reassignment(
    value: Veto | Measured | ScoreResult | Candidate | TryResult, field: str
) -> None:
    """[if] a contract field is reassigned [then] the frozen value refuses it, [else stop]."""
    assert vars(type(value))["__dataclass_params__"].frozen is True
    with pytest.raises(FrozenInstanceError):
        setattr(value, field, getattr(value, field))


@pytest.mark.requirement("TRYER-16712")
@pytest.mark.parametrize("refused", [None, "renderer unavailable"])
def test_try_result_preserves_candidates_notes_and_nullable_values(refused: str | None) -> None:
    """[if] a try result serialises [then] candidates and nullable fields survive, [else stop]."""
    candidate = replace(_candidate(), score=None, render_ms=None, refused=refused, render_path=None)
    result = TryResult("out", "in", (candidate,), notes=("one proposal", "unscored"))
    document = result.to_json()
    assert list(document) == ["out_id", "in_id", "scorer_version", "candidates", "notes"]
    assert document == {
        "out_id": "out",
        "in_id": "in",
        "scorer_version": SCORER_VERSION,
        "candidates": [candidate.to_json()],
        "notes": ["one proposal", "unscored"],
    }
    candidate_document = document["candidates"]
    assert isinstance(candidate_document, list)
    row = candidate_document[0]
    assert isinstance(row, dict)
    assert list(row) == CANDIDATE_KEYS
    assert row["score"] is None and row["render_ms"] is None and row["render_path"] is None
    assert row["refused"] == refused
    assert row["rank_group"] == ("refused" if refused is not None else "measured")
    assert TryResult("out", "in", ()).to_json() == {
        "out_id": "out",
        "in_id": "in",
        "scorer_version": SCORER_VERSION,
        "candidates": [],
        "notes": [],
    }


@pytest.mark.requirement("TRYER-16712")
def test_nested_reads_and_serialized_documents_do_not_alias_contract_state() -> None:
    """[if] nested JSON reads are mutated [then] stored contract state stays intact, [else stop]."""
    plan: dict[str, JsonValue] = {"out": {"steps": [{"gain": 0.5}]}}
    metrics: dict[str, JsonValue] = {"alignment": {"quarters": [1.0, 2.0]}}
    candidate = replace(_candidate(), plan_json=json.dumps(plan), metrics_json=json.dumps(metrics))
    result = ScoreResult(json.dumps(metrics), json.dumps(FACTORS), (), Measured(4, 7), json.dumps(UNKNOWN), 0.5)
    for read in (candidate.plan, candidate.to_json()["plan"]):
        assert isinstance(read, dict)
        outgoing = read["out"]
        assert isinstance(outgoing, dict)
        steps = outgoing["steps"]
        assert isinstance(steps, list)
        step = steps[0]
        assert isinstance(step, dict)
        step["gain"] = 99.0
    for value in (candidate, result):
        original = value.to_json()
        for read in (value.metrics, value.to_json()["metrics"]):
            assert isinstance(read, dict)
            alignment = read["alignment"]
            assert isinstance(alignment, dict)
            quarters = alignment["quarters"]
            assert isinstance(quarters, list)
            quarters.append(99.0)
        value.factors["alignment"] = 99.0
        value.unknown["vocal_overlap"] = "changed"
        document = value.to_json()
        for key in ("factors", "unknown"):
            mapping = document[key]
            assert isinstance(mapping, dict)
            mapping.clear()
        assert value.metrics == metrics
        assert value.factors == FACTORS and value.unknown == UNKNOWN
        assert value.to_json() == original
    assert candidate.plan == plan and candidate.to_json()["plan"] == plan


def test_mutating_a_read_leaves_the_candidate_unchanged() -> None:
    """[if] a caller mutates the dict a property returned [then] the next read is unchanged, [else stop]."""
    candidate = _candidate()
    candidate.metrics["stretch_pct"] = 99.0
    candidate.plan["style"] = "cut"
    assert candidate.metrics == METRICS and candidate.plan == PLAN, "if a read aliases state then the contract is open"


def test_score_result_to_json_keeps_key_order() -> None:
    """[if] a ScoreResult serialises [then] its keys and values are as before, [else stop]."""
    result = ScoreResult(
        metrics_json=json.dumps(METRICS),
        factors_json=json.dumps(FACTORS),
        vetoes=(),
        measured=Measured(k=4, n=7),
        unknown_json=json.dumps(UNKNOWN),
        score=0.5,
    )
    assert result.to_json() == {
        "metrics": METRICS,
        "factors": FACTORS,
        "vetoes": [],
        "measured": {"k": 4, "n": 7},
        "unknown": UNKNOWN,
        "score": 0.5,
        "scorer_version": SCORER_VERSION,
    }
    assert list(result.to_json()) == ["metrics", "factors", "vetoes", "measured", "unknown", "score", "scorer_version"]


def test_build_service_forwards_to_try_pair_with_its_bound_source_and_autodj(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the service's try_pair runs [then] tryer.try_pair gets every argument plus the bound source and
    autodj, [else stop]."""
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    answer = TryResult("a", "b", ())

    def recorder(*args: Any, **kwargs: Any) -> TryResult:
        calls.append((args, kwargs))
        return answer

    monkeypatch.setattr(tryer, "try_pair", recorder)
    autodj, source = build_autodj(), object()
    service = build_service(autodj, source)  # type: ignore[arg-type]
    assert isinstance(service, TransitionScoreService)
    got = service.try_pair(
        "a", "b", n=3, context_bars=2, data_dir=Path("d"), binary=Path("bin"), keep_renders_in=Path("k")
    )
    assert got is answer
    assert calls == [
        (
            ("a", "b"),
            {
                "n": 3,
                "context_bars": 2,
                "data_dir": Path("d"),
                "source": source,
                "binary": Path("bin"),
                "keep_renders_in": Path("k"),
                "autodj": autodj,
            },
        )
    ], "if build_service drops an argument then the try-er runs a different pair setup"


_HTTP_WITHOUT_AUDIO_STACK = """
import sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("soundfile", "scipy"):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
sys.meta_path.insert(0, Block())
import apps.transition_score.http as http
http.try_pair, http.plan_live, http.build_lanes
assert "scipy" not in sys.modules, "eager"
try:
    http.score_render
except ModuleNotFoundError as error:
    print("LAZY", error.name)
"""


def test_http_imports_without_scipy_and_loads_the_scorer_lazily() -> None:
    """[if] apps.transition_score.http is imported with scipy blocked [then] it imports, and only reading
    score_render names scipy, [else stop]."""
    done = subprocess.run(
        [sys.executable, "-c", _HTTP_WITHOUT_AUDIO_STACK],
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).resolve().parents[2],
    )
    assert done.returncode == 0, (
        "if importing apps.transition_score.http loads scipy then the engine without the analysis extra fails to boot: "
        + done.stderr[-2000:]
    )
    assert "LAZY scipy" in done.stdout, done.stdout
