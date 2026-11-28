"""Composed envelope decisions through the real CLI and shared Python policy."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from apps.shared import perf_tier
from apps.shared.perf_tier import HostFacts, HostInfoUnavailable, PerfTier
from apps.stems.live_capability import (
    BENCHMARK_MIN_HASHES_PER_SECOND,
    assess_machine,
    compose_live_stems_plan,
    load_capability,
    main,
    persist_capability,
)


def _install(data_dir: Path, machine: str, tier: str, benchmark: int = 20_000) -> Path:
    # Synthesized machine evidence, confined to a disposable test profile.
    record = persist_capability(data_dir, assess_machine(machine, benchmark))
    (data_dir / "state" / "ui-prefs.json").write_text(
        json.dumps({"perf_tier": tier.lower()}), encoding="utf-8", newline="\n"
    )
    return record


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize("machine", ["Apple M1", "Apple M2", "Apple M3"])
@pytest.mark.parametrize("tier", list(PerfTier))
@pytest.mark.parametrize("decks", [2, 4])
def test_tier_table(machine: str, tier: PerfTier, decks: int) -> None:
    """[if] both tier tables compose [then] quality and deck limits agree, [else stop]."""
    capability = assess_machine(machine, BENCHMARK_MIN_HASHES_PER_SECOND)
    original = capability.to_dict()
    decision = compose_live_stems_plan(capability, resolved_tier=tier, deck_count=decks, bpm=120)
    quality = "high" if machine == "Apple M3" and tier is PerfTier.HIGH else "low"
    admitted = tier is not PerfTier.LOW and (decks == 2 or quality == "high")
    body = decision.to_dict()
    assert body["resolved_tier"] == tier.value
    assert body["enabled"] is admitted
    assert body["quality"] == (quality if admitted else "disabled")
    assert capability.to_dict() == original
    if admitted:
        assert body["reason_code"] is None
        assert body["plan"] == {
            "deck_count": decks,
            "bpm": 120,
            "lookahead_bars": 4 if decks == 2 else 8,
            "lookahead_ms": 8000 if decks == 2 else 16000,
            "working_set_ceiling_mib": 1024 if quality == "high" else 512,
        }
    else:
        assert "plan" not in body
        assert body["reason_code"] == (
            "performance_tier_refused" if tier is PerfTier.LOW else "unsupported_quality_deck_count"
        )
        assert body["reason"]


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize(
    ("machine", "tier", "decks", "benchmark", "code"),
    [
        ("Apple M1", "HIGH", 2, 20000, None),
        ("Apple M2", "HIGH", 2, 20000, None),
        ("Apple M3", "STANDARD", 2, 20000, None),
        ("Apple M3", "HIGH", 2, 20000, None),
        ("Apple M3", "HIGH", 4, 20000, None),
        ("Apple M3", "LOW", 2, 20000, "performance_tier_refused"),
        ("Apple M3", "STANDARD", 4, 20000, "unsupported_quality_deck_count"),
        ("Intel Mac", "HIGH", 2, 20000, "unsupported_hardware"),
        ("Unknown CPU", "HIGH", 4, 20000, "unsupported_hardware"),
        ("Apple M3", "HIGH", 2, 19999, "benchmark_failed"),
        *[("Apple M3", "HIGH", n, 20000, "unsupported_deck_count") for n in (0, 1, 3, 8)],
    ],
)
def test_cli_matches_shared_decision(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    machine: str,
    tier: str,
    decks: int,
    benchmark: int,
    code: str | None,
) -> None:
    """[if] CLI requests a plan [then] JSON equals the shared decision, [else stop]."""
    record = _install(tmp_path, machine, tier, benchmark)
    original = record.read_bytes()
    capability = load_capability(tmp_path)
    expected = compose_live_stems_plan(capability, resolved_tier=PerfTier(tier), deck_count=decks, bpm=120).to_dict()
    assert main(["--data-dir", str(tmp_path), "--deck-count", str(decks)]) == (2 if code else 0)
    output = capsys.readouterr()
    body = json.loads(output.out)
    assert body == {**capability.to_dict(), **expected}
    assert body["reason_code"] == code
    assert output.err == (f"error: {body['reason']}\n" if code else "")
    assert record.read_bytes() == original


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize("bpm", ["nan", "inf", "-inf", "1e309", "0", "19", "401", "5e-324"])
def test_invalid_bpm_json(tmp_path: Path, capsys: pytest.CaptureFixture[str], bpm: str) -> None:
    """[if] BPM is invalid [then] CLI emits strict refusal JSON without a plan, [else stop]."""
    _install(tmp_path, "Apple M3", "HIGH")
    assert main(["--data-dir", str(tmp_path), "--deck-count", "2", f"--bpm={bpm}"]) == 2
    output = capsys.readouterr()
    body = json.loads(output.out, parse_constant=pytest.fail)
    assert body["reason_code"] == "invalid_bpm"
    assert "plan" not in body
    assert "working_set_ceiling_mib" not in body
    assert output.err == f"error: {body['reason']}\n"


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize(
    ("machine", "tier", "decks", "bpm", "code"),
    [
        ("Intel Mac", PerfTier.LOW, 3, 0, "unsupported_hardware"),
        ("Apple M3", PerfTier.LOW, 3, 0, "performance_tier_refused"),
        ("Apple M3", PerfTier.STANDARD, 3, 0, "unsupported_deck_count"),
        ("Apple M3", PerfTier.STANDARD, 4, 0, "invalid_bpm"),
    ],
)
def test_refusal_precedence(machine: str, tier: PerfTier, decks: int, bpm: float, code: str) -> None:
    """[if] several gates refuse [then] hardware and tier precede request validation, [else stop]."""
    decision = compose_live_stems_plan(assess_machine(machine, 20000), resolved_tier=tier, deck_count=decks, bpm=bpm)
    assert decision.to_dict()["reason_code"] == code
    assert decision.plan is None


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize("machine", ["Apple M3", "Intel Mac"])
def test_capability_only_does_not_resolve_tier(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    machine: str,
) -> None:
    """[if] no plan is requested [then] capability is unchanged without host facts, [else stop]."""
    _install(tmp_path, machine, "auto")

    def unavailable() -> HostFacts:
        raise HostInfoUnavailable("test host unavailable")

    monkeypatch.setattr(perf_tier, "read_host_facts", unavailable)
    assert main(["--data-dir", str(tmp_path)]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out) == load_capability(tmp_path).to_dict()
    assert output.err == ""
    assert main(["--data-dir", str(tmp_path), "--deck-count", "2"]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "test host unavailable" in output.err


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
def test_auto_tier_uses_shared_host_facts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] prefs select auto [then] real resolver classifies dependency host facts, [else stop]."""
    _install(tmp_path, "Apple M3", "auto")
    monkeypatch.setattr(perf_tier, "read_host_facts", lambda: HostFacts(4, 8 * 1024**3))
    assert main(["--data-dir", str(tmp_path), "--deck-count", "2"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["resolved_tier"] == "STANDARD"
    assert body["quality"] == "low"
    assert body["plan"]["working_set_ceiling_mib"] == 512


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize("corrupt", [False, True])
def test_record_failure_has_no_policy_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    corrupt: bool,
) -> None:
    """[if] install evidence is missing or corrupt [then] CLI fails without JSON, [else stop]."""
    if corrupt:
        record = _install(tmp_path, "Apple M3", "HIGH")
        record.write_text("{", encoding="utf-8")
    assert main(["--data-dir", str(tmp_path), "--deck-count", "2"]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "error:" in output.err


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize("module", ["apps.stems.live_capability", "apps.stems.live_capability_cli"])
def test_module_entrypoint(tmp_path: Path, module: str) -> None:
    """[if] the module runs in a subprocess [then] its plan JSON and status agree, [else stop]."""
    _install(tmp_path, "Apple M3", "HIGH")
    result = subprocess.run(
        [sys.executable, "-m", module, "--data-dir", str(tmp_path), "--deck-count", "4"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    body = json.loads(result.stdout)
    assert body["resolved_tier"] == "HIGH"
    assert body["plan"]["lookahead_ms"] == 16000
    assert body["plan"]["working_set_ceiling_mib"] == 1024


@pytest.mark.requirement("RB-PERFORMANCE-16613", "LATENCY-04")
@pytest.mark.parametrize("arguments", [["--deck-count", "two"], ["--deck-count", "2", "--bpm", "fast"]])
def test_malformed_arguments_remain_parser_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
) -> None:
    """[if] flag types are malformed [then] argparse exits 2 without policy JSON, [else stop]."""
    with pytest.raises(SystemExit) as exc:
        main(["--data-dir", str(tmp_path), *arguments])
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "invalid" in output.err
