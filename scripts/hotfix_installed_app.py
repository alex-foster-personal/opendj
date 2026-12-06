"""Hot-patch an INSTALLED Open DJ app bundle in place from this worktree (no full build).

Usage (from a clean worktree whose HEAD is the fix):
    uv run --no-sync python -m scripts.hotfix_installed_app --app "/Applications/Open DJ.app" \
        [--base <git sha>] [--dry-run] [--no-restart] [--engine-url http://127.0.0.1:7700]

What it does, in order (every step is timed):
1. base = the payload manifest's ``identity.git_sha_full`` (``--base`` overrides it);
   ``git diff --no-renames --name-status <base> HEAD`` lists what changed.
2. Classifies each path (:func:`classify`): PATCH (a plain file the full build copies into
   ``payload/app``), SPA (rebuild ``apps/webui/frontend`` and replace ``.../frontend/build``),
   IGNORE (never ships: tests, docs, CI) or REFUSE (needs a full build). One REFUSE stops the run
   before anything is written. Unknown paths are refused, never guessed.
3. Copies the files (``shutil.copy2``, the same call the payload's ``copytree`` makes), so the
   result is byte-identical to a full build's ``payload/app`` for those files. Before writing it
   proves every bundled file it replaces or deletes still holds the BASE content, so a wrong base
   is refused instead of silently mixed.
4. Refreshes ``manifest.json``: ``identity.git_sha``/``git_sha_full``/``git_branch``,
   ``sha256.app``, ``bytes.app``/``bytes.total``, the ``spa`` block when the SPA was rebuilt, and
   appends ``hotfix: [{base, head, time_utc, files}]`` so the bundle never passes for a clean build.
5. Re-seals the outer app only (payload Python files are resources, not nested code):
   ``codesign --force --timestamp=none --preserve-metadata=entitlements,requirements,flags,runtime``
   with the identity ``scripts.electron_local_sign`` resolves, then the same strict proof the full
   build runs (``verify_signed_app``). No secret is passed on a command line; a locked signing
   keychain is reported with the existing unlock command.
6. Unless ``--no-restart``: spoken 5 s warning (silver only), quit through the engine's
   ``POST /api/v1/lifecycle/quit {"force": true}`` (the page's own confirmed quit, so a loaded deck's
   quit question never holds it; AppleScript only when the engine does not answer), polled, never a
   signal, ``open`` the app, then polls ``/api/v1/build-info`` until it reports HEAD.

Why not "Restart to update": on the Electron shell the local-update install is a Tauri-only path
(``install_local_update`` is a Tauri ``invoke``, apps/webui/frontend/src/lib/rb/app-update.ts:317;
the Electron updater only reads the published electron-updater feed, apps/desktop/electron/src/updater.ts).
It also stages a replacement ``.app.tar.gz``; an in-place patch has nothing to stage.

Requirements (mini-PRD):
- ✔︎ ✅ 🎯 [if] any changed path is native, a dependency file, a state migration, the Electron shell
  or unknown [then] the run refuses before writing and names every such file [else stop].
- ✔︎ ✅ 🎯 [if] a changed path never ships (tests, docs, CI) [then] it is listed as ignored [else stop].
- ✔︎ ✅ [if] a bundled file does not hold the base content [then] the run refuses (wrong base) [else stop].
- ✔︎ ✅ [if] the patch completes [then] ``codesign --verify --deep --strict`` passes and the manifest
  carries the new sha plus a ``hotfix`` record [else stop].
- ✔︎ ✅ 🎯 [if] the installed base is not an ancestor of HEAD [then] the run prints one ``[WARN]``
  line plus the commits it removes and carries on, no refusal (``scripts.hotfix_ancestry``) [else stop].

-Claude
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any

from scripts import check_start_menu_montage
from scripts.hotfix_ancestry import AncestryError, ancestry_warning, removed_commits

REPO_ROOT = Path(__file__).resolve().parents[1]

# ----- CFG -------------------------------------------------------------------------------------
PAYLOAD_REL = Path("Contents/Resources/payload")
MANIFEST_NAME = "manifest.json"
FRONTEND_REL = "apps/webui/frontend"
SPA_BUILD_IN_APP = Path("apps/webui/frontend/build")
ENGINE_URL_DEFAULT = "http://127.0.0.1:7700"
LIFECYCLE_QUIT_PATH = "/api/v1/lifecycle/quit"
BUILD_INFO_PATH = "/api/v1/build-info"
SILVER_HOST_MARKER = "Mac-Studio"
SAY_BIN = "/usr/bin/say"
WARNING_SECONDS = 5
QUIT_TIMEOUT_S = 60
BUILD_INFO_TIMEOUT_S = 180
UNLOCK_HINT = (
    "doppler run -p general -c dev_personal -- bash private-path-redacted "
    "verify --host-label silver"
)
APP_SERVICE_ID = "com.af.music-dj-tools.desktop"
APP_LAUNCH_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
PRESERVE_METADATA = "entitlements,requirements,flags,runtime"

#: Names the payload's copytree filter drops (scripts/build_engine_payload.py skip_output_tree).
COPY_SKIPPED_NAMES = ("__pycache__", "*.pyc", "node_modules", "target", "test-results", ".svelte-kit")
#: Dependency manifests and locks: a change means a different pylib/runtime/node closure.
DEPENDENCY_NAMES = (
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "requirements.txt",
    "Cargo.toml",
    "Cargo.lock",
    "Package.swift",
    "Package.resolved",
    ".python-version",
    "MANIFEST.in",
)
NATIVE_SUFFIXES = (".rs", ".swift", ".c", ".cc", ".cpp", ".h", ".hpp", ".m", ".mm", ".so", ".dylib", ".a", ".metal")
#: apps/ subtrees compiled into a binary, or packed into the Electron shell (app.asar needs a
#: tsc build, an asar repack and a new ElectronAsarIntegrity hash in Info.plist: not hot-patched).
REFUSED_APP_TREES = {
    "apps/desktop/": "the desktop shell (Electron app.asar / Tauri / native helpers) needs a repack",
    "apps/audio-engine/": "compiled into the odj-audio engine binary",
    "apps/live-core/": "native Rust crate",
    "apps/launcher/": "native launcher, not in the payload as code",
    "apps/track-catcher-mac/": "Swift app",
    "apps/webui/server/native/": "compiled into the waveform native wheel in pylib",
}
REFUSED_APP_GLOBS = {
    "apps/shared/state/migrations*.py": "state schema migration",
    "apps/shared/state/migrated_open.py": "state schema migration entry point",
    "apps/shared/bundled_google_oauth.json": "generated at build time from Doppler",
}
#: scripts/ files that change HOW the payload or shell is built: only a full build carries them.
REFUSED_SCRIPT_GLOBS = (
    "scripts/build_engine_payload*",
    "scripts/payload_*",
    "scripts/build_ffmpeg*",
    "scripts/electron_*",
    "scripts/ship_*",
    "scripts/sign_*",
    "scripts/third_party_licenses*",
    "scripts/build_waveform*",
)
#: Top-level trees and root files that never ship in the bundle.
IGNORED_TOP_DIRS = (
    "tests",
    "docs",
    ".planning",
    ".github",
    "specs",
    ".agents",
    ".claude",
    ".cursor",
    ".codex",
    "ci",
    "blog",
    "research",
    "spikes",
    "app_docs",
    "agents--transcript-hub",
    "agents--transcript-index",
    "ops",
    "cloud--b2b-relay",
    # Repo-side data and tooling the payload never stages (payload/app holds apps, open-dj, scripts, tools only).
    "data",
    "adws",
)
IGNORED_ROOT_GLOBS = (
    "*.md",
    "conftest.py",
    "justfile",
    "Makefile",
    "mkdocs.yml",
    "renovate.json",
    "osv-scanner.toml",
    "pylock.*.toml",
    "requirements-*.in",
    "requirements-*.txt",
    "FILETREE.md",
    "reqs.json",
    ".*",
)
GLOSSARY_MAP = "open-dj/synonym-map.json"
VOCAL_WORKER = "scripts/vocal_region_worker.py"
DEVICE_STORE_GLOBS = (
    "tools/deck-diagrams/devices/*/panel.json",
    "tools/deck-diagrams/devices/*/midi.json",
    "tools/deck-diagrams/devices/*/layout.json",
    "tools/deck-diagrams/catalog/controllers.json",
)


class HotfixError(RuntimeError):
    """The hotfix cannot proceed; the message says what to do instead."""


class Kind(Enum):
    PATCH = "patch"
    SPA = "spa"
    IGNORE = "ignore"
    REFUSE = "refuse"


@dataclass(frozen=True)
class Change:
    path: str  # repo-relative posix
    deleted: bool


@dataclass(frozen=True)
class Verdict:
    change: Change
    kind: Kind
    reason: str


@dataclass
class Plan:
    verdicts: list[Verdict] = field(default_factory=list)

    def of(self, kind: Kind) -> list[Verdict]:
        return [v for v in self.verdicts if v.kind is kind]


# ----- classification (pure) -------------------------------------------------------------------
def _match(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def _copy_skipped(path: str) -> bool:
    return any(_match(part, COPY_SKIPPED_NAMES) for part in PurePosixPath(path).parts)


def _classify_frontend(path: str) -> tuple[Kind, str]:
    inner = path[len(FRONTEND_REL) + 1 :]
    if inner.startswith(("tests/", "e2e/")) or inner.endswith(".md"):
        return Kind.IGNORE, "frontend test or doc; the payload ships only frontend/build"
    return Kind.SPA, "SPA input; rebuilt and replaced as frontend/build"


def _classify_apps(path: str) -> tuple[Kind, str]:
    for tree, why in REFUSED_APP_TREES.items():
        if path.startswith(tree):
            return Kind.REFUSE, why
    for pattern, why in REFUSED_APP_GLOBS.items():
        if fnmatch.fnmatchcase(path, pattern):
            return Kind.REFUSE, why
    if path.startswith(FRONTEND_REL + "/"):
        return _classify_frontend(path)
    if _copy_skipped(path):
        return Kind.IGNORE, "dropped by the payload copy filter"
    return Kind.PATCH, "plain file under payload/app"


def classify(path: str, shipped_scripts: frozenset[str]) -> tuple[Kind, str]:
    """Where one repo-relative path ends up in the bundle. Unknown is REFUSE, never a guess."""
    name = PurePosixPath(path).name
    top = PurePosixPath(path).parts[0]
    if name in DEPENDENCY_NAMES:
        return Kind.REFUSE, "dependency manifest or lock; the bundled closure would differ"
    if path.endswith(NATIVE_SUFFIXES):
        return Kind.REFUSE, "native source or binary; compiled at build time"
    if top == "apps":
        return _classify_apps(path)
    return _classify_outside_apps(path, top, shipped_scripts)


def _classify_outside_apps(path: str, top: str, shipped_scripts: frozenset[str]) -> tuple[Kind, str]:
    if path in (GLOSSARY_MAP, VOCAL_WORKER) or path in shipped_scripts or _match(path, DEVICE_STORE_GLOBS):
        return Kind.PATCH, "staged into payload/app by the payload build"
    if _match(path, REFUSED_SCRIPT_GLOBS):
        return Kind.REFUSE, "changes how the payload or shell is built (ffmpeg, payload, signing, packing)"
    if top == "scripts":
        return Kind.IGNORE, "scripts/ file the payload does not stage"
    if path.startswith(("open-dj/", "tools/deck-diagrams/")):
        return Kind.IGNORE, "authoring material the payload does not stage"
    if top in IGNORED_TOP_DIRS:
        return Kind.IGNORE, f"{top}/ never ships"
    if "/" not in path and _match(path, IGNORED_ROOT_GLOBS):
        return Kind.IGNORE, "root dev file; never ships"
    return Kind.REFUSE, "unknown to the hotfix path; it may ship in a way this script does not model"


def build_plan(changes: Iterable[Change], shipped_scripts: frozenset[str]) -> Plan:
    plan = Plan()
    for change in changes:
        kind, reason = classify(change.path, shipped_scripts)
        plan.verdicts.append(Verdict(change, kind, reason))
    return plan


def shipped_script_paths() -> frozenset[str]:
    """The stems/cloud worker scripts the payload stages (single home: apps.stems.worker_launch)."""
    from apps.stems.worker_launch import PAYLOAD_WORKER_SCRIPTS

    return frozenset(PAYLOAD_WORKER_SCRIPTS)


def parse_name_status(text: str) -> list[Change]:
    changes: list[Change] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        status, _, path = line.partition("\t")
        if status[:1] not in {"A", "M", "D", "T"}:
            raise HotfixError(f"unexpected git status {status!r} for {path}; diff runs with --no-renames")
        changes.append(Change(path=path, deleted=status.startswith("D")))
    return changes


# ----- git ------------------------------------------------------------------------------------
def _git(*args: str, text: bool = True) -> str:
    out = subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=text, check=False)
    if out.returncode != 0:
        raise HotfixError(f"git {' '.join(args)} failed: {out.stderr.strip() if text else out.stderr!r}")
    return out.stdout


def _git_rc(*args: str) -> tuple[int, str]:
    out = subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, check=False)
    return out.returncode, out.stdout


def _warn_if_base_not_ancestor(base: str, head: str) -> None:
    try:
        removed = removed_commits(base, head, _git_rc)
    except AncestryError as exc:
        raise HotfixError(str(exc)) from exc
    if removed:
        print(ancestry_warning(removed))


def _git_blob(rev: str, path: str) -> bytes:
    out = subprocess.run(["git", "-C", str(REPO_ROOT), "show", f"{rev}:{path}"], capture_output=True, check=False)
    if out.returncode != 0:
        raise HotfixError(f"git show {rev}:{path} failed: {out.stderr.decode().strip()}")
    return out.stdout


# ----- bundle ---------------------------------------------------------------------------------
def _payload(app: Path) -> Path:
    payload = app / PAYLOAD_REL
    if not (payload / MANIFEST_NAME).is_file():
        raise HotfixError(f"{payload / MANIFEST_NAME} not found; is {app} an Open DJ Electron bundle?")
    return payload


def _read_manifest(payload: Path) -> dict:
    return json.loads((payload / MANIFEST_NAME).read_text(encoding="utf-8"))


def _assert_bundle_holds_base(payload: Path, patches: list[Verdict], base: str, head: str) -> None:
    """Every file about to be replaced or deleted must hold base content (or already head content)."""
    wrong: list[str] = []
    for v in patches:
        target = payload / "app" / v.change.path
        expected_base = None if _added_at(base, v.change.path) else _git_blob(base, v.change.path)
        current = target.read_bytes() if target.is_file() else None
        head_bytes = None if v.change.deleted else _git_blob(head, v.change.path)
        if current not in (expected_base, head_bytes):
            wrong.append(v.change.path)
    if wrong:
        raise HotfixError(
            f"the bundle does not hold base {base[:12]} content for {len(wrong)} file(s): {', '.join(wrong[:10])}. "
            "The manifest sha is not what the bundle carries; pass the right --base or do a full build."
        )


def _added_at(base: str, path: str) -> bool:
    out = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "cat-file", "-e", f"{base}:{path}"], capture_output=True, check=False
    )
    return out.returncode != 0


def apply_patches(payload: Path, patches: list[Verdict]) -> None:
    app_root = payload / "app"
    for v in patches:
        target = app_root / v.change.path
        if v.change.deleted:
            target.unlink(missing_ok=True)
            parent = target.parent
            while parent != app_root and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / v.change.path, target)


def rebuild_spa() -> Path:
    frontend = REPO_ROOT / FRONTEND_REL
    if not (frontend / "node_modules").exists():
        _run(["pnpm", "install", "--frozen-lockfile"], cwd=frontend)
    _run(["pnpm", "run", "build"], cwd=frontend)
    from scripts.build_engine_payload import assert_spa_is_fresh

    return assert_spa_is_fresh(frontend)


# The start menu montage (PERFMODE-16004) is a git-ignored static folder: a hot fix built in a
# fresh worktree has none, and replacing the whole SPA would silently take the installed one away.
START_MENU_MONTAGE_DIR = "start-menu-montage"


def replace_spa(payload: Path, build_dir: Path) -> None:
    target = payload / "app" / SPA_BUILD_IN_APP
    staging = target.with_name("build.hotfix-new")
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(build_dir, staging, symlinks=False)
    installed_montage = target / START_MENU_MONTAGE_DIR
    if installed_montage.is_dir() and not (staging / START_MENU_MONTAGE_DIR).exists():
        shutil.copytree(installed_montage, staging / START_MENU_MONTAGE_DIR, symlinks=False)
        print(f"[OK] kept the installed {START_MENU_MONTAGE_DIR}/ (this checkout has none in static/)")
    montage = check_start_menu_montage.check_build(staging, require_asset=installed_montage.is_dir())
    if not montage.ok:
        shutil.rmtree(staging)
        raise SystemExit(
            "\n".join((*montage.lines, "[ERROR] hot fix refused: the new SPA would lose the start menu montage"))
        )
    shutil.rmtree(target)
    staging.rename(target)


def refresh_manifest(payload: Path, base: str, head: str, branch: str, files: list[str], spa_rebuilt: bool) -> dict:
    from scripts.build_engine_payload import sha256_file, sha256_tree, sole_stretch_asset, tree_bytes

    path = payload / MANIFEST_NAME
    body = json.loads(path.read_text(encoding="utf-8"))
    app_dir = payload / "app"
    body["identity"].update({"git_sha": head[:8], "git_sha_full": head, "git_branch": branch, "git_dirty": False})
    body["sha256"]["app"] = sha256_tree(app_dir)
    body["bytes"]["app"] = tree_bytes(app_dir)
    if spa_rebuilt:
        build_dir = app_dir / SPA_BUILD_IN_APP
        stretch = sole_stretch_asset(build_dir)
        body["spa"] = {
            "files": sum(1 for p in build_dir.rglob("*") if p.is_file()),
            "index_sha256": sha256_file(build_dir / "index.html"),
            "stretch_asset": stretch.name,
            "stretch_sha256": sha256_file(stretch),
        }
    now = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    body.setdefault("hotfix", []).append(
        {"base": base, "head": head, "time_utc": now, "files": files, "spa_rebuilt": spa_rebuilt}
    )
    # bytes.total excludes manifest.json itself (payload_signed_manifest scope).
    body["bytes"]["total"] = tree_bytes(payload) - path.stat().st_size
    encoded = json.dumps(body, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(".manifest-hotfix.tmp")
    temporary.write_text(encoded, encoding="utf-8")
    temporary.chmod(path.stat().st_mode & 0o777)
    os.replace(temporary, path)
    return body


def reseal_app(app: Path) -> list[str]:
    from scripts import electron_local_sign as els

    try:
        identity = els.resolve_signing_identity(dict(os.environ))
    except els.LocalSignError as exc:
        raise HotfixError(f"no signing identity: {exc}") from exc
    argv = [
        "codesign",
        "--force",
        "--timestamp=none",
        f"--preserve-metadata={PRESERVE_METADATA}",
        "--sign",
        identity,
        str(app),
    ]
    out = subprocess.run(argv, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise HotfixError(
            f"codesign failed on {app}: {(out.stderr or out.stdout).strip()}. If the signing keychain is locked, "
            f"unlock it with `{UNLOCK_HINT}` and rerun."
        )
    return els.verify_signed_app(app)


# ----- restart ---------------------------------------------------------------------------------
def _bundle_id(app: Path) -> str:
    return str(plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleIdentifier"])


def _app_pids(app: Path) -> list[int]:
    out = subprocess.run(["pgrep", "-f", f"{app}/Contents/MacOS/"], capture_output=True, text=True, check=False)
    return [int(p) for p in out.stdout.split()]


def request_force_quit(engine_url: str, opener: Callable[..., Any] = urllib.request.urlopen) -> None:
    """Ask the running app to quit through its own confirmed-quit path (session snapshot flushed, no dialog).

    An AppleScript quit opens the app's quit question whenever a deck is loaded or a recording runs, and then
    waits on a person; the engine's lifecycle route skips that question by design (INSTALL-21).
    """
    request = urllib.request.Request(
        engine_url + LIFECYCLE_QUIT_PATH,
        data=json.dumps({"force": True}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener(request, timeout=5) as reply:
        if reply.status != 200:
            raise HotfixError(f"{engine_url}{LIFECYCLE_QUIT_PATH} answered {reply.status}")


def restart_app(app: Path, engine_url: str = ENGINE_URL_DEFAULT) -> None:
    if _app_pids(app):
        if SILVER_HOST_MARKER in platform.node():
            subprocess.run([SAY_BIN, f"Open DJ restarts in {WARNING_SECONDS} seconds with fixes"], check=False)
            time.sleep(WARNING_SECONDS)
        try:
            request_force_quit(engine_url)
        except (OSError, HotfixError) as exc:
            # The engine is not answering, so the page cannot run its quit: AppleScript is the only way left.
            print(f"[WARN] lifecycle quit failed ({exc}); quitting through AppleScript, which can wait on a dialog")
            _run(["osascript", "-e", f'tell application id "{_bundle_id(app)}" to quit'], timeout=QUIT_TIMEOUT_S)
        deadline = time.monotonic() + QUIT_TIMEOUT_S
        while _app_pids(app):
            if time.monotonic() > deadline:
                raise HotfixError(
                    f"{app} did not quit within {QUIT_TIMEOUT_S}s; the patch is applied, relaunch it by hand"
                )
            time.sleep(1)
    # A clean environment, so the app never inherits this shell's proxies or secrets; AF_SERVICE_ID names its tree.
    env = {
        "HOME": os.environ["HOME"],
        "USER": os.environ["USER"],
        "PATH": APP_LAUNCH_PATH,
        "AF_SERVICE_ID": APP_SERVICE_ID,
    }
    out = subprocess.run(["/usr/bin/open", "-a", str(app)], env=env, check=False)
    if out.returncode != 0:
        raise HotfixError(f"open -a {app} exited {out.returncode}; the patch is applied, launch it by hand")


def wait_for_build(engine_url: str, head: str) -> dict:
    deadline = time.monotonic() + BUILD_INFO_TIMEOUT_S
    last = "no answer yet"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(engine_url + BUILD_INFO_PATH, timeout=5) as reply:
                info = json.loads(reply.read())
            if info.get("git_sha_full") == head:
                return info
            last = f"reports {info.get('git_sha_full')}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = str(exc)
        time.sleep(3)
    raise HotfixError(f"{engine_url}{BUILD_INFO_PATH} did not report {head} within {BUILD_INFO_TIMEOUT_S}s ({last})")


# ----- helpers ---------------------------------------------------------------------------------
def _run(argv: list[str], cwd: Path | None = None, timeout: float | None = None) -> None:
    exe = shutil.which(argv[0])
    if exe is None:
        raise HotfixError(f"{argv[0]} is not on PATH")
    out = subprocess.run([exe, *argv[1:]], cwd=cwd, check=False, timeout=timeout)
    if out.returncode != 0:
        raise HotfixError(f"{' '.join(argv)} exited {out.returncode}")


class Clock:
    def __init__(self) -> None:
        self.start = time.monotonic()
        self.mark = self.start

    def step(self, title: str) -> None:
        now = time.monotonic()
        print(f"[TIMING] {title} {now - self.mark:.1f}s", flush=True)
        self.mark = now

    def total(self) -> None:
        print(f"[TIMING] total {time.monotonic() - self.start:.1f}s", flush=True)


def print_plan(plan: Plan) -> None:
    for kind in Kind:
        for v in plan.of(kind):
            what = "delete" if v.change.deleted else kind.value
            print(f"[{kind.value.upper()}] {v.change.path} ({what}: {v.reason})")


# ----- main ------------------------------------------------------------------------------------
def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Hot-patch an installed Open DJ bundle from this worktree.")
    parser.add_argument("--app", required=True, type=Path)
    parser.add_argument("--base", help="commit the bundle was built from (default: manifest identity.git_sha_full)")
    parser.add_argument("--dry-run", action="store_true", help="classify and print the plan; write nothing")
    parser.add_argument("--no-restart", action="store_true")
    parser.add_argument("--engine-url", default=ENGINE_URL_DEFAULT)
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    clock = Clock()
    app = args.app.resolve()
    payload = _payload(app)
    manifest = _read_manifest(payload)
    wanted = args.base or manifest["identity"]["git_sha_full"]
    try:
        base = _git("rev-parse", "--verify", f"{wanted}^{{commit}}").strip()
    except HotfixError as exc:
        raise HotfixError(
            f"base {wanted} is not in this clone; fetch it (git fetch origin {wanted}) or pass --base. {exc}"
        ) from exc
    head = _git("rev-parse", "HEAD").strip()
    branch = _git("rev-parse", "--abbrev-ref", "HEAD").strip()
    if _git("status", "--porcelain").strip():
        raise HotfixError(f"{REPO_ROOT} is not clean; commit or stash first (the manifest must name a real commit)")
    print(f"[INFO] {app}: base {base[:12]} -> head {head[:12]} ({branch})")
    if base == head:
        print("[OK] the bundle is already at HEAD; nothing to do")
        return 0
    _warn_if_base_not_ancestor(base, head)
    plan = build_plan(
        parse_name_status(_git("diff", "--no-renames", "--name-status", base, head)), shipped_script_paths()
    )
    print_plan(plan)
    clock.step("diff and classify")
    refused = plan.of(Kind.REFUSE)
    if refused:
        names = "\n  ".join(f"{v.change.path}: {v.reason}" for v in refused)
        raise HotfixError(f"{len(refused)} change(s) cannot be hot-patched; do a full build:\n  {names}")
    patches, spa = plan.of(Kind.PATCH), plan.of(Kind.SPA)
    if not patches and not spa:
        print("[OK] nothing in the diff ships in the bundle; only the manifest would change. Nothing written.")
        return 0
    _assert_bundle_holds_base(payload, patches, base, head)
    clock.step("verify bundle holds base")
    if args.dry_run:
        print(
            f"[DRY-RUN] would patch {len(patches)} file(s), rebuild SPA: {bool(spa)}, re-seal, "
            f"{'no restart' if args.no_restart else 'restart'}"
        )
        clock.total()
        return 0
    if not os.access(payload / "app", os.W_OK):
        raise HotfixError(f"{payload / 'app'} is not writable by this user")
    build_dir = rebuild_spa() if spa else None
    if spa:
        clock.step("SPA build")
    apply_patches(payload, patches)
    if build_dir is not None:
        replace_spa(payload, build_dir)
    clock.step("copy files")
    files = sorted(v.change.path for v in [*patches, *spa])
    refresh_manifest(payload, base, head, branch, files, spa_rebuilt=build_dir is not None)
    clock.step("refresh manifest")
    for line in reseal_app(app):
        print(line)
    clock.step("re-seal and verify signature")
    if not args.no_restart:
        restart_app(app, args.engine_url)
        info = wait_for_build(args.engine_url, head)
        print(f"[OK] running app reports {info['git_sha_full']}")
        clock.step("restart and prove build")
    clock.total()
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        return run(parse_args(argv))
    except HotfixError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
