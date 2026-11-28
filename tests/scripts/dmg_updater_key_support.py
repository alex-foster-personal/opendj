"""Shared helpers for the dmg preflight updater-key tests (item H).

Split out of test_dmg_preflight_updater_key.py to keep it under the 600-line
file limit; that module re-exports every name here. Moved verbatim: the real
preflight runner, the real-signer keypair probe and the disposable tauri tree.
Not a test module, so pytest collects nothing from it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PREFLIGHT = REPO / "scripts" / "dmg_preflight.sh"
TAURI_CONF = REPO / "apps" / "desktop" / "src-tauri" / "tauri.conf.json"


def _report_line(out: str) -> str:
    lines = [line for line in out.splitlines() if line.startswith("REPORT TO USER:")]
    assert len(lines) == 1, f"expected exactly one report line:\n{out}"
    return lines[0]


def _updater_artifacts_are_on() -> bool:
    import json

    conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
    wants = conf.get("bundle", {}).get("createUpdaterArtifacts") is True
    pubkey = (conf.get("plugins", {}).get("updater", {}) or {}).get("pubkey") or ""
    return wants and bool(pubkey.strip())


def _run_preflight_key(value: str | None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop("MDT_MACOS_SIGNING_IDENTITY", None)
    env.pop("MDT_MACOS_NOTARY_KEYCHAIN_PROFILE", None)
    env["MDT_SHIP_UNSIGNED"] = "1"
    if value is None:
        env.pop("TAURI_SIGNING_PRIVATE_KEY", None)
    else:
        env["TAURI_SIGNING_PRIVATE_KEY"] = value
    return subprocess.run(
        [str(PREFLIGHT)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=env,
        cwd=REPO,
    )


def _require_signer() -> None:
    """The pairing check runs THROUGH cargo-tauri, so without it there is
    nothing to measure.

    The Ubuntu pytest lane installs cargo but not tauri-cli, where the
    production script correctly reports that the pairing could not be
    measured. A test that expects the signer's own verdict there is asserting
    against a capability the machine does not have, which is a false alarm,
    not a finding.
    """
    if shutil.which("cargo") is None:
        pytest.skip("UNAVAILABLE: cargo is not installed, so the signer cannot run")
    probe = subprocess.run(
        ["cargo", "tauri", "--version"],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip(
            "UNAVAILABLE: cargo-tauri is not installed, so the updater key cannot "
            "be signed with or paired; the preflight reports that as unmeasured"
        )


def _generate_keypair(tmp_path: Path) -> tuple[str, str]:
    """A REAL minisign keypair from the real tauri signer, or skip.

    No fabricated key material: the pairing check under test compares key ids
    that only a genuine signer can produce, so a made-up string would exercise
    the malformed-key branch instead of the pairing branch.
    """
    _require_signer()
    key = tmp_path / "probe.key"
    gen = subprocess.run(
        ["cargo", "tauri", "signer", "generate", "-w", str(key), "-p", ""],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if not key.exists() or not key.with_suffix(".key.pub").exists():
        pytest.skip(f"UNAVAILABLE: cargo-tauri could not generate a keypair: {gen.stderr[-200:]}")
    return key.read_text().strip(), key.with_suffix(".key.pub").read_text().strip()


def _tree_with_pubkey(tmp_path: Path, pubkey: str) -> Path:
    """A disposable tree whose tauri.conf.json carries the given pubkey."""
    root = tmp_path / "tree"
    conf_dir = root / "apps" / "desktop" / "src-tauri"
    conf_dir.mkdir(parents=True, exist_ok=True)
    import json as _json

    (conf_dir / "tauri.conf.json").write_text(
        _json.dumps(
            {
                "bundle": {"createUpdaterArtifacts": True},
                "plugins": {"updater": {"pubkey": pubkey}},
            }
        ),
        encoding="utf-8",
    )
    return root
