"""Decode fingerprint and sidecar parity acceptance.

[if] three host fixtures disagree [then] the round refuses and promotion stops, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.analysis_bench import parity, rounds
from tests.analysis_bench import parity_fixtures

pytestmark = pytest.mark.requirement("NATIVE-16749")


def _report() -> dict:
    return parity_fixtures.attach_matching_fixture_parity(
        {
            "scorer_version": "1.1.0",
            "bundle": {"lane": "beatgrid", "version": "v1", "bundle_id": "fixture-bundle"},
            "table": "| candidate | n |\n|---|---|\n| beat_this | 90 |",
            "arms": {
                "beat_this": {"role": "candidate", "fixed": {"f_measure_mean": 0.9}},
                "truth_offset": {"role": "positive_control"},
                "constant_128": {"role": "negative_control"},
            },
        }
    )


def _append_refuses(report: dict, tmp_path: Path, match: str) -> None:
    log = tmp_path / "log.md"
    log.write_text("## Experiment log\n")
    before = log.read_bytes()
    with pytest.raises(rounds.RoundError, match=match):
        rounds.append_round(log, "beatgrid", report, floor=2, host="fixture")
    assert log.read_bytes() == before


def test_matching_three_host_fixture_round_posts_and_promotes(tmp_path: Path) -> None:
    """[if] all fixture metrics agree [then] append and promotion succeed, [else stop]."""
    report = _report()
    assert parity.compare_host_fixture_sidecars(report["host_reports"], lane="beatgrid").status == parity.PARITY_PASS
    assert "PASS" in report["table"]
    log = tmp_path / "log.md"
    log.write_text("## Experiment log\n")
    rounds.append_round(log, "beatgrid", report, floor=0, host="fixture")
    parity.assert_promotion_allowed(log, "beatgrid")


@pytest.mark.parametrize(
    ("metric", "column", "value", "match"),
    [
        ("fingerprint", parity.HOST_LINUX_X86_64, "c" * 64, "decode_fingerprint mismatch"),
        ("beats", parity.HOST_WINDOWS_X86_64, [0.0, 0.506, 1.0], "beats parity breach"),
        ("bpm", parity.HOST_LINUX_X86_64, 120.02, "bpm parity breach"),
        ("key", parity.HOST_MACOS_ARM64, "9A", "key parity breach"),
        ("lufs", parity.HOST_WINDOWS_X86_64, -14.06, "lufs parity breach"),
        ("dbtp", parity.HOST_LINUX_X86_64, -1.06, "dbtp parity breach"),
    ],
)
def test_each_named_parity_breach_refuses_without_writing(
    metric: str, column: str, value: object, match: str, tmp_path: Path
) -> None:
    """[if] a named parity tolerance is breached [then] append refuses, [else stop]."""
    report = _report()
    fixture = report["host_reports"][column]["fixtures"]["fixture-a"]
    if metric == "fingerprint":
        fixture["decode_fingerprint"] = value
    elif metric == "key":
        fixture["sidecar"]["key_camelot"] = value
    else:
        fixture["sidecar"][
            {"beats": "beats", "bpm": "bpm", "lufs": "integrated_lufs", "dbtp": "true_peak_dbtp"}[metric]
        ] = value
    result = parity.compare_host_fixture_sidecars(report["host_reports"], lane="beatgrid")
    assert result.status == parity.PARITY_FAIL
    report["table"] = parity.render_host_matrix_table(report)
    assert "fixture-a" in report["table"]
    _append_refuses(report, tmp_path, match)


def test_fingerprint_diagnostic_names_both_recorded_decoders(tmp_path: Path) -> None:
    """[if] fingerprints differ [then] the refusal names both decoder versions, [else stop]."""
    report = _report()
    report["host_reports"][parity.HOST_LINUX_X86_64]["fixtures"]["fixture-a"]["decode_fingerprint"] = "c" * 64
    report["host_reports"][parity.HOST_LINUX_X86_64]["decoder"] = {"name": "ffmpeg", "version": "ffmpeg-fixture-2"}
    log = tmp_path / "log.md"
    log.write_text("## Experiment log\n")
    with pytest.raises(rounds.RoundError) as excinfo:
        rounds.append_round(log, "beatgrid", report, floor=2, host="fixture")
    text = str(excinfo.value)
    assert "fixture-a" in text and "odj-audio fixture-macos_arm64-v1" in text and "ffmpeg ffmpeg-fixture-2" in text


def test_all_three_pairings_are_compared() -> None:
    """[if] Linux and Windows disagree while macOS is intermediate [then] fail, [else stop]."""
    report = _report()
    fixtures = report["host_reports"]
    fixtures[parity.HOST_MACOS_ARM64]["fixtures"]["fixture-a"]["sidecar"]["bpm"] = 120.0
    fixtures[parity.HOST_LINUX_X86_64]["fixtures"]["fixture-a"]["sidecar"]["bpm"] = 120.009
    fixtures[parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]["bpm"] = 120.02
    result = parity.compare_host_fixture_sidecars(fixtures, lane="beatgrid")
    assert result.status == parity.PARITY_FAIL
    assert any(
        issue.left_column == parity.HOST_LINUX_X86_64 and issue.right_column == parity.HOST_WINDOWS_X86_64
        for issue in result.sidecar_mismatches
    )


def test_boundary_values_and_digest_notation_pass() -> None:
    """[if] values are exactly at tolerance [then] bare and prefixed inputs pass, [else stop]."""
    report = _report()
    hosts = report["host_reports"]
    hosts[parity.HOST_LINUX_X86_64]["fixtures"]["fixture-a"]["decode_fingerprint"] = "sha256:" + "A" * 64
    hosts[parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]["beats"] = [0.0, 0.505, 1.0]
    hosts[parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]["bpm"] = 120.01
    hosts[parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]["integrated_lufs"] = -13.95
    hosts[parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]["true_peak_dbtp"] = -0.95
    assert parity.compare_host_fixture_sidecars(hosts, lane="beatgrid").status == parity.PARITY_PASS


def test_equivalent_camelot_and_open_key_forms_pass() -> None:
    """[if] hosts use equivalent key notations [then] canonical key parity passes, [else stop]."""
    report = _report()
    for column in parity.REQUIRED_HOST_COLUMNS:
        sidecar = report["host_reports"][column]["fixtures"]["fixture-a"]["sidecar"]
        sidecar.pop("key_camelot", None)
        sidecar.pop("key_openkey", None)
    report["host_reports"][parity.HOST_MACOS_ARM64]["fixtures"]["fixture-a"]["sidecar"]["key_camelot"] = "8A"
    report["host_reports"][parity.HOST_LINUX_X86_64]["fixtures"]["fixture-a"]["sidecar"]["key_openkey"] = "1m"
    report["host_reports"][parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]["key_camelot"] = "8A"
    assert parity.compare_host_fixture_sidecars(report["host_reports"], lane="beatgrid").status == parity.PARITY_PASS


def test_missing_evidence_is_pending_and_measured_failure_dominates() -> None:
    """[if] one metric is missing beside a mismatch [then] failure remains visible, [else stop]."""
    report = _report()
    report["host_reports"][parity.HOST_MACOS_ARM64]["fixtures"]["fixture-a"]["sidecar"].pop("beats")
    report["host_reports"][parity.HOST_LINUX_X86_64]["fixtures"]["fixture-a"]["decode_fingerprint"] = "c" * 64
    result = parity.compare_host_fixture_sidecars(report["host_reports"], lane="beatgrid")
    assert result.status == parity.PARITY_FAIL
    assert any(issue.metric == "beats" for issue in result.incomplete_evidence)
    assert result.fingerprint_mismatches
    cells = result.parity_row_cells()
    assert all(cell.startswith("🔴") for cell in cells)


def test_missing_fingerprint_or_decoder_is_pending_not_pass() -> None:
    """[if] fingerprint or decoder evidence is missing [then] parity stays pending, [else stop]."""
    report = _report()
    host = report["host_reports"][parity.HOST_LINUX_X86_64]
    host["fixtures"]["fixture-a"].pop("decode_fingerprint")
    host.pop("decoder")
    result = parity.compare_host_fixture_sidecars(report["host_reports"], lane="beatgrid")
    assert result.status == parity.PARITY_PENDING
    assert {issue.metric for issue in result.incomplete_evidence} >= {"fingerprint", "decoder"}


def test_key_error_and_zero_confidence_are_not_tonal_absence() -> None:
    """[if] a key payload errors or has zero confidence [then] it cannot establish absence, [else stop]."""
    report = _report()
    for column in (parity.HOST_MACOS_ARM64, parity.HOST_LINUX_X86_64):
        sidecar = report["host_reports"][column]["fixtures"]["fixture-a"]["sidecar"]
        beats = sidecar["beats"]
        bpm = sidecar["bpm"]
        sidecar.clear()
        sidecar.update({"beats": beats, "bpm": bpm})
        sidecar.update({"no_tonal_center": True, "error": "parser failed"})
    windows = report["host_reports"][parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]
    beats = windows["beats"]
    bpm = windows["bpm"]
    windows.clear()
    windows.update({"beats": beats, "bpm": bpm, "no_tonal_center": True, "key_confidence": 0.0})
    result = parity.compare_host_fixture_sidecars(report["host_reports"], lane="beatgrid")
    assert result.status == parity.PARITY_PENDING
    assert sum(issue.metric == "key" for issue in result.incomplete_evidence if issue.stable_id == "fixture-a") == 3


def test_malformed_host_envelope_is_named_round_error() -> None:
    """[if] a required host column is absent [then] comparison raises RoundError, [else stop]."""
    report = _report()
    hosts = dict(report["host_reports"])
    hosts.pop(parity.HOST_WINDOWS_X86_64)
    with pytest.raises(rounds.RoundError, match="required column"):
        parity.compare_host_fixture_sidecars(hosts, lane="beatgrid")


def test_dropped_beats_and_host_map_order_do_not_hide_mismatch() -> None:
    """[if] one host drops a beat [then] either host-map order still reports the breach, [else stop]."""
    report = _report()
    report["host_reports"][parity.HOST_WINDOWS_X86_64]["fixtures"]["fixture-a"]["sidecar"]["beats"] = [0.0, 1.0]
    hosts = {column: report["host_reports"][column] for column in reversed(parity.REQUIRED_HOST_COLUMNS)}
    result = parity.compare_host_fixture_sidecars(hosts, lane="beatgrid")
    assert result.status == parity.PARITY_FAIL
    assert [issue.stable_id for issue in result.issues if isinstance(issue, parity.SidecarMismatch)] == sorted(
        issue.stable_id for issue in result.issues if isinstance(issue, parity.SidecarMismatch)
    )


def test_summary_only_round_is_pending_and_not_promotable(tmp_path: Path) -> None:
    """[if] a round has no fixture evidence [then] it stays pending and cannot promote, [else stop]."""
    report = parity_fixtures.attach_synthetic_hosts(_report_without_fixture_evidence())
    log = tmp_path / "log.md"
    log.write_text("## Experiment log\n")
    rounds.append_round(log, "beatgrid", report, floor=0, host="fixture")
    with pytest.raises(rounds.RoundError, match="explicit PASS"):
        parity.assert_promotion_allowed(log, "beatgrid")


def _report_without_fixture_evidence() -> dict:
    return {
        "scorer_version": "1.1.0",
        "bundle": {"lane": "beatgrid", "version": "v1", "bundle_id": "fixture-bundle"},
        "table": "| candidate | n |\n|---|---|\n| beat_this | 90 |",
        "arms": {
            "beat_this": {"role": "candidate", "fixed": {"f_measure_mean": 0.9}},
            "truth_offset": {"role": "positive_control"},
            "constant_128": {"role": "negative_control"},
        },
    }
