"""Filesystem access probes for setup folder paths."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from apps.shared import fs_access
from tests.engine_core.setup_folder_test_support import (  # noqa: F401
    _CAN_TEST_PERMISSION_DENIAL,
    library,
    unreadable,
)
from tests.platform_capabilities import posix_permission_denial_supported

# ----- the access probe ---------------------------------------------------


def test_windows_does_not_claim_posix_permission_denial_support() -> None:
    assert posix_permission_denial_supported("nt", None) is False


def test_posix_without_geteuid_does_not_claim_permission_denial_support() -> None:
    assert posix_permission_denial_supported("posix", None) is False


def test_current_process_capability_matches_real_privilege_state() -> None:
    geteuid = getattr(os, "geteuid", None)
    expected = os.name != "nt" and geteuid is not None and geteuid() != 0
    assert posix_permission_denial_supported(os.name, geteuid) is expected


@pytest.mark.skipif(
    not _CAN_TEST_PERMISSION_DENIAL,
    reason="platform cannot create a real chmod-based permission denial",
)
def test_a_blocked_directory_reads_as_denied_not_as_empty(
    unreadable: Path,
) -> None:
    probe = fs_access.probe_readable(unreadable)
    assert probe.exists is True
    assert probe.readable is False
    assert probe.denied is True
    assert "refused" in probe.detail


def test_a_readable_directory_reads_as_readable(library: Path) -> None:
    probe = fs_access.probe_readable(library)
    assert (probe.exists, probe.readable, probe.denied) == (True, True, False)


def test_a_missing_directory_is_absent_not_denied(tmp_path: Path) -> None:
    """Three different problems, three different answers."""
    probe = fs_access.probe_readable(tmp_path / "nope")
    assert (probe.exists, probe.readable, probe.denied) == (False, False, False)


def test_a_file_where_a_directory_was_expected_says_so(tmp_path: Path) -> None:
    target = tmp_path / "a-file"
    target.write_text("x", encoding="utf-8")
    probe = fs_access.probe_readable(target)
    assert probe.readable is False
    assert probe.denied is False
    assert "not a directory" in probe.detail


@pytest.mark.skipif(
    not _CAN_TEST_PERMISSION_DENIAL,
    reason="platform cannot create a real chmod-based permission denial",
)
def test_denied_roots_is_the_caveat_list(library: Path, unreadable: Path) -> None:
    probes = fs_access.probe_all([library, unreadable])
    assert fs_access.denied_roots(probes) == [str(unreadable)]


def test_probe_all_drops_duplicates_and_keeps_order(library: Path) -> None:
    probes = fs_access.probe_all([library, library])
    assert [probe.path for probe in probes] == [str(library)]
