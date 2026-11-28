"""Montage recorder bookkeeping: when a take counts as done, and how crops reach ffmpeg."""

from __future__ import annotations

from scripts.montage.publish_bundle import status
from scripts.montage.sheets import crop_filter
from scripts.montage.table import cell

RIG_PASS = {"status": "PASS", "at": "2026-11-20T23:16:00.000Z"}


def test_take_is_done_only_when_rig_and_visual_pass() -> None:
    vis = {"verdict": "PASS", "checked_at": "2026-11-20T23:30:00"}
    assert cell(RIG_PASS, vis) == "DONE"
    assert status(RIG_PASS, vis) == ("done", "")


def test_verdict_older_than_the_take_is_ignored() -> None:
    stale = {"verdict": "PASS", "checked_at": "2026-11-20T22:00:00"}
    assert cell(RIG_PASS, stale) == "rig PASS, visual pending"
    assert status(RIG_PASS, stale)[0] == "visual check pending"


def test_rig_failure_and_blocker_are_reported() -> None:
    assert cell({"status": "FAIL", "fails": ["fader moved 0.00, needs 0.4"]}, None).startswith("rig FAIL")
    assert status({"status": "BLOCKED", "reason": "needs a second engine"}, None) == (
        "blocked",
        "needs a second engine",
    )


def test_crop_filter_uses_width_height_then_offsets() -> None:
    assert crop_filter([10, 20, 1600, 900]) == "crop=1600:900:10:20,"
    assert crop_filter(None) == ""
