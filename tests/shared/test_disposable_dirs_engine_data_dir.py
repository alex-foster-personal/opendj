"""The fixture-dir guard protects the Linux engine data dir (issue #15388, windows-parity F16).

[if] the fixture-dir guard runs on Linux [then] the engine data dir from engine_data_dir() under the account home is a protected root, [else stop].
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from apps.shared import disposable_dirs
from apps.shared.engine_data_dir import engine_data_dir
from apps.shared.paths import PROJECT_ROOT

pytestmark = pytest.mark.requirement("PLATFORM-15797")


def test_linux_protects_the_engine_data_dir_under_the_account_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] protected_roots runs with the platform taken as Linux [then] it includes the account home's engine data dir and refuse_protected_target refuses a directory inside it, naming that root, [else stop]."""
    home = disposable_dirs._account_home()
    linux_root = engine_data_dir(platform="linux", env={}, home=home)
    assert linux_root == home / ".local" / "share" / "com.opendj.desktop"
    assert linux_root in disposable_dirs.protected_roots(platform="linux")
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(SystemExit, match="refusing to use") as refused:
        disposable_dirs.refuse_protected_target(linux_root / "state")
    assert str(linux_root.resolve()) in str(refused.value)


def test_an_environment_pointed_at_a_scratch_target_is_still_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] XDG_DATA_HOME or HOME points at a scratch fixture target [then] that target is still accepted on Linux, because no root is read from the environment, [else stop]."""
    target = tmp_path / "xdg" / "com.opendj.desktop"
    target.mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    disposable_dirs.refuse_protected_target(target)


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_macos_and_windows_roots_are_unchanged(platform: str) -> None:
    """[if] the platform is macOS or Windows [then] no Linux engine data dir is added to the roots, [else stop]."""
    home = disposable_dirs._account_home()
    roots = disposable_dirs.protected_roots(platform=platform)
    assert roots[:3] == (
        PROJECT_ROOT / "data",
        home / "Library" / "Pioneer",
        home / "Library" / "Application Support" / "com.opendj.desktop",
    )
    assert engine_data_dir(platform="linux", env={}, home=home) not in roots
