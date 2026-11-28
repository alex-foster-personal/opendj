"""Remembered retention policy and its size-aware prune plan (issue #10379).

[if] the plan lists a live or shared session, a timeline or manifest, or anything with no policy [then] a DJ loses sets, [else stop].
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from apps.sets.retention_policy import GIB, RetentionPolicy, load, plan, save

pytestmark = pytest.mark.requirement("SET-15899")

NOW = 1_800_000_000.0
DAY = 86400.0


def _session(
    root: Path,
    name: str,
    started_at: str,
    *,
    gib: float = 1.0,
    age_days: float = 1.0,
    ended: bool = True,
    share_state: str = "private",
) -> Path:
    """A session dir with one sparse audio segment of `gib`, a timeline and a manifest."""
    session = root / name
    session.mkdir(parents=True)
    segment = session / "audio_20261101T000000Z.wav"
    with segment.open("wb") as handle:
        handle.truncate(int(gib * GIB))
    (session / "timeline.jsonl").write_text("{}\n", encoding="utf-8")
    manifest = {
        "session_id": name,
        "started_at": started_at,
        "ended_at": started_at if ended else None,
        "share_state": share_state,
    }
    (session / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    stamp = NOW - age_days * DAY
    for path in (segment, session / "timeline.jsonl", session / "manifest.json"):
        os.utime(path, (stamp, stamp))
    return segment


def test_with_no_file_the_policy_keeps_everything(tmp_path: Path) -> None:
    """[if] no retention.json exists [then] load returns both limits None and plan returns nothing, [else stop]."""
    _session(tmp_path, "s1", "2026-11-01T00:00:00Z", age_days=400)
    policy = load(tmp_path)
    assert policy == RetentionPolicy(keep_days=None, max_total_gib=None)
    assert plan(tmp_path, policy, NOW) == []
    saved = save(tmp_path, RetentionPolicy(keep_days=30, max_total_gib=2.5))
    assert load(tmp_path) == saved


def test_the_size_limit_takes_the_oldest_prunable_session_first(tmp_path: Path) -> None:
    """[if] three ended 1 GiB sessions meet a 2 GiB limit [then] only the oldest is listed, or the next when it is live or shared, [else stop]."""
    oldest = _session(tmp_path / "a", "s1", "2026-11-01T00:00:00Z")
    _session(tmp_path / "a", "s2", "2026-11-02T00:00:00Z")
    _session(tmp_path / "a", "s3", "2026-11-03T00:00:00Z")
    assert plan(tmp_path / "a", RetentionPolicy(max_total_gib=2), NOW) == [oldest]

    for case, kwargs in (("shared", {"share_state": "shared_cloud"}), ("live", {"ended": False})):
        root = tmp_path / case
        _session(root, "s1", "2026-11-01T00:00:00Z", **kwargs)
        middle = _session(root, "s2", "2026-11-02T00:00:00Z")
        _session(root, "s3", "2026-11-03T00:00:00Z")
        assert plan(root, RetentionPolicy(max_total_gib=2), NOW) == [middle], case


def test_keep_days_lists_old_audio_and_never_a_timeline_or_manifest(tmp_path: Path) -> None:
    """[if] keep_days is 30 [then] audio older than 30 days is listed and no timeline.jsonl or manifest.json is, [else stop]."""
    old = _session(tmp_path, "s1", "2026-09-01T00:00:00Z", gib=0.001, age_days=45)
    _session(tmp_path, "s2", "2026-11-01T00:00:00Z", gib=0.001, age_days=5)
    listed = plan(tmp_path, RetentionPolicy(keep_days=30), NOW)
    assert listed == [old]
    assert not any(p.name in {"timeline.jsonl", "manifest.json"} for p in listed)


@pytest.mark.parametrize("bad", [{"keep_days": 0}, {"max_total_gib": -1}, {"max_total_gib": float("nan")}])
def test_an_out_of_domain_limit_is_refused(bad: dict[str, float]) -> None:
    """[if] a limit is zero, negative or non-finite [then] RetentionPolicy refuses it by name, [else stop]."""
    with pytest.raises(ValueError, match=next(iter(bad))):
        RetentionPolicy(**bad)
