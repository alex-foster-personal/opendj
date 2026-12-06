"""Acceptance checks the 1.0.0-alpha.3 run could not judge (Sat 5 Dec 2026).

- if a quarantined, unapproved app is launched headless then it waits on the
  Gatekeeper prompt forever, so the harness must judge Gatekeeper and clear
  the prompt the way the user's Open click does, or refuse
- if the app writes into its own bundle then its seal breaks, so a run must
  compare the bundle's file list and signature before and after
- if the pending-scope stems job is expected to fail on a control it never
  selects then the check can never pass, so the decode-failure control is
  its own explicit job
- if audio_plays accepts a first audible reading at any time then a late
  start passes, so the first fresh audible reading has a deadline
- if a budget miss on a starved machine fails like a dead lane then the two
  cannot be told apart, so load is recorded and a lane that writes nothing
  still fails hard

[if] the acceptance cannot judge first launch, the bundle seal, the stems control, audio start or a slow machine [then] the release has no PASS or FAIL, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import app_acceptance as acc

pytestmark = pytest.mark.requirement("OPS-17239")


# ----- gatekeeper --------------------------------------------------------------------
@pytest.mark.parametrize(
    ("value", "prompts"),
    [
        ("0083;6b143228;Safari;", True),  # the alpha.3 install on the 8 GB test Mac
        ("0081;6b143228;Chrome;4A3F6E31-54B9-4834-8519-D0C6A3918500", True),
        ("00c3;6b143228;Safari;", False),  # user approved (QTN_FLAG_USER_APPROVED 0x40)
        (None, False),  # not quarantined
    ],
)
def test_quarantine_flags_say_whether_first_launch_prompts(value: str | None, prompts: bool) -> None:
    assert acc.quarantine_needs_prompt(value) is prompts


def test_unreadable_quarantine_value_is_unmeasurable() -> None:
    with pytest.raises(acc.Unmeasurable):
        acc.quarantine_needs_prompt("zz;6b143228;Safari;")


def test_gatekeeper_assessment_accepts_only_a_notarized_developer_id() -> None:
    accepted = (
        "/x/Open DJ.app: accepted\nsource=Notarized Developer ID\n"
        "origin=Developer ID Application: the maintainer (5K6FYJMYR6)\n"
    )
    assert acc.gatekeeper_assessment_problem(0, accepted) is None
    unnotarized = "/x/Open DJ.app: accepted\nsource=Developer ID\n"
    assert "Notarized" in (acc.gatekeeper_assessment_problem(0, unnotarized) or "")
    rejected = "/x/Open DJ.app: rejected\nsource=Unnotarized Developer ID\n"
    assert "rejected" in (acc.gatekeeper_assessment_problem(3, rejected) or "")


# ----- bundle seal -------------------------------------------------------------------
def _fake_bundle(tmp_path: Path) -> Path:
    app = tmp_path / "Open DJ.app"
    stdlib = app / "Contents" / "Resources" / "payload" / "runtime" / "lib" / "python3.11" / "encodings"
    stdlib.mkdir(parents=True)
    (stdlib / "__init__.py").write_text("# encodings\n")
    (app / "Contents" / "Info.plist").write_text("<plist/>")
    return app


def test_a_file_written_into_the_bundle_is_a_failure(tmp_path: Path) -> None:
    """[if] the app writes encodings/__pycache__ into its bundle [then] bundle_unchanged FAILs, [else stop]."""
    app = _fake_bundle(tmp_path)
    before = acc.bundle_file_list(app)
    cache = app / "Contents" / "Resources" / "payload" / "runtime" / "lib" / "python3.11" / "encodings" / "__pycache__"
    cache.mkdir()
    (cache / "utf_8.cpython-311.pyc").write_bytes(b"\x00" * 16)
    after = acc.bundle_file_list(app)
    problem = acc.bundle_change_problem(before, after, seal_before=True, seal_after=True)
    assert problem is not None
    assert "encodings/__pycache__/utf_8.cpython-311.pyc" in problem


def test_an_untouched_bundle_passes_and_a_broken_seal_fails(tmp_path: Path) -> None:
    app = _fake_bundle(tmp_path)
    before = acc.bundle_file_list(app)
    after = acc.bundle_file_list(app)
    assert acc.bundle_change_problem(before, after, seal_before=True, seal_after=True) is None
    assert "signature" in (acc.bundle_change_problem(before, after, seal_before=True, seal_after=False) or "")


def test_a_changed_file_is_named(tmp_path: Path) -> None:
    app = _fake_bundle(tmp_path)
    before = acc.bundle_file_list(app)
    (app / "Contents" / "Info.plist").write_text("<plist>changed</plist>")
    problem = acc.bundle_change_problem(before, acc.bundle_file_list(app), seal_before=True, seal_after=True)
    assert problem is not None and "Contents/Info.plist" in problem


# ----- stems controls ----------------------------------------------------------------
def test_pending_scope_job_passes_when_it_leaves_the_control_out() -> None:
    """[if] the pending-scope job succeeds, skips the truncated control and stems the rest [then] it passes, [else stop]."""
    assert (
        acc.pending_stems_problem(
            "job", "succeeded", 110.4, [], 6, None, control_id="bad", resolved_ids=["a", "b", "c", "d", "e"]
        )
        is None
    )


def test_pending_scope_job_that_selects_the_control_fails() -> None:
    problem = acc.pending_stems_problem(
        "job", "succeeded", 110.4, [], 6, None, control_id="bad", resolved_ids=["a", "bad"]
    )
    assert problem is not None and "bad" in problem


def test_pending_scope_job_without_resolved_ids_is_not_a_pass() -> None:
    problem = acc.pending_stems_problem("job", "succeeded", 110.4, [], 6, None, control_id="bad", resolved_ids=None)
    assert problem is not None and "stable_ids" in problem


def test_failed_pending_scope_job_fails() -> None:
    problem = acc.pending_stems_problem("job", "failed", 10.0, [], 6, "boom", control_id="bad", resolved_ids=["a"])
    assert problem is not None and "boom" in problem


def test_decode_control_job_must_fail_naming_the_control() -> None:
    """[if] the explicit decode-failure control job succeeds or fails for another reason [then] FAIL, [else stop]."""
    named = "worker exited 2. stderr tail: [stems-local] failures: | bad: could not decode"
    assert acc.decode_control_problem("ctl", "failed", named, "bad") is None
    assert "succeeded" in (acc.decode_control_problem("ctl", "succeeded", None, "bad") or "")
    assert "bad" in (acc.decode_control_problem("ctl", "failed", "disk full", "bad") or "")
    assert acc.decode_control_problem(None, None, None, "bad") is not None
    assert acc.decode_control_stems_payload("bad") == {"stable_ids": ["bad"], "tier": "LOCAL"}


# ----- audio -------------------------------------------------------------------------
PLAYING = {
    "rms_max": 0.1329,
    "position_first": 819.0,
    "position_last": 5816.3,
    "playing_seen": True,
    "fresh_samples": 20,
    "first_audible_s": 1.1,
}
PAUSED = {"rms_max": 0.0, "position_first": 6218.7, "position_last": 6218.7, "playing_seen": False, "fresh_samples": 8}


def test_audible_within_the_deadline_passes() -> None:
    assert acc.audio_verdict(True, True, PLAYING, PAUSED, device_ok=True)[0] == acc.PASS


def test_a_late_or_missing_first_audible_reading_fails() -> None:
    """[if] the first fresh audible reading comes after AUDIBLE_WITHIN_S, or never [then] audio_plays FAILs, [else stop]."""
    late = {**PLAYING, "first_audible_s": acc.AUDIBLE_WITHIN_S + 0.5}
    verdict, summary = acc.audio_verdict(True, True, late, PAUSED, device_ok=True)
    assert verdict == acc.FAIL and "first audible" in summary
    never = {**PLAYING, "first_audible_s": None}
    assert acc.audio_verdict(True, True, never, PAUSED, device_ok=True)[0] == acc.FAIL


# ----- analysis speed vs machine load ------------------------------------------------
def test_machine_load_parsers_read_the_macos_outputs() -> None:
    swap = "total = 3072.00M  used = 2344.88M  free = 727.12M  (encrypted)"
    assert acc.parse_swap_used_fraction(swap) == pytest.approx(2344.88 / 3072.0)
    assert acc.parse_swap_used_fraction("total = 0.00M  used = 0.00M  free = 0.00M") == 0.0
    assert acc.parse_memory_free_percent("...\nSystem-wide memory free percentage: 12%\n") == 12
    with pytest.raises(acc.Unmeasurable):
        acc.parse_memory_free_percent("no such line")


def test_load_classification_names_each_reason() -> None:
    starved = [{"load_per_core": 0.7, "swap_used_fraction": 0.79, "memory_free_percent": 40}]
    assert acc.machine_load_reasons(starved) == ["swap 79% used"]
    idle = [{"load_per_core": 0.2, "swap_used_fraction": 0.1, "memory_free_percent": 60}]
    assert acc.machine_load_reasons(idle) == []


def test_budget_miss_on_a_loaded_machine_is_slow_not_failed() -> None:
    """[if] a budget miss under measured load FAILs the run [then] broken; [if] it is silent [then] broken, [else stop]."""
    verdict, summary = acc.analysis_speed_verdict(361.0, True, 360, ["swap 79% used"], measured=True)
    assert verdict == acc.SLOW_MACHINE and "swap 79% used" in summary and "361" in summary
    assert acc.analysis_speed_verdict(361.0, True, 360, [], measured=True)[0] == acc.FAIL
    assert acc.analysis_speed_verdict(200.0, True, 360, ["swap 79% used"], measured=True)[0] == acc.PASS
    assert acc.analysis_speed_verdict(361.0, True, 360, [], measured=False)[0] == acc.UNKNOWN


def test_a_lane_that_wrote_nothing_is_named() -> None:
    """[if] a lane wrote no record for any track by the hard deadline [then] analysis FAILs naming it, [else stop]."""
    written = {
        "bpm": 124.0,
        "bpm_status": "ok",
        "key": None,
        "key_status": "missing",
        "loudness_status": "ok",
        "beats": [{"t": 0.1}],
        "preview_points": 200,
        "local_bytes": 0,
    }
    assert acc.lanes_without_any_record({"A": written, "B": dict(written)}) == ["key"]
    declined = {**written, "key_status": "declined"}
    assert acc.lanes_without_any_record({"A": written, "B": declined}) == []


def test_slow_machine_does_not_fail_the_run() -> None:
    checks = [acc.Check("analysis_speed").set(acc.SLOW_MACHINE, "slow"), acc.Check("x").set(acc.PASS, "ok")]
    assert acc.failed_check_ids(checks) == []
    assert acc.slow_check_ids(checks) == ["analysis_speed"]
    checks.append(acc.Check("y").set(acc.UNKNOWN, "?"))
    assert acc.failed_check_ids(checks) == ["y"]
