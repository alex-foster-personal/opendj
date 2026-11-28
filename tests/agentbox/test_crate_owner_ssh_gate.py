"""The reverse-sync key is read-only and cannot become a Mac shell."""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from apps.agentbox import crate_owner_ssh_gate as cosg
from apps.agentbox.crate_owner_ssh_gate import (
    GateDenied,
    authorized_key_line,
    plan_args,
    rsync_sender_args,
)


def test_authorized_key_is_forced_and_disables_interactive_ssh() -> None:
    line = authorized_key_line("ssh-ed25519 AAAATEST comment")

    assert f'command="cd {cosg.OWNER_REPO} && exec ' in line
    assert '-m apps.agentbox.crate_owner_ssh_gate"' in line
    assert "no-port-forwarding" in line
    assert "no-pty" in line
    assert line.endswith("ssh-ed25519 AAAATEST crate-media-sync")


def test_authorized_key_module_cli_uses_importable_gate_name(tmp_path: Path) -> None:
    public_key = tmp_path / "crate.pub"
    public_key.write_text("ssh-ed25519 AAAATEST comment\n", encoding="utf-8", newline="\n")

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "apps.agentbox.crate_owner_ssh_gate",
            "--authorized-key",
            str(public_key),
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert len(result.stdout.splitlines()) == 1
    line = result.stdout.strip()
    assert '-m apps.agentbox.crate_owner_ssh_gate"' in line
    assert "-m __main__" not in line
    assert line.startswith("no-agent-forwarding,no-port-forwarding,no-pty,no-user-rc,no-X11-forwarding,")
    assert line.endswith("ssh-ed25519 AAAATEST crate-media-sync")
    assert line == authorized_key_line("ssh-ed25519 AAAATEST comment")


def test_authorized_key_comment_names_the_role_not_a_host() -> None:
    """#5639: the agentbox name is config (MDT_AGENTBOX_HOST), so the key comment is neutral."""
    assert cosg.KEY_COMMENT == "crate-media-sync"


def test_owner_repo_derives_from_home_not_a_hardcoded_name() -> None:
    """#910: no personal home name is hardcoded -- OWNER_REPO is $HOME-relative."""
    assert cosg.OWNER_REPO == Path.home() / "code" / "music-dj-tools"


def test_home_source_roots_are_relative_to_the_given_home() -> None:
    """Pure helper, proven against an obviously-fake home (not this machine's
    real one), so the derivation -- not a coincidence of the test machine's
    own $HOME -- is what is under test.
    """
    home = Path("/nonexistent-test-home")
    assert cosg._home_source_roots(home) == (
        home / "Music",
        home / "Documents",
        home / "Library" / "Pioneer" / "rekordbox" / "share",
    )
    assert cosg.ALLOWED_SOURCE_ROOTS[:3] == cosg._home_source_roots(Path.home())


def test_legacy_source_homes_env_adds_optional_roots(monkeypatch, tmp_path) -> None:
    legacy_home = tmp_path / "legacy"
    monkeypatch.setenv(cosg.LEGACY_SOURCE_HOMES_ENV, str(legacy_home))
    assert (legacy_home / "Music") in cosg._legacy_source_roots()


def test_legacy_source_homes_env_unset_grants_no_legacy_roots(monkeypatch) -> None:
    monkeypatch.delenv(cosg.LEGACY_SOURCE_HOMES_ENV, raising=False)
    assert cosg._legacy_source_roots() == ()


def test_plan_gate_accepts_only_crate_selection_flags() -> None:
    tokens = shlex.split("mdt-crate-plan --playlist 'Base House' --full --crate-root /data/mdt-crate")

    assert plan_args(tokens) == [
        "--playlist",
        "Base House",
        "--full",
        "--crate-root",
        "/data/mdt-crate",
    ]

    with pytest.raises(GateDenied, match="flag denied"):
        plan_args(["mdt-crate-plan", "--data-dir", "/etc/passwd"])


def test_rsync_gate_accepts_sender_mode_and_rejects_writes_or_other_roots() -> None:
    source_root = f"{cosg.ALLOWED_SOURCE_ROOTS[0]}/"
    sender = [
        "rsync",
        "--server",
        "--sender",
        "-logDtpre.iLsfxCIvu",
        ".",
        source_root,
    ]
    assert rsync_sender_args(sender) == sender[1:]

    with pytest.raises(GateDenied, match="sender mode"):
        rsync_sender_args(["rsync", "--server", ".", source_root])
    with pytest.raises(GateDenied, match="outside approved"):
        rsync_sender_args(["rsync", "--server", "--sender", ".", "/private/etc/"])
    with pytest.raises(GateDenied, match="mutation option"):
        rsync_sender_args(
            [
                "rsync",
                "--server",
                "--sender",
                "--remove-source-files",
                ".",
                source_root,
            ]
        )


def test_gate_rejects_shell_commands() -> None:
    with pytest.raises(GateDenied, match="not rsync"):
        rsync_sender_args(["bash", "-lc", "id"])
