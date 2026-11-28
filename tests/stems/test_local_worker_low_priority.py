"""The local stems launch shape keeps playback ahead of batch separation.

[if] local stems argv is built [then] POSIX gets nice and other routes do not, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.stems import job as stems_job

pytestmark = pytest.mark.requirement("PERFBATCH-04")

SID_A = "a" * 40
SID_B = "b" * 40


def _local_argv(
    monkeypatch: pytest.MonkeyPatch,
    *,
    platform: str,
    stable_ids: list[str] | None,
    data_dir: Path | None = None,
) -> list[str]:
    """Build the real local route while changing only job.py's platform read."""
    monkeypatch.setattr("apps.stems.local_gate.local_stems_gate", lambda: None)
    monkeypatch.setattr("apps.stems.job.local_worker_refusal", lambda: None)
    monkeypatch.setattr(stems_job, "os", SimpleNamespace(name=platform))
    return stems_job.compute_argv(
        stable_ids,
        tier="LOCAL",
        data_dir=data_dir,
        executor="local",
    )


def test_posix_local_argv_starts_nice_and_keeps_worker_id(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = _local_argv(monkeypatch, platform="posix", stable_ids=["t1"])

    assert argv[:3] == ["nice", "-n", "10"]
    assert argv[-2:] == ["--stable-id", "t1"]


@pytest.mark.parametrize("transport", ["relay", "direct"])
def test_modal_argv_has_no_priority_wrapper(monkeypatch: pytest.MonkeyPatch, transport: str) -> None:
    monkeypatch.setenv("MDT_STEMS_TRANSPORT", transport)

    argv = stems_job.compute_argv([SID_A], tier="M", data_dir=None, executor="modal")

    assert argv[:3] != ["nice", "-n", "10"]
    assert argv[0] != "nice"
    assert argv[argv.index("--transport") + 1] == transport
    assert argv[-2:] == ["--stable-id", SID_A]


def test_windows_local_argv_has_no_priority_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    argv = _local_argv(monkeypatch, platform="nt", stable_ids=[SID_A])

    assert argv[0] != "nice"
    assert any(arg.endswith("stems_local_worker.py") for arg in argv)
    assert argv[-2:] == ["--stable-id", SID_A]


@pytest.mark.parametrize("platform, prefixed", [("posix", True), ("nt", False)])
def test_local_suffix_and_pending_scope_are_preserved(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    platform: str,
    prefixed: bool,
) -> None:
    argv = _local_argv(
        monkeypatch,
        platform=platform,
        stable_ids=[SID_A, SID_B],
        data_dir=tmp_path,
    )

    assert (argv[:3] == ["nice", "-n", "10"]) is prefixed
    assert argv[-6:] == [
        "--data-dir",
        str(tmp_path),
        "--stable-id",
        SID_A,
        "--stable-id",
        SID_B,
    ]

    pending = _local_argv(monkeypatch, platform=platform, stable_ids=None)
    assert pending[-2:] == ["--scope", stems_job.SCOPE_PENDING]
