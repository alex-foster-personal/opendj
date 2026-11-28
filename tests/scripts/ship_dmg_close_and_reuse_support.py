"""Shared helpers for ship-dmg close-and-reuse tests (issue #11050 split).

The quit tests source the shipped helpers in library mode and drive them against
a disposable process. They deliberately never touch the real Open DJ: it holds
an open library database, and quitting a running deck to assert that we can quit
it risks the truncation the no-signal contract exists to prevent.

Regression lines:

* a non-exiting app must be reported, not signalled out from under a deck;
* an app exiting during polling must be noticed;
* the default path must actually send the quit;
* direct library-mode execution must not report success without shipping;
* artifact search must inspect sibling build worktrees; and
* skipped candidates must say which file and why.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SHIP = REPO / ".agents" / "skills" / "ship-dmg" / "scripts" / "ship_dmg.sh"


def _target_needing_install() -> str:
    """A target sha this machine is definitely NOT already at.

    A fixed offset like origin/main~3 makes a test that skips itself whenever
    the fleet happens to be in sync at that commit, and the fleet moves under
    these tests all day: two of them went UNAVAILABLE mid-review for exactly
    that reason. Read what is actually installed and pick a commit that
    differs, so the artifact search really runs.
    """
    installed = ""
    manifest = Path("/Applications/Open DJ.app/Contents/Resources/payload/manifest.json")
    if manifest.exists():
        import json as _json

        # An unreadable manifest means "unknown installed build", which is
        # safe here: every candidate then differs from it, so the search still
        # runs. Narrow, because a bug in this helper should surface.
        try:
            installed = _json.loads(manifest.read_text())["identity"]["git_sha_full"]
        except (OSError, ValueError, KeyError, TypeError):
            installed = ""
    installed_tree = ""
    if installed:
        installed_tree = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", f"{installed}^{{tree}}"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        ).stdout.strip()
    candidates = subprocess.run(
        ["git", "-C", str(REPO), "rev-list", "-n", "40", "origin/main"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    ).stdout.split()
    for sha in candidates:
        if sha == installed:
            continue
        tree = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", f"{sha}^{{tree}}"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        ).stdout.strip()
        if tree and tree != installed_tree:
            return sha
    # `return` because pytest.skip is NoReturn but pytest is not importable in
    # the mypy measurement env, so the checker cannot see that and reads this
    # function as falling off the end of a `-> str`.
    return pytest.skip("UNAVAILABLE: no recent commit differs from the installed build")


def _write_completion_marker(dmg: Path, sha: str = "stamp") -> None:
    """A marker genuinely bound to the file's bytes, as the recipe writes it.

    Line 1 is the build stamp, line 2 the artifact digest. A placeholder
    digest here would be refused by the marker gate, so a test that only
    wanted to get PAST that gate would fail for a reason it was not testing.
    """
    digest = hashlib.sha256(dmg.read_bytes()).hexdigest()
    dmg.with_name(dmg.name + ".complete").write_text(f"{sha} 2026-01-01T00:00:00Z\n{digest}\n", encoding="utf-8")


# Ambient values from the developer's own shell that must never reach a test
# asserting "no env" behaviour: the lane label (OPS-09) and the agentbox
# install flag (OPS-03; PR #1070 thread r3930091080 found the flag leaking
# through this file's source probes, which inherit os.environ).
_AMBIENT_SHIP_FLAGS = ("MDT_LANE_LABEL", "MDT_AGENTBOX_INSTALL_ENABLED")


def scrub_ambient_ship_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear ship-dmg env flags that must not leak into subprocess probes."""
    for name in _AMBIENT_SHIP_FLAGS:
        monkeypatch.delenv(name, raising=False)


def _env_without_lane_label(**overrides: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _AMBIENT_SHIP_FLAGS}
    env.update(overrides)
    return env


def _local_ship_machine() -> str | None:
    """The name ship_dmg.sh will treat as THIS machine, or None.

    Mirrors the runner's own `_local_machine_name` (Darwin + `hostname` +
    scutil ComputerName/LocalHostName): on the Air, `hostname` alone is a
    router-assigned UUID, so `socket.gethostname()` alone under-detects it
    (hit Wed 2 Sep 2026, ship_dmg.sh:289-299). A machine it does not
    recognise would drive the remote ssh path, which is not what these
    tests are about, so they report the capability unavailable instead.
    """
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return None
    names = socket.gethostname()
    for scutil_key in ("ComputerName", "LocalHostName"):
        result = subprocess.run(["scutil", "--get", scutil_key], capture_output=True, text=True, check=False)
        names += " " + result.stdout.strip()
    names = names.lower()
    for name in ("air", "silver"):
        if name in names:
            return name
    return None


# `set --` before sourcing is load bearing: a sourced script inherits the
# CALLER's positional parameters, so ship_dmg.sh would parse this probe's
# arguments as its own, hit an unrecognized flag and exit 2 during the
# source. The probe then printed nothing at all, which is the empty output
# that reads exactly like a failed assertion about the quit logic.
#
# `set +e` after it is load bearing for the same family of reason: sourcing
# ran ship_dmg.sh's own `set -euo pipefail` in this shell, and the timeout
# path's deliberate rc=1 would end the probe before it could report it.
#
# The machine name comes from the script's OWN `LOCAL_NAME`, so the probe
# takes the same local branch a real rollout takes. A name not in the machine
# table falls through to an ssh with an empty host, which fails, which makes
# the running check answer "not running" and the quit look instantly
# successful: a green result produced entirely by asking the wrong machine.
QUIT_PROBE = """
set -uo pipefail
ship="$1"; bundle="$2"; budget="$3"
export MDT_SHIP_DMG_LIB_ONLY=1
set --
source "$ship"
set +e
if [ "$LOCAL_NAME" = "other" ]; then echo "unavailable=$LOCAL_NAME"; exit 0; fi
_m_quit_one_app "$LOCAL_NAME" "$bundle" "$budget" 0 >/dev/null 2>&1
echo "rc=$?"
"""

# Same, but send_quit=1 (the DEFAULT path) and stdout kept, so the test can
# see that the quit was actually announced rather than the wait path taken.
#
# OPENDJ_LIVE_LOCK_PATH points at a lock that does not exist, ON PURPOSE.
# The send path first tries POST /api/v1/lifecycle/quit {"force":true} on
# the port named by the REAL engine lock in the user's library dir, whatever
# bundle it was asked to close. Without this line the probe sent that force
# quit to the live Open DJ on any Mac the script recognizes (measured on
# demon-llama, Fri 2 Oct 2026, the first run after OPS-50 taught the script
# its name; the app survived, the test failed on the lifecycle wording). An
# absent lock makes that branch unavailable, which is the AppleScript branch
# this test is about. Same seam test_ship_dmg_lifecycle_fallback.py uses.
SEND_QUIT_PROBE = """
set -uo pipefail
ship="$1"; bundle="$2"; budget="$3"
export MDT_SHIP_DMG_LIB_ONLY=1
export OPENDJ_LIVE_LOCK_PATH="$bundle/no-such-engine.lock"
set --
source "$ship"
set +e
if [ "$LOCAL_NAME" = "other" ]; then echo "unavailable=$LOCAL_NAME"; exit 0; fi
_m_quit_one_app "$LOCAL_NAME" "$bundle" "$budget" 1 2>/dev/null
echo "rc=$?"
"""


def _disposable_app(tmp_path: Path) -> Path:
    """A runnable throwaway .app whose executable path ps can report.

    A plain COPY of a system binary is SIGKILLed on launch: copying breaks
    Apple's code signature and the kernel refuses the image. Re-signing it
    ad hoc is what makes the fixture able to run at all, and without it every
    probe below reports "not running", which is indistinguishable from a
    clean quit. That is a fixture failure wearing a passing result's clothes.
    """
    bundle = tmp_path / "Sleeper.app"
    macos = bundle / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    exe = macos / "Sleeper"
    # copy, NOT copy2: /bin/sleep carries the SIP `restricted` flag, and
    # copy2's copystat cannot reproduce it, so it raises before the fixture
    # even exists.
    shutil.copy("/bin/sleep", exe)
    exe.chmod(0o755)
    subprocess.run(
        ["codesign", "--force", "-s", "-", str(exe)],
        capture_output=True,
        check=False,
        timeout=60,
    )
    return bundle


STAGE_PROBE = """
set -uo pipefail
ship="$1"; src="$2"; mode="$3"
export MDT_SHIP_DMG_LIB_ONLY=1
set --
source "$ship"
set +e
ARTIFACT_DMG="$src"
ARTIFACT_DIGEST=$(shasum -a 256 "$src" | awk '{print $1}')
if [ "$mode" = "replaced" ]; then printf 'DIFFERENT bytes\n' > "$src"; fi
_stage_artifact
echo "rc=$?"
echo "artifact_now=$ARTIFACT_DMG"
rm -f "${STAGED_DMG:-}"
"""

# Sourcing in library mode and then letting the shell exit normally. The probe
# reports the source's own rc on stdout, and the SHELL's rc is what the test
# reads off the subprocess, because those are two different things and only the
# second one sees an EXIT trap.
LIB_SOURCE_PROBE = """
set -uo pipefail
ship="$1"
export MDT_SHIP_DMG_LIB_ONLY=1
set --
source "$ship"
set +e
echo "sourced-rc=$?"
"""
