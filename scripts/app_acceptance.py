#!/usr/bin/env python3
"""Installed-app acceptance: prove an installed Open DJ build really works (OPS-54..OPS-57).

Runs ON the target Mac against an installed ``.app``, in an isolated HOME, and
drives the app only through its own HTTP surface (agent-native parity). Stdlib
only, Python 3.11+ (acceptance.sh checks), so it runs from a copied file with no
environment at all. ``private-path-redacted`` is the
operator entry point (it ships this file and the fixture to a remote Mac);
``ship_dmg.sh`` calls that after an install. ADR: private-path-redacted

Every check is a PRESENCE check with a control, and a check that cannot
measure reports UNKNOWN, which fails the run exactly like FAIL
(private-path-redacted). The JSON result file is the contract.

Requirements (statuses per the house docstring convention):

- ✔︎ ✅ OPS-54 isolation: the app runs with HOME pointed at a per-run root, so
  its app data dir (library, state.db, engine logs) is a fresh empty dir; the
  run refuses silver outright, refuses when another instance of the same
  bundle identifier is running (the single-instance plugin would hand our
  launch to it),   resolves the shell's app-data path from the launch env
  before ``open`` and refuses (exit 2) when that path is outside the run home
  or at/inside the real app data dir, proves the engine's own reported
  data_dir is the isolated one BEFORE writing anything, and proves afterwards
  that the real data dir's state.db and its WAL sidecars hold the same bytes
  as before. The Tauri shell derives a WKWebsiteDataStore id from the per-run
  data dir; the harness snapshots ``WebsiteData/Default`` and
  ``WebsiteData/<uuid-of-real-data-dir>`` under the account home and those
  two must be unchanged.
  - [if] the resolved app-data path is outside the run home or at the real store
    [then ⛔️] exit 2 before launching anything
  - [if] the host is silver [then ⛔️] exit 2 before launching anything
  - [if] /setup/status reports a data_dir outside the run root [then ⛔️]
    `isolation` FAILs, the app is quit and the run stops before any import
  - [if] the content digest (sha256) of the real state.db or of a WAL sidecar
    differs after the run, or either read fails [then ⛔️]
    `real_store_untouched` FAILs. Identical bytes under a new mtime pass.
  - [if] the host has no real state.db to protect and no acceptance sentinel was
    written [then ⛔️] `real_store_untouched` is UNKNOWN, not PASS
  - [if] the real WebKit Default store or the real data-dir UUID store changes during the run
    [then ⛔️] `real_store_untouched` FAILs
- ✔︎ ✅ OPS-55 checks, each PASS/FAIL/UNKNOWN with numbers. Check ids the
  result can carry: `isolation`, `manifest_sha`, `first_run_import`,
  `deck_load`, `audio_plays`, `memory`, `stems_lyrics`, `analysis`,
  `analysis_speed`, `gatekeeper`, `bundle_unchanged`, `restore_after_quit`, `ax_named_controls`,
  `clean_quit`, `real_store_untouched`, `harness_cleanup` and `harness`.
  The last two appear only when the harness had to signal a leftover process
  or crashed. `memory` runs before stems start, empties deck 1, takes a
  settled footprint sample, runs six load/eject cycles and takes another; it
  FAILs when the deck footprint (renderer plus engine process, job workers
  reported apart) grows more than 5 MB per cycle or sits at or above the
  performance-register warn line (PERF-17246).
  - [if] the running engine's build-info sha differs from --expect-sha
    [then ⛔️] `manifest_sha` FAILs
  - [if] the meter reads no audible level while a deck plays, or the output
    is not silent after pause [then ⛔️] `audio_plays` FAILs; when the paused
    playhead is frozen but the meter still reads a fresh level, the meter
    itself is suspect and `audio_plays` is UNKNOWN
  - [if] a stems job reports success but no bundle exists for the track
    [then ⛔️] `stems_lyrics` FAILs naming the job id and its duration
  - [if] the pending-scope stems job fails, or selects the truncated control
    the library already counts as cannot-be-made [then ⛔️] `stems_lyrics` FAILs
  - [if] the explicit decode-control job (stable_ids = the truncated control)
    succeeds, or fails without naming it [then ⛔️] `stems_lyrics` FAILs
  - [if] the first fresh audible meter reading comes later than
    AUDIBLE_WITHIN_S after play, or never [then ⛔️] `audio_plays` FAILs
- ✔︎ ✅ OPS-17239 alpha.3 controls (Sat 5 Dec 2026). `gatekeeper` runs first:
  a quarantined, unapproved app is judged by spctl (accepted as Notarized
  Developer ID is what lets a person press Open) and its quarantine flag is
  cleared before launch, so a headless run never parks on the prompt.
  `bundle_unchanged` compares the bundle's file list and
  `codesign --verify --deep --strict` before launch and after quit, then
  relaunches over the lock file the quit left and quits, then relaunches once
  more to run a stems job and an analysis job and quits, comparing after every
  step (INSTALL-17254: the second alpha.3 build wrote 20 .pyc on relaunch).
  `analysis_speed` reports the budget apart from correctness, with the
  machine's load (load per core, swap used, memory free) sampled during the
  poll, which runs to ANALYSIS_HARD_DEADLINE_S.
  - [if] spctl rejects the quarantined app [then ⛔️] `gatekeeper` FAILs and
    the app is not launched
  - [if] any path under the .app is added, removed or changed, or the seal
    breaks [then ⛔️] `bundle_unchanged` FAILs naming the paths
  - [if] that happens only on a relaunch or in a job after one [then ⛔️]
    `bundle_unchanged` FAILs naming the step; a relaunch that does not boot,
    or jobs that ran no worker, leave it UNKNOWN
  - [if] the budget is missed on a machine measured as loaded [then]
    `analysis_speed` is SLOW_MACHINE, listed in `slow_checks`, and does not
    fail the run; on an unloaded machine [then ⛔️] it FAILs
  - [if] a lane wrote no record for any track by the hard deadline
    [then ⛔️] `analysis` FAILs naming the lane
  - [if] a bundle lacks one of vocals, drums, bass, other, or one of them does
    not stream back real bytes [then ⛔️] it is not a bundle and `stems_lyrics` FAILs
  - [if] the 2 s sample after pause holds a fresh audible level or a moving
    playhead [then ⛔️] `audio_plays` does not pass, whatever was read before it
  - [if] the per-track stems enqueue fails or does nothing
    [then ⛔️] `stems_lyrics` FAILs even when a real bundle exists
  - [if] any import job this run did not start is present [then ⛔️]
    `first_run_import` is UNKNOWN
  - [if] the foreign-import control job is absent from the jobs list [then ⛔️]
    `first_run_import` FAILs (must not PASS on absence)
  - [if] quit takes longer than QUIT_TOTAL_MAX_S, the engine exits slower
    than ENGINE_SIGTERM_EXIT_MAX_MS after SIGTERM, any SIGKILL sweep ran, or a
    process from the bundle or run root, or a renderer this launch owned,
    survives [then ⛔️] `clean_quit` FAILs
  - [if] a sigterm-ignoring child survives quit or the shell had to SIGKILL [then ⛔️]
    `clean_quit` FAILs; a clean quit does not FAIL for absence of SIGKILL alone
  - [if] the sigkill control child is invisible or quit_problems ignores survivors
    and SIGKILL lines [then ⛔️] `clean_quit` FAILs before the real quit
  - [if] the renderers this launch owns cannot be told apart from another
    app's (the ownership lookup is unavailable or fails) [then ⛔️] `memory`
    is UNKNOWN and `clean_quit` is UNKNOWN: no webview figure is reported
    and no "0 survivors" is claimed
  - [if] a running app's Info.plist cannot be read or parsed [then ⛔️] exit 2
    naming its pid and bundle: it might be another instance of this app
- ✔︎ ✅ OPS-56 JSON result + exit code: 0 only when every check is PASS (or
  SLOW_MACHINE); 1 on any FAIL/UNKNOWN; 2 when a precondition refused the run. Every written
  result records the fixture schema, the sha256 of the fixture.json bytes,
  and the sha256 of the verified track bytes in manifest order (null content
  digest when the fixture was not verified).
  - [if] any check is UNKNOWN [then ⛔️] exit 1 and overall FAIL
  - [if] fixture staging fails [then ⛔️] a REFUSED result is written and the process exits 2
- ✔︎ ✅ OPS-57 shell-agnostic: shell specifics (data dir, launch, process
  family, renderer processes, quit log) live behind the Shell class; the
  checks only use HTTP. A WebKit process belongs to this launch only when
  macOS names the launched app's pid as its responsible process.
- ✔︎ OPS-57 Electron: a bundle with Contents/Resources/app.asar runs as
  ElectronShell, launched with HOME and CFFIXED_USER_HOME both set to the run
  root, with the same fixture, checks and bounds as Tauri.
  - [if] an Electron bundle (app.asar plus payload manifest) is detected as
    TauriShell [then ⛔️] its renderers are looked for under WebKit and the
    run cannot measure memory or a clean quit
  - [if] the Electron launch omits CFFIXED_USER_HOME [then ⛔️] the resolved
    app-data path is the real store and the run REFUSES before launch (exit 2)
  - [if] a bundle has neither app.asar nor a payload manifest [then ⛔️] exit 2
- ✔︎ ✅ OPS-60 analysis: after the folder import, with no rekordbox master.db
  under the run HOME and the import job in folder mode, the check drives the
  same HTTP a new user does. GET /tracks/index must answer 200,
  POST /analysis-queue/run must answer 202, and every
  POST /ahead-analysis/bump must answer 200. Another status fails the
  check, and a stored result cannot clear it. When those calls succeed,
  the check reads the stored result. A job
  phase of done is recorded and never a pass. Each known-answer track must
  show BPM in its band, a beatgrid whose first beat is the constructed time,
  the expected key, a waveform, and a finite loudness. The truncated mp3
  must show a per-track error and must not be the reason the others have
  no stored result.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import ctypes
import signal
import hashlib
import json
import math
import os
import plistlib
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:  # run as `python -m scripts.app_acceptance` or imported by tests
    from scripts.app_acceptance_harness import _restore_negative_carrier, _write_fd_all
except ImportError:  # run as a file, `python scripts/app_acceptance.py`
    from app_acceptance_harness import _restore_negative_carrier, _write_fd_all  # type: ignore[no-redef]

# ----- CFG ------------------------------------------------------------------
SCHEMA = "opendj-app-acceptance/v1"
FIXTURE_SCHEMA = "opendj-acceptance-fixture/v1"
# Sidecar inside the staged library. Folder import ingests audio only, so this
# file is not a track. It is the load-time identity, not a later rehash.
STAGED_FIXTURE_IDENTITY = ".opendj-fixture-identity.json"
# Platform binaries, resolved once. A PATH `ps` or `scutil` must not decide the verdict.
_PS_BIN = next((p for p in ("/bin/ps", "/usr/bin/ps") if os.access(p, os.X_OK)), "")
_FOOTPRINT_BIN = "/usr/bin/footprint"
_SCUTIL_BIN = "/usr/sbin/scutil" if os.access("/usr/sbin/scutil", os.X_OK) else ""
_HOSTNAME_BIN = "/bin/hostname" if os.access("/bin/hostname", os.X_OK) else ""
_HOST_IDENTITY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,253}$")
BOOT_TIMEOUT_S = 120
IMPORT_TIMEOUT_S = 180
PAGE_TIMEOUT_S = 60
LOAD_TIMEOUT_S = 60
PLAY_SAMPLE_S = 5.0
PLAY_START_MAX_S = 5.0
PAUSE_SILENCE_MAX_S = 5.0
# The first FRESH meter reading at or above RMS_AUDIBLE_MIN must come this soon after play.
AUDIBLE_WITHIN_S = 3.0
STEMS_TIMEOUT_S = 900
LYRICS_TIMEOUT_S = 600
# All known-answer fixture tracks, plus the corrupt control, must finish
# inside this. The live run records the measured seconds in the check numbers.
# Cold beatgrid on demon-llama (Wed 7 Oct 2026, 7 short tracks) wrote
# the last key at 273 s. 180 s expired during the model load.
ANALYSIS_BUDGET_S = 360
# The poll keeps going past the budget to this, so a slow lane is told apart
# from a lane that never writes (alpha.3 on an 8 GB machine with swap 79% used
# missed the budget by 1 s; its keys landed minutes later). analysis_speed
# judges the budget; analysis fails a lane only when it wrote nothing by here.
ANALYSIS_HARD_DEADLINE_S = 900
LOAD_SAMPLE_EVERY_S = 30.0
# Success statuses for the three calls that drive analysis. Another status
# fails the check; a stored result cannot clear it.
TRACKS_INDEX_OK = 200
ANALYSIS_QUEUE_RUN_OK = 202
AHEAD_BUMP_OK = 200
QUIT_TOTAL_MAX_S = 10.0
ENGINE_SIGTERM_EXIT_MAX_MS = 5000
DURATION_TOLERANCE_MS = 1500
# A playing deck through the master: measured RMS above this. Paused: below it.
RMS_AUDIBLE_MIN = 1e-3
# private-path-redacted, RAM / decoded PCM row: acceptance FAILs at
# the same 800 / 1600 MB RSS warn and alarm lines as the in-app memory meter.
RSS_WARN_MB = 800
RSS_ALARM_MB = 1600
# PERF-17246: the memory check judges phys_footprint (what macOS charges a
# process, Activity Monitor's Memory column), not RSS. Measured on an Intel test Mac
# (Sat 5 Dec 2026, 360 s tracks in headless Chrome): after an eject and a GC
# the renderer's RSS stayed at 450-660 MB while its footprint fell to 160-320 MB,
# because freed pages stay resident (MADV_FREE) until the system wants them.
# Six cycles so a per-cycle slope is not one noisy pair of samples.
MEMORY_CYCLES = 6
# A decoded track is released by the renderer's own GC, not at eject: 2 s after
# an eject the footprint still held both decoded copies (390-485 MB), 10 s after
# it they were gone (115-204 MB) with no forced GC. Before that GC the number is
# steady too, so each sample first waits MEMORY_SETTLE_MIN_S, then polls every
# MEMORY_SETTLE_POLL_S until two polls differ by less than
# MEMORY_SETTLE_STABLE_MB, or MEMORY_SETTLE_MAX_S.
MEMORY_SETTLE_MIN_S = 15.0
MEMORY_SETTLE_POLL_S = 5.0
MEMORY_SETTLE_STABLE_MB = 5.0
MEMORY_SETTLE_MAX_S = 60.0
MEMORY_LOAD_WAIT_S = 60.0
# Retained growth per load/eject cycle above which the check FAILs (PERF-17246).
# Measured on the real Performance page without DevTools (an Intel test Mac, 360 s
# tracks, 8 cycles): settled renderer footprint within -3..+10 MB of idle on
# any one cycle, so the 6-cycle average moves about 2 MB. The acceptance's
# fixture tracks are 20 to 30 s, one decoded stereo copy 7 to 11 MB; a deck
# that kept even one copy per cycle crosses 5 MB. Reasoning and numbers:
# private-path-redacted, RAM / decoded PCM row.
MEMORY_RETAINED_PER_CYCLE_MB = 5.0
CLEANUP_SIGTERM_WAIT_S = 30
TERMINAL_LANE_STATES = ("done", "failed", "skipped", "cancelled")
# The four parts every stem bundle carries: apps/stems/artifacts.py:63 (STEM_PARTS).
# Restated because this file runs as a copied, stdlib-only script; a test pins the two together.
STEM_PARTS = ("vocals", "drums", "bass", "other")
STEM_PART_MIN_BYTES = 10_000
TERMINAL_JOB_STATES = ("succeeded", "failed", "cancelled")
REFUSED_HOST_MARKERS = ("silver",)
WEBKIT_PROCESS_MARKER = "/WebKit.framework/"
# An Electron pack carries its shell code here; a Tauri bundle never does.
ELECTRON_ASAR = "app.asar"
ACCEPTANCE_SERVICE_ID = "com.af.music-dj-tools.acceptance"
# macOS records, for every process, the app it is attributed to. WebKit's
# content, GPU and networking processes are children of launchd and run from a
# system path, so this is the only thing that ties one to the app that owns it.
LIBSYSTEM = "/usr/lib/libSystem.B.dylib"
ACCEPTANCE_ROOT = Path.home() / ".opendj-acceptance" / "runs"
# Written only when the real data dir has no state.db before launch, so the
# real_store_untouched row can detect a touch without claiming PASS on absence.
# The sentinel is a valid SQLite file (an app launch can open it) and is removed
# again on every exit path while its bytes are still the ones this run wrote.
REAL_STORE_SENTINEL_TABLE = "opendj_app_acceptance_real_store_sentinel_v1"

PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
# Over the analysis budget on a machine measured as loaded: reported, never a run failure.
SLOW_MACHINE = "SLOW_MACHINE"


# ----- result model ------------------------------------------------------------
@dataclass
class Check:
    id: str
    verdict: str = UNKNOWN
    summary: str = "not run"
    numbers: dict[str, Any] = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    defects: list[str] = field(default_factory=list)

    def set(self, verdict: str, summary: str) -> Check:
        self.verdict, self.summary = verdict, summary
        return self


@dataclass(frozen=True)
class FixtureRecord:
    """Identity from one Fixture.load. The result keeps this; it does not rehash."""

    schema: str | None = None
    manifest_sha256: str | None = None
    content_sha256: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"schema": self.schema, "manifest_sha256": self.manifest_sha256,
                "content_sha256": self.content_sha256}


class Refused(Exception):
    """A precondition refused the run before the app was touched (exit 2)."""

    def __init__(self, message: str, fixture_record: FixtureRecord | None = None) -> None:
        super().__init__(message)
        self.fixture_record = fixture_record


class Unmeasurable(Exception):
    """The instrument could not measure; the check is UNKNOWN."""

class StoreUnreadable(Exception):
    """A store file could not be read. A missing file is not this error."""

    def __init__(self, path: Path, err: OSError) -> None:
        self.path = path
        super().__init__(f"{path.name}: {type(err).__name__}: {err}")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def _log(msg: str) -> None:
    print(f"[acceptance {_now()}] {msg}", flush=True)


# ----- HTTP --------------------------------------------------------------------
class Engine:
    """The app's engine over loopback HTTP. Shell-agnostic."""

    def __init__(self, port: int) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.port = port

    def call(self, method: str, path: str, body: Any = None, timeout: float = 30,
             headers: dict[str, str] | None = None) -> tuple[int, Any, dict[str, str]]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("content-type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, _json_or_text(raw), dict(resp.headers)
        except urllib.error.HTTPError as err:
            return err.code, _json_or_text(err.read()), dict(err.headers or {})
        except (urllib.error.URLError, OSError) as err:
            # Status 0 = no HTTP answer at all (refused, reset, timeout).
            return 0, f"{type(err).__name__}: {err}", {}

    def get_size(self, path: str, timeout: float = 60) -> tuple[int, int]:
        """GET a binary body; returns (status, byte count). Status 0 = no answer."""
        try:
            with urllib.request.urlopen(self.base + path, timeout=timeout) as resp:
                return resp.status, len(resp.read())
        except urllib.error.HTTPError as err:
            return err.code, 0
        except (urllib.error.URLError, OSError):
            return 0, 0

    def get(self, path: str, timeout: float = 30) -> Any:
        status, body, _ = self.call("GET", path, timeout=timeout)
        if status != 200:
            raise Unmeasurable(f"GET {path} -> {status}: {str(body)[:300]}")
        return body


def _json_or_text(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode(errors="replace")


def _poll(fn: Callable[[], Any], timeout_s: float, interval_s: float = 1.0) -> Any:
    """Return fn()'s first truthy value, or None at the deadline."""
    deadline = time.monotonic() + timeout_s
    while True:
        value = fn()
        if value:
            return value
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval_s)


# ----- processes ----------------------------------------------------------------
@dataclass
class Proc:
    pid: int
    ppid: int
    rss_kb: int
    command: str


def _ps() -> list[Proc]:
    if not _PS_BIN:
        raise Unmeasurable("ps not found at /bin/ps or /usr/bin/ps")
    out = subprocess.run([_PS_BIN, "-axww", "-o", "pid=,ppid=,rss=,command="],
                         capture_output=True, text=True, check=True).stdout
    procs = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            procs.append(Proc(int(parts[0]), int(parts[1]), int(parts[2]), parts[3]))
    if not procs:
        raise Unmeasurable("ps listed no processes")
    return procs


def _descendants(root_pid: int, procs: list[Proc]) -> list[Proc]:
    children: dict[int, list[Proc]] = {}
    for proc in procs:
        children.setdefault(proc.ppid, []).append(proc)
    found, stack = [], [root_pid]
    while stack:
        for child in children.get(stack.pop(), []):
            found.append(child)
            stack.append(child.pid)
    return found


# pid -> the pid macOS holds responsible for it, or None when that process has exited.
ResponsibleLookup = Callable[[int], "int | None"]


def _responsible_pid(pid: int) -> int | None:
    """The owning app's pid for `pid`, from responsibility_get_pid_responsible_for_pid.

    Raises Unmeasurable when the call does not exist on this host or fails
    for a process that is still running: ownership is then unknown, never guessed.
    """
    try:
        lookup = ctypes.CDLL(LIBSYSTEM).responsibility_get_pid_responsible_for_pid
    except (OSError, AttributeError) as exc:
        raise Unmeasurable(f"process ownership lookup unavailable on this host: {exc}") from exc
    lookup.argtypes, lookup.restype = [ctypes.c_int], ctypes.c_int
    owner = int(lookup(pid))
    if owner > 0:
        return owner
    try:
        still_there = _pid_alive(pid)
    except Unmeasurable as exc:
        raise Unmeasurable(
            f"process ownership lookup failed for running pid {pid} (returned {owner})"
        ) from exc
    if not still_there:
        return None
    raise Unmeasurable(f"process ownership lookup failed for running pid {pid} (returned {owner})")


def owned_by(candidates: list[Proc], owner_pid: int, responsible: ResponsibleLookup) -> list[Proc]:
    """The candidates whose responsible process is owner_pid. A failed lookup propagates."""
    return [p for p in candidates if responsible(p.pid) == owner_pid]


def _rss_mb(procs: list[Proc]) -> float:
    return round(sum(p.rss_kb for p in procs) / 1024, 1)


def _short_command(command: str) -> str:
    """Basenames of the first tokens: 'python3 stems_local_worker.py --scope'."""
    return " ".join(Path(t).name if "/" in t else t for t in command.split()[:4])


def _account_home() -> Path:
    """The logged-in account's home from the user database: what a shell falls back to."""
    if os.name == "nt":
        return Path.home()
    import pwd

    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def refuse_unisolated_launch(
    shell: Shell,
    home: Path,
    env: dict[str, str],
    account_home: Path,
) -> Path:
    """Refuse unless the data dir this launch would use is inside the run home and is not the real one.

    Every path is resolved when this is called, so a symlink is followed as
    it is on disk at that moment. Before the run home exists there is
    nothing to follow, which is why the caller runs this twice: before the
    run home is created, and again immediately before the launch. A sibling
    that only shares the run home's name as a prefix is outside. The real
    data dir is resolved too, so a real dir that is itself a symlink to
    another library is refused by where it points.
    """
    resolved, run_home = shell.launch_data_dir(env, account_home).resolve(), home.resolve()
    real = shell.data_dir(account_home).resolve()
    if resolved.is_relative_to(real):
        raise Refused(f"app data dir {resolved} is at or inside the real app data dir {real}: "
                      "this launch would open a real library, so nothing was launched")
    if not resolved.is_relative_to(run_home):
        raise Refused(f"app data dir {resolved} is outside the run home {run_home}: "
                      "this launch would open a real library, so nothing was launched")
    return resolved


# ----- shell adapter ------------------------------------------------------------
class Shell:
    """Everything that depends on the desktop shell (Tauri or Electron).

    The checks never reach past this class into shell internals; a new shell
    implements launch and renderer_processes and every check runs unchanged.
    Both shells share the payload layout and the data dir by design (the
    Electron shell packs with the Tauri app's identifier so switching shells
    keeps the user's library), so the payload manifest, the data dir, the
    engine lock and the shutdown log are read the same way for both.
    Renderer RSS differs: WKWebView processes live in WebKit.framework,
    Electron's renderers are Chromium helpers inside the bundle.
    """

    HOME_VARIABLE: str

    def __init__(self, app: Path) -> None:
        self.app = app
        plist_path = app / "Contents" / "Info.plist"
        try:
            info = plistlib.loads(plist_path.read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError) as exc:
            raise Refused(f"{app} bundle metadata unreadable: {exc}") from exc
        if not isinstance(info, dict):
            raise Refused(f"{app} Info.plist is not a dictionary")
        identifier = info.get("CFBundleIdentifier")
        executable = info.get("CFBundleExecutable")
        if not isinstance(identifier, str) or not identifier:
            raise Refused(f"{app} Info.plist lacks CFBundleIdentifier")
        if not isinstance(executable, str) or not executable:
            raise Refused(f"{app} Info.plist lacks CFBundleExecutable")
        self.identifier = identifier
        self.executable = app / "Contents" / "MacOS" / executable

    @staticmethod
    def detect(app: Path) -> Shell:
        """app.asar marks an Electron pack; it is checked first because an
        Electron bundle carries the same payload manifest as a Tauri one."""
        resources = app / "Contents" / "Resources"
        if (resources / ELECTRON_ASAR).is_file():
            return ElectronShell(app)
        if (resources / "payload" / "manifest.json").is_file():
            return TauriShell(app)
        raise Refused(f"{app}: no known shell layout (neither Electron {ELECTRON_ASAR} "
                      "nor a Tauri payload manifest)")

    def manifest_identity(self) -> dict[str, Any]:
        """Payload identity. Invalid JSON or a missing identity refuses the run."""
        manifest = self.app / "Contents" / "Resources" / "payload" / "manifest.json"
        try:
            text = manifest.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise Refused(f"{manifest} unreadable: {exc}") from exc
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise Refused(f"{manifest} is not valid JSON: {exc}") from exc
        try:
            identity = payload["identity"]
        except (KeyError, TypeError) as exc:
            raise Refused(f"{manifest} lacks identity") from exc
        return identity

    def data_dir(self, home: Path) -> Path:
        # Tauri's app_data_dir and Electron's appData/<identifier> are both
        # $HOME/Library/Application Support/<identifier>.
        return home / "Library" / "Application Support" / self.identifier

    def launch_env(self, home: Path) -> dict[str, str]:
        """Variables the launched app itself receives through LaunchServices."""
        raise NotImplementedError

    def launch_data_dir(self, env: dict[str, str], account_home: Path) -> Path:
        """Where the app would put its data when launched with ``env``.

        An unset or empty home variable falls back to the account home.
        """
        override = env.get(self.HOME_VARIABLE)
        return self.data_dir(Path(override) if override else account_home)

    def launch_argv(self, env: dict[str, str], app_args: tuple[str, ...] = ()) -> list[str]:
        """The launcher command. Every variable in ``env`` reaches the app through LaunchServices;
        ``app_args`` reach the app's own argv (``open --args``)."""
        handed = [word for key, value in env.items() for word in ("--env", f"{key}={value}")]
        return ["/usr/bin/open", "-n", "-g", *handed, str(self.app), *(["--args", *app_args] if app_args else [])]

    def launch(self, env: dict[str, str], app_args: tuple[str, ...] = ()) -> None:
        """Launch the app with exactly ``env``: the dict the isolation check was given."""
        scrubbed = {**env, "USER": os.environ.get("USER", ""), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
        subprocess.run(self.launch_argv(env, app_args), env=scrubbed, check=True)

    def _engine_lock_field(self, home: Path, key: str) -> int | None:
        lock = self.data_dir(home) / ".engine.lock"
        try:
            return int(json.loads(lock.read_text())[key])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def engine_port(self, home: Path) -> int | None:
        return self._engine_lock_field(home, "port")

    def engine_pid(self, home: Path) -> int | None:
        return self._engine_lock_field(home, "pid")

    def quit_log_findings(self, home: Path) -> dict[str, Any]:
        # Both shells append their own '[shell shutdown]' lines to engine.log.
        log = self.data_dir(home) / "logs" / "engine.log"
        if not log.is_file():
            raise Unmeasurable(f"no engine log at {log}")
        findings = parse_shutdown_log(log.read_text(errors="replace"))
        if not findings["shutdown_lines"]:
            raise Unmeasurable("engine.log has no [shell shutdown] lines: the shell did not log its quit")
        return findings

    def renderer_processes(self, procs: list[Proc], seen_before: set[int], *, owner_pid: int,
                           responsible: ResponsibleLookup) -> list[Proc]:
        """Renderer processes that belong to the shell process owner_pid.

        Empty means this launch has no renderer the instrument can see.
        Raises Unmeasurable when ownership cannot be established.
        """
        raise NotImplementedError


class TauriShell(Shell):
    HOME_VARIABLE = "HOME"

    def launch_env(self, home: Path) -> dict[str, str]:
        # Tauri resolves app_data_dir from $HOME (measured, ADR option 3).
        return {"HOME": str(home), "AF_SERVICE_ID": ACCEPTANCE_SERVICE_ID}

    def renderer_processes(self, procs: list[Proc], seen_before: set[int], *, owner_pid: int,
                           responsible: ResponsibleLookup) -> list[Proc]:
        # WKWebView content, GPU and networking processes live in WebKit.framework
        # for every app on the Mac. Only the ones this app is responsible for are ours.
        webkit = [p for p in procs if WEBKIT_PROCESS_MARKER in p.command and p.pid not in seen_before]
        return owned_by(webkit, owner_pid, responsible)


class ElectronShell(Shell):
    """The packed Electron app (apps/desktop/electron): Chromium helpers, not WebKit.

    Electron's appData comes from NSSearchPathForDirectoriesInDomains, which
    ignores $HOME and honours CFFIXED_USER_HOME (measured on macOS 26 with
    Foundation, Tue 3 Nov 2026). Both are set: HOME for the engine and every
    child that reads it, CFFIXED_USER_HOME so the shell's own appData, and with
    it the engine --data-dir and Chromium's profile and single-instance lock,
    land in the run root. A pre-launch guard refuses before Foundation resolves
    appData; the post-launch isolation check still proves the engine's own
    reported data_dir before anything is written.
    """

    HOME_VARIABLE = "CFFIXED_USER_HOME"

    def launch_env(self, home: Path) -> dict[str, str]:
        return {"HOME": str(home), "CFFIXED_USER_HOME": str(home), "AF_SERVICE_ID": ACCEPTANCE_SERVICE_ID}

    def renderer_processes(self, procs: list[Proc], seen_before: set[int], *, owner_pid: int,  # noqa: ARG002
                           responsible: ResponsibleLookup) -> list[Proc]:  # noqa: ARG002
        # Chromium helpers run from inside the bundle, so the path already names the app.
        root = str(self.app) + "/"
        found: list[Proc] = []
        for proc in procs:
            if proc.pid in seen_before or not proc.command.startswith(root):
                continue
            if "--type=renderer" in proc.command or "Helper (Renderer)" in proc.command:
                found.append(proc)
        return found


# ----- gatekeeper + bundle seal (alpha.3 acceptance, Sat 5 Dec 2026) ---------------
_XATTR_BIN = "/usr/bin/xattr"
_SPCTL_BIN = "/usr/sbin/spctl"
_CODESIGN_BIN = "/usr/bin/codesign"
QUARANTINE_XATTR = "com.apple.quarantine"
# qtn_flags bit set once a person pressed Open on the first-launch prompt.
QTN_FLAG_USER_APPROVED = 0x0040
BUNDLE_CHANGES_LISTED = 20


def quarantine_needs_prompt(value: str | None) -> bool:
    """True when macOS will hold the first launch for its 'downloaded from the Internet' prompt.

    ``value`` is the bundle's com.apple.quarantine xattr (None when absent).
    The prompt appears until a person presses Open, which sets the approved flag.
    """
    if value is None:
        return False
    flags_text = value.split(";", 1)[0]
    try:
        flags = int(flags_text, 16)
    except ValueError as exc:
        raise Unmeasurable(f"quarantine flags {flags_text!r} are not hex: {value!r}") from exc
    return not flags & QTN_FLAG_USER_APPROVED


def gatekeeper_assessment_problem(returncode: int, output: str) -> str | None:
    """A first launch a person can open: spctl accepts it as a notarized Developer ID app."""
    if returncode != 0 or ": accepted" not in output:
        return f"Gatekeeper rejected the app (spctl exit {returncode}): {output.strip()[:300]}"
    if "source=Notarized Developer ID" not in output:
        return f"Gatekeeper accepts the app but not as Notarized Developer ID: {output.strip()[:300]}"
    return None


def _quarantine_value(app: Path) -> str | None:
    out = subprocess.run([_XATTR_BIN, "-p", QUARANTINE_XATTR, str(app)], capture_output=True, text=True,
                         check=False)
    if out.returncode == 0:
        return out.stdout.strip()
    if "No such xattr" in out.stderr:
        return None
    raise Unmeasurable(f"xattr -p {QUARANTINE_XATTR} failed ({out.returncode}): {out.stderr.strip()[:200]}")


def check_gatekeeper_first_launch(app: Path) -> Check:
    """Judge the first-launch prompt instead of hanging on it (alpha.3 runs 1 to 3).

    A quarantined app that nobody approved waits at exec for the person to
    press Open; on a headless run nobody can, so the boot wait expired and,
    once that prompt was pending, every later launch of the bundle waited
    behind it. Here Gatekeeper's own assessment is the verdict a person would
    get (the prompt only appears for an app spctl accepts), and the
    quarantine flag is then cleared, as dragging the app to Applications in
    Finder and pressing Open leaves it: not translocated and not prompting.
    """
    check = Check("gatekeeper")
    try:
        value = _quarantine_value(app)
        prompts = quarantine_needs_prompt(value)
    except Unmeasurable as exc:
        return check.set(UNKNOWN, str(exc))
    check.numbers["quarantine"] = value
    if not prompts:
        return check.set(PASS, "no first-launch prompt: the app is not quarantined or was already approved")
    out = subprocess.run([_SPCTL_BIN, "-a", "-vv", "-t", "exec", str(app)], capture_output=True, text=True,
                         check=False)
    text = out.stdout + out.stderr
    check.numbers["spctl"] = text.strip()
    problem = gatekeeper_assessment_problem(out.returncode, text)
    if problem:
        return check.set(FAIL, f"a person could not open this download: {problem}")
    cleared = subprocess.run([_XATTR_BIN, "-dr", QUARANTINE_XATTR, str(app)], capture_output=True, text=True,
                             check=False)
    if cleared.returncode != 0:
        return check.set(UNKNOWN, f"could not clear the quarantine flag: {cleared.stderr.strip()[:200]}")
    check.evidence.append(f"cleared {QUARANTINE_XATTR} ({value}) after Gatekeeper accepted the app")
    return check.set(PASS, "first launch shows macOS's 'downloaded from the Internet' prompt; Gatekeeper "
                           "accepts the app as Notarized Developer ID, so Open starts it (flag cleared for "
                           "this headless run)")


def bundle_file_list(app: Path) -> dict[str, tuple[str, int, int]]:
    """Every path under the bundle: kind, size and mtime_ns, keyed by path relative to the .app."""
    listed: dict[str, tuple[str, int, int]] = {}
    for root, dirs, files in os.walk(app):
        for name in [*dirs, *files]:
            path = Path(root) / name
            stat = path.lstat()
            kind = "link" if path.is_symlink() else "dir" if name in dirs else "file"
            size = 0 if kind == "dir" else stat.st_size
            mtime = 0 if kind == "dir" else stat.st_mtime_ns
            listed[str(path.relative_to(app))] = (kind, size, mtime)
    return listed


def bundle_change_problem(before: dict[str, tuple[str, int, int]], after: dict[str, tuple[str, int, int]],
                          *, seal_before: bool, seal_after: bool) -> str | None:
    """Nothing may be added, removed or changed under the .app at run time, and the seal must hold."""
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(p for p in set(before) & set(after) if before[p] != after[p])
    problems: list[str] = []
    for label, paths in (("added", added), ("removed", removed), ("changed", changed)):
        if paths:
            problems.append(f"{len(paths)} {label}: {paths[:BUNDLE_CHANGES_LISTED]}")
    if seal_before and not seal_after:
        problems.append("codesign --verify --deep --strict passed before the run and fails after it: "
                        "the signature is broken")
    return "the app wrote into its own bundle: " + "; ".join(problems) if problems else None


def bundle_seal_ok(app: Path) -> tuple[bool, str]:
    out = subprocess.run([_CODESIGN_BIN, "--verify", "--deep", "--strict", str(app)], capture_output=True,
                         text=True, check=False)
    return out.returncode == 0, (out.stdout + out.stderr).strip()[:300]


def _bundle_step(run: Run, label: str) -> dict[str, Any]:
    """Compare the bundle with its pre-launch list and seal; one step of bundle_unchanged."""
    assert run.bundle_before is not None
    seal, seal_text = bundle_seal_ok(run.shell.app)
    after = bundle_file_list(run.shell.app)
    problem = bundle_change_problem(run.bundle_before, after, seal_before=run.bundle_seal_before, seal_after=seal)
    if problem is None and not seal:
        problem = f"the bundle is unchanged but its signature does not verify: {seal_text}"
    return {"step": label, "paths": len(after), "seal": seal, "codesign": seal_text,
            "problem": problem}


def _app_survivors(run: Run) -> list[Proc]:
    procs = _ps()
    markers = (str(run.shell.app) + "/Contents/", str(run.home))
    marked = [p for p in procs if any(m in p.command for m in markers)]
    seen = {p.pid for p in marked}
    return marked + [p for p in _owned_renderers_alive(run, procs) if p.pid not in seen]


def _quit_and_wait(run: Run) -> str | None:
    """Quit the running app as a person's Cmd+Q confirm does; None once nothing of it is left."""
    assert run.engine is not None
    code, body, _ = run.engine.call("POST", "/api/v1/lifecycle/quit", {"force": True}, timeout=30)
    if code != 200:
        return f"lifecycle quit -> {code}: {str(body)[:200]}"
    if _poll(lambda: not _app_survivors(run), QUIT_TOTAL_MAX_S * 4, 0.5) is None:
        return f"{len(_app_survivors(run))} app processes still running after quit"
    return None


def _relaunch(run: Run, app_args: tuple[str, ...] = ()) -> str | None:
    """Launch the app again over the lock file the last quit left, as a person reopening it does."""
    old_pid = run.shell.engine_pid(run.home)
    run.relaunch_lock_present.append((run.shell.data_dir(run.home) / ".engine.lock").is_file())
    return _boot(run, stale_engine_pid=old_pid, app_args=app_args)


def _jobs_after_relaunch(run: Run, step: dict[str, Any]) -> str | None:
    """A stems job and an analysis job on the relaunched app; None when both reached an end.

    The negative carrier's bytes were restored after the first launch judged
    them truncated, so it has neither stems nor analysis yet: both jobs do real
    work in fresh worker processes, which is what can write into the bundle.
    """
    engine = run.engine
    assert engine is not None
    track_id = run.ids_by_title.get(run.fixture.negative_title) or next(iter(run.ids_by_title.values()), None)
    if not track_id:
        return "no track id to run jobs on"
    step["job_track"] = track_id
    code, body = _enqueue(engine, "stems", track_id)
    step["stems_enqueue"] = {"status": code, "body": str(body)[:200]}
    engine.call("POST", "/api/v1/analysis-queue/run", timeout=30)
    bump, _body, _ = engine.call("POST", f"/api/v1/ahead-analysis/bump/{track_id}", timeout=15)
    step["analysis_bump"] = bump

    def stems_state() -> str | None:
        _c, listed, _h = engine.call("GET", "/api/v1/library-jobs?lane=stems&include=settled", timeout=15)
        items = listed.get("items", []) if isinstance(listed, dict) else []
        states = [i.get("state") for i in items if isinstance(i, dict) and i.get("stable_id") == track_id]
        return states[-1] if states else None

    deadline = time.monotonic() + max(run.stems_timeout_s, ANALYSIS_HARD_DEADLINE_S)
    stems, analysed = None, False
    while time.monotonic() < deadline:
        stems = stems_state()
        analysed = _has_analysis_result(_observe_track(engine, track_id))
        if stems in RELAUNCH_STEMS_TERMINAL and analysed:
            break
        time.sleep(5)
    step["stems_state"], step["analysed"] = stems, analysed
    if stems not in RELAUNCH_STEMS_WORKED or not analysed:
        return f"jobs after relaunch did no work or did not finish: stems state {stems!r}, analysis result {analysed}"
    return None


# A stems item in one of these states ran a worker; the others end without one.
RELAUNCH_STEMS_WORKED = ("done", "failed")
RELAUNCH_STEMS_TERMINAL = (*RELAUNCH_STEMS_WORKED, "skipped", "refused", "cancelled")


def check_bundle_unchanged(run: Run) -> Check:
    """The bundle stays byte-identical over what a person does: launch, quit, relaunch, quit, jobs, quit.

    Step 1 is the first launch (import, analysis, stems, playback) after its
    quit. Then the app is relaunched over the lock file the quit left (the
    engine-lock probe path, #17253) and quit; then relaunched once more to run
    a stems job and an analysis job, and quit. The file list and
    codesign --verify --deep --strict are compared after every step.
    """
    check = Check("bundle_unchanged")
    if run.bundle_before is None:
        return check.set(UNKNOWN, "no bundle file list was taken before launch")
    steps = [_bundle_step(run, "first launch, quit")]
    check.numbers["steps"] = steps
    unmeasured: list[str] = []
    for label, with_jobs in (("relaunch, quit", False), ("relaunch, stems + analysis jobs, quit", True)):
        boot_error = _relaunch(run)
        if boot_error:
            unmeasured.append(f"{label}: relaunch did not boot: {boot_error}")
            break
        running = _bundle_step(run, label.replace(", quit", "") + " (running)")
        steps.append(running)
        if with_jobs:
            job_problem = _jobs_after_relaunch(run, running)
            if job_problem:
                unmeasured.append(f"{label}: {job_problem}")
            steps.append(_bundle_step(run, label.replace(", quit", "") + " (jobs ended)"))
        quit_problem = _quit_and_wait(run)
        if quit_problem:
            unmeasured.append(f"{label}: {quit_problem}")
            break
        steps.append(_bundle_step(run, label))
    check.numbers["lock_present_before_relaunch"] = run.relaunch_lock_present
    last = steps[-1]
    check.numbers.update({"paths": last["paths"], "seal_before": run.bundle_seal_before,
                          "seal_after": last["seal"], "codesign_after": last["codesign"]})
    problems = [f"after {s['step']}: {s['problem']}" for s in steps if s["problem"]]
    if problems:
        check.defects += problems
        return check.set(FAIL, "; ".join(problems))
    if unmeasured:
        return check.set(UNKNOWN, f"bundle unchanged over {len(steps)} steps, but " + "; ".join(unmeasured))
    return check.set(PASS, f"{last['paths']} bundle paths unchanged and codesign --verify --deep --strict passes "
                           f"after each of {len(steps)} steps (launch, relaunch twice, stems and analysis jobs)")


# ----- restore after a normal quit (RESCUE-17257) -------------------------------------
RESTORE_PLAY_S = 6.0
RESTORE_MENU_WATCH_S = 8.0
RESTORE_PAUSED_WATCH_S = 3.0
RESTORE_POSITION_TOLERANCE_MS = 15_000


def deck_ids_loaded(mirror: dict[str, Any]) -> list[str]:
    return [d for d, deck in sorted((mirror.get("decks") or {}).items())
            if isinstance(deck, dict) and deck.get("stable_id")]


def deck_ids_playing(mirror: dict[str, Any]) -> list[str]:
    return [d for d, deck in sorted((mirror.get("decks") or {}).items())
            if isinstance(deck, dict) and (deck.get("playing") or deck.get("audible"))]


def start_menu_problems(samples: list[dict[str, Any]], meter_rms_max: float | None) -> list[str]:
    """What is wrong with the relaunch start menu: anything loaded, playing or heard behind it."""
    problems: list[str] = []
    if not samples:
        return ["no ui-mirror publish while the start menu was up"]
    loaded = sorted({d for m in samples for d in deck_ids_loaded(m)})
    playing = sorted({d for m in samples for d in deck_ids_playing(m)})
    if not all(((m.get("start_menu") or {}).get("shown") is True) for m in samples):
        problems.append("the start menu was not showing for the whole watch")
    if loaded:
        problems.append(f"deck(s) {','.join(loaded)} loaded behind the start menu")
    if playing:
        problems.append(f"deck(s) {','.join(playing)} playing behind the start menu")
    if meter_rms_max is not None and meter_rms_max >= RMS_AUDIBLE_MIN:
        problems.append(f"the output meter read a fresh rms {meter_rms_max:.4f} behind the start menu")
    return problems


def restored_deck_problem(deck: dict[str, Any], track_id: str, positions: list[float],
                          quit_position_ms: float | None) -> str | None:
    """Deck 1 after choosing Gig: the same track, near where it was, and paused."""
    if deck.get("stable_id") != track_id:
        return f"deck 1 holds {deck.get('stable_id')!r}, not the track playing at quit ({track_id})"
    if deck.get("playing") or deck.get("audible"):
        return "deck 1 came back PLAYING after a normal quit"
    if len(positions) >= 2 and positions[-1] - positions[0] > 200:
        return f"deck 1 playhead moved {positions[-1] - positions[0]:.0f} ms while it read paused"
    if quit_position_ms is not None and positions:
        off = abs(positions[-1] - quit_position_ms)
        if off > RESTORE_POSITION_TOLERANCE_MS:
            return (f"deck 1 came back at {positions[-1]:.0f} ms, {off:.0f} ms from where it was at quit "
                    f"({quit_position_ms:.0f} ms)")
    return None


def _wait_page(engine: Engine) -> dict[str, Any] | None:
    def page_ready() -> dict[str, Any] | None:
        mirror = _mirror(engine)
        lease = engine.call("GET", "/api/v1/state/ui-mirror/lease", timeout=10)[1]
        return mirror if mirror and isinstance(lease, dict) and lease.get("held") else None
    return _poll(page_ready, PAGE_TIMEOUT_S)


def _choose_gig(engine: Engine) -> str | None:
    shown = _poll(lambda: (m := _mirror(engine)) and (m.get("start_menu") or {}).get("shown") is True, PAGE_TIMEOUT_S, 0.5)
    if not shown:
        return f"the start menu never showed within {PAGE_TIMEOUT_S}s"
    code, body = _command(engine, {"type": "start_menu_choose", "mode": "performance"})
    if code != 200:
        return f"start_menu_choose performance -> {code}: {str(body)[:200]}"
    return None


AX_SCRIPT = Path(__file__).resolve().parent / "acceptance_ax.js"
AX_TIMEOUT_S = 120
START_MENU_CARD_NAMES = ["Practice", "Gig", "Library", "Player"]
GIG_DECK_CONTROL_NAMES = ["play deck 1", "VOCAL stem mute deck 1"]
# SEPARATE shows only while the deck's track has no stems; the fixture deck track has them by the
# time restore_after_quit runs (stems_lyrics made them), so it is asked for only when it can show.
SEPARATE_NAME = "SEPARATE deck 1"


def gig_deck_control_names(deck: dict[str, Any]) -> list[str]:
    """The deck controls restore_after_quit reads by name: SEPARATE only on a track with no stems."""
    stems = deck.get("stems") if isinstance(deck.get("stems"), dict) else {}
    return [*GIG_DECK_CONTROL_NAMES, *([SEPARATE_NAME] if stems.get("status") == "unavailable" else [])]


def _ax(pid: int, mode: str, arg: str) -> dict[str, Any]:
    """One acceptance_ax.js call against the app's main process; raises Unmeasurable when it cannot run."""
    try:
        out = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(AX_SCRIPT), str(pid), mode, arg],
                             capture_output=True, text=True, timeout=AX_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unmeasurable(f"accessibility probe did not run: {exc}") from exc
    if out.returncode != 0:
        raise Unmeasurable(f"accessibility probe exited {out.returncode}: {out.stderr.strip()[:300]}")
    try:
        body = json.loads(out.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise Unmeasurable(f"accessibility probe printed no JSON: {out.stdout[:200]!r}") from exc
    return body if isinstance(body, dict) else {}


AX_UNTRUSTED = ("this harness's process has no macOS Accessibility permission (AXIsProcessTrusted is false), so no "
                "control can be read or pressed by name; grant it to the app that runs the harness (for ssh, the "
                "sshd-keygen-wrapper entry) in System Settings > Privacy & Security > Accessibility")


def ax_named_controls_verdict(probes: list[dict[str, Any]], presses: list[dict[str, Any]]) -> tuple[str, str]:
    """The ax_named_controls verdict from the find probes and the presses (each with ``took_effect``).

    Untrusted is UNKNOWN with the reason, never a silent fall back to the agent command path.
    """
    if not probes:
        return UNKNOWN, "no accessibility probe ran"
    if any(p.get("trusted") is not True for p in [*probes, *presses]):
        return UNKNOWN, AX_UNTRUSTED
    missing = [name for p in probes for name in p.get("missing", [])]
    if missing:
        return FAIL, f"controls not readable by accessible name: {', '.join(missing)}"
    for press in presses:
        if not press.get("pressed"):
            return FAIL, f"{press.get('name')!r} could not be pressed by accessible name: {press}"
        if press.get("took_effect") is not True:
            return FAIL, f"{press.get('name')!r} took AXPress ({press.get('pressed')}) but nothing happened"
    found = sum(len(p.get("found", {})) for p in probes)
    return PASS, (f"{found} controls read by accessible name (start menu cards, play, stem chip"
                  f"{', SEPARATE' if any(SEPARATE_NAME in p.get('found', {}) for p in probes) else ''}) and "
                  f"{', '.join(repr(p.get('name')) for p in presses)} pressed by name, each with its effect")


# Chromium builds a partial tree for a client that only reads, and acts on no AXPress in it (the
# alpha.3 fourth build: AXPress answered 0, nothing moved); AXManualAccessibility, Electron's way
# to ask for the full tree, answers kAXErrorFailure on Electron 44. VoiceOver turns the full tree
# on by itself; this launch asks for it the documented Chromium way.
AX_LAUNCH_ARGS = ("--force-renderer-accessibility",)


def _press_with_effect(run: Run, engine: Engine, name: str, effect: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    assert run.shell_pid is not None
    press = _ax(run.shell_pid, "press", name)
    press["took_effect"] = bool(press.get("pressed")) and bool(
        _poll(lambda: (m := _mirror(engine)) is not None and effect(m), 15, 0.5))
    return press


def check_ax_named_controls(run: Run) -> Check:
    """Read the start menu cards and Gig deck controls by accessible name and press them, through the
    macOS accessibility API directly, on a launch with Chromium's full accessibility tree.

    Runs after restore_after_quit, which leaves the app quit with deck 1 restored and paused.
    """
    check = Check("ax_named_controls")
    if _app_survivors(run):
        return check.set(UNKNOWN, "the app is still running from the previous check; cannot relaunch clean")
    track_id = run.ids_by_title.get(run.fixture.deck_title)
    boot_error = _relaunch(run, AX_LAUNCH_ARGS)
    if boot_error:
        return check.set(UNKNOWN, f"relaunch did not boot: {boot_error}")
    engine = run.engine
    assert engine is not None
    probes: list[dict[str, Any]] = []
    presses: list[dict[str, Any]] = []
    try:
        if _wait_page(engine) is None:
            return check.set(UNKNOWN, f"performance page never published a mirror lease within {PAGE_TIMEOUT_S}s")
        if not _poll(lambda: (m := _mirror(engine)) and (m.get("start_menu") or {}).get("shown") is True, PAGE_TIMEOUT_S, 0.5):
            return check.set(UNKNOWN, f"the start menu never showed within {PAGE_TIMEOUT_S}s")
        assert run.shell_pid is not None
        probes.append(_ax(run.shell_pid, "find", json.dumps(START_MENU_CARD_NAMES)))
        check.numbers["start_menu"] = probes[-1]
        if probes[-1].get("trusted") is not True:
            return check.set(UNKNOWN, AX_UNTRUSTED)
        presses.append(_press_with_effect(run, engine, "Gig", lambda m: (m.get("start_menu") or {}).get("shown") is False))
        if presses[-1]["took_effect"] and _poll(lambda: (m := _mirror(engine)) and _deck(m).get("stable_id") == track_id, LOAD_TIMEOUT_S, 0.5):
            mirror = _mirror(engine) or {}
            wanted = gig_deck_control_names(_deck(mirror))
            probes.append(_ax(run.shell_pid, "find", json.dumps(wanted)))
            check.numbers["gig_deck"] = {"wanted": wanted, **probes[-1]}
            presses.append(_press_with_effect(run, engine, "play deck 1", lambda m: bool(_deck(m).get("playing"))))
            presses.append(_press_with_effect(run, engine, "play deck 1", lambda m: not _deck(m).get("playing")))
        check.numbers["presses"] = presses
    except Unmeasurable as exc:
        return check.set(UNKNOWN, f"accessibility probe could not run: {exc}")
    finally:
        if (quit_problem := _quit_and_wait(run)):
            check.numbers["final_quit"] = quit_problem
    verdict, summary = ax_named_controls_verdict(probes, presses)
    if verdict == FAIL:
        check.defects.append(summary)
    return check.set(verdict, summary)


def check_restore_after_quit(run: Run) -> Check:
    """RESCUE-17257: play a deck, quit normally, relaunch; silent with no deck at the start menu,
    then choosing Gig brings the deck back loaded and paused.

    Runs after bundle_unchanged, which leaves the app quit. The first launch chooses Gig from the
    start menu (the agent's start_menu_choose, the same path as a card), loads and plays deck 1 so
    the rescue ring and the saved session both hold it playing, and quits as a confirmed Cmd+Q does.
    """
    check = Check("restore_after_quit")
    if _app_survivors(run):
        return check.set(UNKNOWN, "the app is still running from the previous check; cannot relaunch clean")
    track_id = run.ids_by_title.get(run.fixture.deck_title)
    if not track_id:
        return check.set(UNKNOWN, f"fixture deck track {run.fixture.deck_title!r} not in library")
    boot_error = _relaunch(run)
    if boot_error:
        return check.set(UNKNOWN, f"first launch did not boot: {boot_error}")
    engine = run.engine
    assert engine is not None
    if _wait_page(engine) is None:
        return check.set(UNKNOWN, f"performance page never published a mirror lease within {PAGE_TIMEOUT_S}s")
    problem = _choose_gig(engine)
    if problem:
        return check.set(UNKNOWN, f"first launch: {problem}")
    code, body = _command(engine, {"type": "load", "deck": 1, "stable_id": track_id})
    if code != 200:
        return check.set(UNKNOWN, f"first launch: load -> {code}: {str(body)[:200]}")
    if not _poll(lambda: (m := _mirror(engine)) and _deck(m).get("stable_id") == track_id, LOAD_TIMEOUT_S, 0.25):
        return check.set(UNKNOWN, f"first launch: deck 1 never loaded {track_id}")
    code, body = _command(engine, {"type": "play", "deck": 1, "playing": True})
    if code != 200:
        return check.set(UNKNOWN, f"first launch: play -> {code}: {str(body)[:200]}")
    time.sleep(RESTORE_PLAY_S)
    before_quit = _mirror(engine) or {}
    quit_position = _position_ms(before_quit)
    check.numbers.update({"playing_at_quit": bool(_deck(before_quit).get("playing")),
                          "position_at_quit_ms": quit_position})
    if not _deck(before_quit).get("playing"):
        return check.set(UNKNOWN, "deck 1 was not playing at quit, so the quit proves nothing")
    problem = _quit_and_wait(run)
    if problem:
        return check.set(UNKNOWN, f"normal quit: {problem}")

    boot_error = _relaunch(run)
    if boot_error:
        return check.set(UNKNOWN, f"relaunch did not boot: {boot_error}")
    engine = run.engine
    assert engine is not None
    if _wait_page(engine) is None:
        return check.set(UNKNOWN, f"relaunch: performance page never published a mirror lease within {PAGE_TIMEOUT_S}s")
    if not _poll(lambda: (m := _mirror(engine)) and (m.get("start_menu") or {}).get("shown") is True, PAGE_TIMEOUT_S, 0.5):
        return check.set(UNKNOWN, f"relaunch: the start menu never showed within {PAGE_TIMEOUT_S}s")
    samples: list[dict[str, Any]] = []
    levels: list[float] = []
    deadline = time.monotonic() + RESTORE_MENU_WATCH_S
    while time.monotonic() < deadline:
        mirror = _mirror(engine)
        if mirror:
            samples.append(mirror)
            meter = _meter(mirror)
            if meter and meter.get("fresh") is True and isinstance(meter.get("rms"), (int, float)):
                levels.append(float(meter["rms"]))
        time.sleep(0.5)
    meter_max = fresh_meter_rms(levels)
    try:
        check.numbers["memory_at_relaunch_start_menu"] = _memory_sample(run)
    except Unmeasurable as exc:
        check.numbers["memory_at_relaunch_start_menu"] = {"error": str(exc)}
    check.numbers.update({"start_menu_samples": len(samples), "start_menu_meter_rms_max": meter_max,
                          "start_menu_meter_fresh_samples": len(levels),
                          "mode_chosen_at_menu": [((m.get("launch") or {}).get("mode_chosen")) for m in samples[:1]]})
    menu_problems = start_menu_problems(samples, meter_max)
    problem = _choose_gig(engine)
    if problem:
        menu_problems.append(f"relaunch: {problem}")
        check.defects += menu_problems
        return check.set(FAIL if len(menu_problems) > 1 else UNKNOWN, "; ".join(menu_problems))
    restored = _poll(lambda: (m := _mirror(engine)) and _deck(m).get("stable_id") == track_id and m, LOAD_TIMEOUT_S, 0.25)
    if not restored:
        menu_problems.append(f"choosing Gig did not bring deck 1 back with {track_id} within {LOAD_TIMEOUT_S}s")
    else:
        positions: list[float] = []
        last: dict[str, Any] = restored
        watch_end = time.monotonic() + RESTORE_PAUSED_WATCH_S
        while time.monotonic() < watch_end:
            last = _mirror(engine) or last
            if (pos := _position_ms(last)) is not None:
                positions.append(pos)
            if _deck(last).get("playing") or _deck(last).get("audible"):
                break
            time.sleep(0.25)
        check.numbers.update({"restored_position_ms": positions[-1] if positions else None,
                              "restored_playing": bool(_deck(last).get("playing"))})
        if (deck_problem := restored_deck_problem(_deck(last), track_id, positions, quit_position)):
            menu_problems.append(deck_problem)

    quit_problem = _quit_and_wait(run)
    if quit_problem:
        check.numbers["final_quit"] = quit_problem
    if menu_problems:
        check.defects += menu_problems
        return check.set(FAIL, "; ".join(menu_problems))
    return check.set(PASS, f"deck 1 playing at a normal quit; relaunch start menu silent with no deck loaded over "
                           f"{RESTORE_MENU_WATCH_S:.0f}s; Gig brought it back paused at "
                           f"{check.numbers.get('restored_position_ms')} ms (quit at {quit_position} ms)")


# ----- machine load (analysis budget, alpha.3) ---------------------------------------
_SYSCTL_BIN = "/usr/sbin/sysctl"
_MEMORY_PRESSURE_BIN = "/usr/bin/memory_pressure"
# A machine this busy explains an analysis budget miss; one this idle does not.
LOAD_PER_CORE_SLOW = 1.0
SWAP_USED_SLOW = 0.75
MEMORY_FREE_SLOW_PERCENT = 15
_SWAP_RE = re.compile(r"total = ([\d.]+)M\s+used = ([\d.]+)M")
_MEMORY_FREE_RE = re.compile(r"System-wide memory free percentage: (\d+)%")


def parse_swap_used_fraction(text: str) -> float:
    match = _SWAP_RE.search(text)
    if not match:
        raise Unmeasurable(f"vm.swapusage unreadable: {text.strip()[:120]}")
    total, used = float(match.group(1)), float(match.group(2))
    return 0.0 if total <= 0 else used / total


def parse_memory_free_percent(text: str) -> int:
    match = _MEMORY_FREE_RE.search(text)
    if not match:
        raise Unmeasurable(f"memory_pressure unreadable: {text.strip()[-120:]}")
    return int(match.group(1))


def machine_load_sample() -> dict[str, Any]:
    """One reading of how busy this Mac is: load per core, swap used, free memory."""
    load1 = os.getloadavg()[0]
    cores = os.cpu_count() or 1
    swap = subprocess.run([_SYSCTL_BIN, "-n", "vm.swapusage"], capture_output=True, text=True, check=False)
    pressure = subprocess.run([_MEMORY_PRESSURE_BIN], capture_output=True, text=True, check=False)
    return {"at": _now(), "load1": round(load1, 2), "cores": cores, "load_per_core": round(load1 / cores, 2),
            "swap_used_fraction": round(parse_swap_used_fraction(swap.stdout), 3),
            "memory_free_percent": parse_memory_free_percent(pressure.stdout)}


def machine_load_reasons(samples: list[dict[str, Any]]) -> list[str]:
    """Why the machine counts as loaded during the window, worst reading per measure."""
    if not samples:
        return []
    reasons: list[str] = []
    load = max(s["load_per_core"] for s in samples)
    swap = max(s["swap_used_fraction"] for s in samples)
    free = min(s["memory_free_percent"] for s in samples)
    if load > LOAD_PER_CORE_SLOW:
        reasons.append(f"load {load:.2f} per core")
    if swap > SWAP_USED_SLOW:
        reasons.append(f"swap {swap:.0%} used")
    if free < MEMORY_FREE_SLOW_PERCENT:
        reasons.append(f"memory {free}% free")
    return reasons


def analysis_speed_verdict(elapsed: float, settled: bool, budget: float, load_reasons: list[str], *,
                           measured: bool) -> tuple[str, str]:
    """The budget, judged apart from correctness: a starved machine is SLOW_MACHINE, not a failure."""
    state = "settled" if settled else "still unsettled"
    if settled and elapsed <= budget:
        return PASS, f"analysis settled in {elapsed:.0f}s (budget {budget:.0f}s)"
    if not measured:
        return UNKNOWN, f"analysis {state} at {elapsed:.0f}s (budget {budget:.0f}s) and machine load unmeasured"
    if load_reasons:
        return SLOW_MACHINE, (f"slow machine: analysis {state} at {elapsed:.0f}s vs {budget:.0f}s budget "
                              f"under load ({', '.join(load_reasons)})")
    return FAIL, f"analysis {state} at {elapsed:.0f}s vs {budget:.0f}s budget on an unloaded machine"


ANALYSIS_LANES = ("bpm", "key", "loudness", "beatgrid", "waveform")


def _lane_wrote(observed: dict[str, Any], lane: str) -> bool:
    """A record of any outcome (ok, declined, failed) counts; 'missing' or absent does not."""
    def recorded(status: Any) -> bool:
        return isinstance(status, str) and bool(status) and status != "missing"
    if lane == "bpm":
        return observed.get("bpm") is not None or recorded(observed.get("bpm_status"))
    if lane == "key":
        return observed.get("key") is not None or recorded(observed.get("key_status"))
    if lane == "loudness":
        return recorded(observed.get("loudness_status"))
    if lane == "beatgrid":
        return bool(observed.get("beats")) or recorded(observed.get("beatgrid_status"))
    if lane == "waveform":
        return bool(observed.get("preview_points")) or bool(observed.get("local_bytes"))
    raise ValueError(f"unknown analysis lane {lane!r}")


def lanes_without_any_record(observations: dict[str, dict[str, Any]]) -> list[str]:
    """Lanes that wrote nothing for ANY observed track: dead, not slow."""
    return [lane for lane in ANALYSIS_LANES
            if not any(_lane_wrote(observed, lane) for observed in observations.values())]


def failed_check_ids(checks: list[Check]) -> list[str]:
    return [c.id for c in checks if c.verdict not in (PASS, SLOW_MACHINE)]


def slow_check_ids(checks: list[Check]) -> list[str]:
    return [c.id for c in checks if c.verdict == SLOW_MACHINE]


# ----- run context ---------------------------------------------------------------
@dataclass
class Fixture:
    root: Path
    tracks: list[dict[str, Any]]
    expected_tracks: int
    expected_import_playlists: int
    playlist_name: str
    playlist_titles: list[str]
    deck_title: str
    stems_lyrics_title: str
    lyrics_words: list[str]
    manifest_sha256: str
    content_sha256: str
    analysis_subjects: list[dict[str, Any]]
    negative_title: str
    negative_file: Path
    negative_sha256: str
    downbeat_tolerance_s: float

    def duration_s(self, title: str) -> float:
        return next(t["duration_ms"] for t in self.tracks if t["title"] == title) / 1000

    def record(self) -> FixtureRecord:
        return FixtureRecord(FIXTURE_SCHEMA, self.manifest_sha256, self.content_sha256)

    def subject(self, title: str) -> dict[str, Any] | None:
        return next((s for s in self.analysis_subjects if s["title"] == title), None)

    @staticmethod
    def load(root: Path) -> Fixture:
        manifest = root / "fixture.json"
        try:
            raw = manifest.read_bytes()
        except OSError as exc:
            raise Refused(f"fixture {manifest} unreadable: {exc}", FixtureRecord()) from exc
        manifest_sha256 = hashlib.sha256(raw).hexdigest()
        unverified = FixtureRecord(None, manifest_sha256, None)
        try:
            text = raw.decode()
        except UnicodeDecodeError as exc:
            raise Refused(f"fixture {manifest} unreadable: {exc}", unverified) from exc
        try:
            spec = json.loads(text)
        except json.JSONDecodeError as exc:
            raise Refused(f"fixture {manifest} is not valid JSON: {exc}", unverified) from exc
        if not isinstance(spec, dict):
            raise Refused(f"fixture {manifest} must be a JSON object, got {type(spec).__name__}", unverified)
        if spec.get("schema") != FIXTURE_SCHEMA:
            raise Refused(f"fixture schema {spec.get('schema')!r} is not {FIXTURE_SCHEMA!r}: this harness does not understand it",
                          unverified)
        try:
            tracks = spec["tracks"]
            content = hashlib.sha256()
            for track in tracks:
                path = root / track["file"]
                try:
                    data = path.read_bytes()
                except OSError as exc:
                    raise Refused(f"fixture {path} unreadable: {exc}", unverified) from exc
                digest = hashlib.sha256(data).hexdigest()
                if digest != track["sha256"]:
                    raise Refused(f"fixture {track['file']} sha256 {digest[:12]} != recorded {track['sha256'][:12]}: "
                                  "regenerate with make_fixture.sh and record the new digests", unverified)
                content.update(data)
            analysis = spec["analysis"]
            negative = analysis["negative"]
            neg_path = root / negative["file"]
            try:
                neg_data = neg_path.read_bytes()
            except OSError as exc:
                raise Refused(f"fixture {neg_path} unreadable: {exc}", unverified) from exc
            neg_digest = hashlib.sha256(neg_data).hexdigest()
            if neg_digest != negative["sha256"]:
                raise Refused(f"fixture {negative['file']} sha256 {neg_digest[:12]} != recorded "
                              f"{negative['sha256'][:12]}: regenerate with make_fixture.sh", unverified)
            # The negative control is part of the content the run consumes, so the
            # recorded content identity covers it too, after the library tracks.
            content.update(neg_data)
            titles = {t["title"] for t in tracks}
            subjects = analysis["subjects"]
            _fixture_subjects(subjects, unverified)
            tolerance_s = _fixture_numbers(analysis, subjects, unverified)
            missing_subjects = [s["title"] for s in subjects if s["title"] not in titles]
            if missing_subjects or negative["title"] not in titles:
                raise Refused(f"fixture analysis titles are not tracks: {missing_subjects} "
                              f"negative={negative['title']!r}", unverified)
            return Fixture(root=root, tracks=tracks,
                           expected_tracks=spec["expected"]["tracks"],
                           expected_import_playlists=spec["expected"]["import_playlists"],
                           playlist_name=spec["playlist"]["name"],
                           playlist_titles=spec["playlist"]["titles"],
                           deck_title=spec["deck_track"], stems_lyrics_title=spec["stems_lyrics_track"],
                           lyrics_words=spec["lyrics_words"],
                           manifest_sha256=manifest_sha256,
                           content_sha256=content.hexdigest(),
                           analysis_subjects=subjects, negative_title=negative["title"],
                           negative_file=neg_path, negative_sha256=neg_digest,
                           downbeat_tolerance_s=tolerance_s)
        except KeyError as exc:
            raise Refused(f"fixture {manifest} missing field {exc}", unverified) from exc
        except (TypeError, ValueError) as exc:
            raise Refused(f"fixture {manifest} has a wrong-typed field: {exc}", unverified) from exc


def _fixture_subjects(subjects: list[dict[str, Any]], record: FixtureRecord) -> None:
    """Refuse analysis expectations that would silently drop part of the proof (OPS-60).

    An empty subject list proves nothing; a subject with only one BPM bound would check half a band;
    ``key_accept: []`` reads like an omitted key and makes no key claim. Omitting ``key_accept`` (a rhythm
    subject) or both BPM bounds (the key subject) stays valid.
    """
    if not isinstance(subjects, list) or not subjects:
        raise Refused(f"fixture field analysis.subjects must list at least one subject, got {subjects!r}", record)
    for subject in subjects:
        title = subject.get("title")
        bounds = [name for name in ("bpm_min", "bpm_max") if name in subject]
        if len(bounds) == 1:
            missing = "bpm_max" if bounds == ["bpm_min"] else "bpm_min"
            raise Refused(
                f"fixture field analysis.subjects[{title!r}] has {bounds[0]} but no {missing}: "
                "supply bpm_min and bpm_max together",
                record,
            )
        if subject.get("key_accept") == []:
            raise Refused(
                f"fixture field analysis.subjects[{title!r}].key_accept is an empty list: "
                "omit it to make no key claim",
                record,
            )


def _fixture_numbers(analysis: dict[str, Any], subjects: list[dict[str, Any]], record: FixtureRecord) -> float:
    """Validate every manifest number the analysis check reads; return the downbeat tolerance."""
    for subject in subjects:
        for name in ("bpm_min", "bpm_max", "first_downbeat_s"):
            if subject.get(name) is not None:
                _fixture_number(subject[name], f"analysis.subjects[{subject.get('title')!r}].{name}", record)
    return _fixture_number(analysis["first_downbeat_tolerance_s"], "analysis.first_downbeat_tolerance_s", record)


def _fixture_number(value: Any, name: str, record: FixtureRecord) -> float:
    """A finite, non-negative manifest number, or a structured refusal naming the field."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Refused(f"fixture field {name} must be a number, got {value!r}", record)
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise Refused(f"fixture field {name} must be a finite non-negative number, got {value!r}", record)
    return number


@dataclass
class Run:
    shell: Shell
    fixture: Fixture
    home: Path
    env: dict[str, str]
    account_home: Path
    expect_sha: str
    stems_timeout_s: float
    lyrics_timeout_s: float
    engine: Engine | None = None
    shell_pid: int | None = None
    pids_before_launch: set[int] = field(default_factory=set)
    # pid -> command of every renderer seen owned by this launch while the app was alive.
    owned_renderers: dict[int, str] = field(default_factory=dict)
    # Why ownership could not be read at a capture point, kept for cleanup.
    ownership_unmeasured: str | None = None
    ids_by_title: dict[str, str] = field(default_factory=dict)
    our_job_ids: set[str] = field(default_factory=set)
    memory_boot: dict[str, Any] = field(default_factory=dict)
    launched_at: float = 0.0
    # True when this run wrote the SQLite sentinel because state.db was absent.
    real_store_sentinel_seeded: bool = False
    quit_sigkill_control_exercised: bool = False
    # Bundle file list and codesign verdict taken before launch (bundle_unchanged).
    bundle_before: dict[str, tuple[str, int, int]] | None = None
    bundle_seal_before: bool = False
    # Whether the last quit left .engine.lock behind, at each relaunch (bundle_unchanged).
    relaunch_lock_present: list[bool] = field(default_factory=list)
    # Machine load readings taken during the analysis poll (analysis_speed).
    load_samples: list[dict[str, Any]] = field(default_factory=list)
    load_unmeasured: str | None = None
    analysis_elapsed_s: float | None = None
    analysis_settled: bool = False


# ----- helpers --------------------------------------------------------------------
def _binary_stdout(binary: str, args: list[str]) -> str:
    """Stdout of one absolute binary. A missing binary or a launch error is empty."""
    if not binary:
        return ""
    try:
        out = subprocess.run([binary, *args], capture_output=True, text=True, check=False)
    except OSError:
        return ""
    return out.stdout


def host_identity_from_outputs(scutil_out: str, hostname_out: str) -> str:
    """Lowercase host token. scutil wins when it printed one; otherwise hostname.

    Empty or ill-formed text refuses. Callers pass stdout from absolute binaries.
    """
    raw = scutil_out.strip() or hostname_out.strip()
    if _HOST_IDENTITY_RE.fullmatch(raw) is None:
        raise Refused(
            "host identity cannot be established (empty or not a hostname): "
            f"{raw!r}"
        )
    return raw.lower()


def _host_name() -> str:
    scutil_out = _binary_stdout(_SCUTIL_BIN, ["--get", "LocalHostName"])
    hostname_out = ""
    if not scutil_out.strip():
        hostname_out = _binary_stdout(_HOSTNAME_BIN, ["-s"])
    return host_identity_from_outputs(scutil_out, hostname_out)


def same_identifier_processes(procs: list[Proc], identifier: str) -> list[str]:
    """Running app executables whose bundle carries this identifier (single-instance).

    This guard keeps the acceptance launch from being handed to a person's
    running app, so it fails closed: a running app whose Info.plist cannot be
    read or parsed might be that app, and the run is refused naming it. An app
    whose Info.plist reads fine and names another identifier is not a hit.
    """
    hits = []
    for proc in procs:
        exe = proc.command.split(" --", 1)[0]
        marker = ".app/Contents/MacOS/"
        if marker not in exe:
            continue
        bundle = Path(exe.split(marker, 1)[0] + ".app")
        plist_path = bundle / "Contents" / "Info.plist"
        try:
            info = plistlib.loads(plist_path.read_bytes())
        except Exception as exc:  # unreadable, missing or unparseable: identity unknown
            raise Refused(f"cannot tell whether running app pid {proc.pid} ({bundle}) is another instance of "
                          f"{identifier}: {plist_path} is unreadable ({type(exc).__name__}: {exc}). "
                          "Quit that app or repair its bundle, then run again.") from exc
        if not isinstance(info, dict):
            raise Refused(f"cannot tell whether running app pid {proc.pid} ({bundle}) is another instance of "
                          f"{identifier}: {plist_path} is not a dictionary. "
                          "Quit that app or repair its bundle, then run again.")
        if info.get("CFBundleIdentifier") == identifier:
            hits.append(f"pid {proc.pid}: {bundle}")
    return hits


def _running_same_identifier(shell: Shell) -> list[str]:
    return same_identifier_processes(_ps(), shell.identifier)


def _store_file_record(path: Path) -> tuple[str, int] | None:
    """sha256 and size of one real-store file. None when it is absent.

    mtime and size can be restored after an in-place rewrite, so they are
    not the record. Any OSError other than a missing file is unreadable,
    not absent: a guard that treats it as missing can pass.
    """
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as handle:
            while True:
                block = handle.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
                size += len(block)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StoreUnreadable(path, exc) from exc
    return digest.hexdigest(), size


def real_store_digest(state_dir: Path) -> dict[str, str | None]:
    """SHA-256 of state.db and its WAL sidecars. A missing file is None."""
    digests: dict[str, str | None] = {}
    for name in ("state.db", "state.db-wal", "state.db-shm"):
        record = _store_file_record(state_dir / name)
        digests[name] = None if record is None else record[0]
    return digests


@dataclass(frozen=True)
class RealStoreSentinel:
    """The sentinel state.db one run wrote, its sha256, and the dirs it had to create."""

    db_path: Path
    digest: str
    created_dirs: tuple[Path, ...]


def _seed_real_store_sentinel(state_dir: Path) -> RealStoreSentinel | None:
    """Write a valid SQLite sentinel when state.db is absent. None when one already exists."""
    db_path = state_dir / "state.db"
    if db_path.exists():
        return None
    missing = [d for d in (state_dir, *state_dir.parents) if not d.exists()]
    state_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.execute(f"CREATE TABLE {REAL_STORE_SENTINEL_TABLE} (id INTEGER PRIMARY KEY)")
        conn.commit()
    record = _store_file_record(db_path)
    assert record is not None
    return RealStoreSentinel(db_path=db_path, digest=record[0], created_dirs=tuple(missing))


def _remove_real_store_sentinel(sentinel: RealStoreSentinel) -> bool:
    """Delete the sentinel and the dirs it created, unless anything has changed it since."""
    db_path = sentinel.db_path
    sidecars = [db_path.with_name(db_path.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
    try:
        record = _store_file_record(db_path)
    except StoreUnreadable:
        return False
    if record is None or record[0] != sentinel.digest or any(p.exists() for p in sidecars):
        return False
    db_path.unlink()
    for directory in sentinel.created_dirs:
        try:
            directory.rmdir()
        except OSError:
            break
    return True


WEBKIT_DATA_STORE_DOMAIN = b"opendj-webkit-data-store-v1\0"


def webkit_data_store_identifier(data_dir: Path) -> bytes:
    """16 bytes; must match apps/desktop/src-tauri/src/main.rs."""
    digest = hashlib.sha256(WEBKIT_DATA_STORE_DOMAIN)
    digest.update(os.fsencode(os.fspath(data_dir)))
    return digest.digest()[:16]


def webkit_data_store_uuid(data_dir: Path) -> str:
    """NSUUID.uuidString form (uppercase 8-4-4-4-12)."""
    return str(uuid.UUID(bytes=webkit_data_store_identifier(data_dir))).upper()


def _webkit_subdirectory_digest(store_root: Path, subdir: str) -> str | None:
    """Content hash of one WebsiteData subdirectory, or None when absent."""
    path = store_root / subdir
    if not path.exists():
        return None
    if not path.is_dir():
        raise StoreUnreadable(path, OSError(f"not a directory: {path}"))
    digest = hashlib.sha256()
    for file_path in sorted(
        (item for item in path.rglob("*") if item.is_file() and not item.is_symlink()),
        key=lambda item: item.relative_to(path).as_posix(),
    ):
        rel = file_path.relative_to(path).as_posix()
        record = _store_file_record(file_path)
        if record is None:
            continue
        digest.update(rel.encode())
        digest.update(b"\0")
        digest.update(record[0].encode())
    return digest.hexdigest()


def real_webkit_store_digest(home: Path, identifier: str, real_data_dir: Path) -> dict[str, str | None]:
    """SHA-256 digests of Default and the real data-dir UUID store under WebsiteData."""
    root = home / "Library" / "WebKit" / identifier / "WebsiteData"
    real_uuid = webkit_data_store_uuid(real_data_dir)
    return {
        "webkit.Default": _webkit_subdirectory_digest(root, "Default"),
        f"webkit.{real_uuid}": _webkit_subdirectory_digest(root, real_uuid),
    }


def _real_store_stat(shell: Shell) -> dict[str, str | None]:
    """Content digest of the real state.db, WAL sidecars, and guarded WebKit stores."""
    digests = real_store_digest(shell.data_dir(Path.home()) / "state")
    digests.update(real_webkit_store_digest(Path.home(), shell.identifier, shell.data_dir(Path.home())))
    return digests


def parse_footprint(text: str) -> dict[int, float]:
    """pid -> footprint MB from `footprint -f bytes -p ...` output.

    Each process section opens with `name [pid]: 64-bit<TAB>Footprint: N B`.
    Its body names OTHER pids ("Shared with zsh [62765]:"), so only the
    section header line is read.
    """
    found: dict[int, float] = {}
    for line in text.splitlines():
        head = re.match(r"^(?!Shared with ).*\[(\d+)\]:\s+\d+-bit\s+Footprint:\s+(\d+)\s*B\b", line)
        if head:
            found[int(head.group(1))] = round(int(head.group(2)) / 1048576, 1)
    return found


def _footprint_mb(pids: list[int]) -> dict[int, float]:
    """phys_footprint per pid (PERF-17246). A pid footprint cannot read is Unmeasurable, never 0."""
    if not os.access(_FOOTPRINT_BIN, os.X_OK):
        raise Unmeasurable(f"{_FOOTPRINT_BIN} not found: footprint unmeasurable")
    args = [_FOOTPRINT_BIN, "-f", "bytes"]
    for pid in pids:
        args += ["-p", str(pid)]
    out = subprocess.run(args, capture_output=True, text=True, timeout=60).stdout
    found = parse_footprint(out)
    missing = [pid for pid in pids if pid not in found]
    if missing:
        raise Unmeasurable(f"footprint read no phys_footprint for pid(s) {missing}")
    return found


FootprintLookup = Callable[[list[int]], "dict[int, float]"]


def memory_sample(shell: Shell, procs: list[Proc], *, shell_pid: int | None, engine_pid: int | None,
                  seen_before: set[int], responsible: ResponsibleLookup,
                  footprints: FootprintLookup | None = None) -> dict[str, Any]:
    """RSS split for one shell. Renderers come from the shell, never a WebKit path.

    Every process lands in exactly one set: the shell, the renderers, the
    engine tree (rooted at the engine pid) or the shell's other children.
    total_mb is the sum of those four, so nothing is counted twice.
    """
    if shell_pid is None:
        raise Unmeasurable("shell pid unknown")
    shell_procs = [p for p in procs if p.pid == shell_pid]
    if not shell_procs:
        raise Unmeasurable("shell process not found for RSS sample")
    renderers = shell.renderer_processes(procs, seen_before, owner_pid=shell_pid, responsible=responsible)
    if not renderers:
        raise Unmeasurable("no renderer process owned by this launch: renderer RSS unattributable")
    counted = {shell_pid} | {p.pid for p in renderers}
    main = [p for p in procs if p.pid == engine_pid and p.pid not in counted]
    if not main:
        raise Unmeasurable(f"engine process (pid {engine_pid}) not found for RSS sample")
    workers = [p for p in _descendants(main[0].pid, procs) if p.pid not in counted]
    counted |= {p.pid for p in main + workers}
    shell_other = [p for p in _descendants(shell_pid, procs) if p.pid not in counted]
    sample: dict[str, Any] = {}
    if footprints is not None:
        # The deck's memory lives in the renderer (decoded PCM, worklet copies)
        # and the engine process. Engine children are job workers (analysis,
        # stems), reported but not deck memory (PERF-17246).
        fp = footprints([p.pid for p in renderers + main + workers])
        sample = {"webview_fp_mb": round(sum(fp[p.pid] for p in renderers), 1),
                  "engine_main_fp_mb": round(sum(fp[p.pid] for p in main), 1),
                  "job_workers_fp_mb": round(sum(fp[p.pid] for p in workers), 1)}
        sample["deck_fp_mb"] = round(sample["webview_fp_mb"] + sample["engine_main_fp_mb"], 1)
    return {**sample, "shell_mb": _rss_mb(shell_procs), "engine_tree_mb": _rss_mb(main + workers),
            "engine_main_mb": _rss_mb(main), "engine_workers_mb": _rss_mb(workers),
            "engine_workers": [_short_command(p.command) for p in workers],
            "engine_tree_procs": len(main + workers),
            "webview_mb": _rss_mb(renderers), "webview_procs": len(renderers),
            "shell_other_mb": _rss_mb(shell_other), "shell_other_procs": len(shell_other),
            "total_mb": _rss_mb(shell_procs + main + workers + renderers + shell_other)}


def _memory_sample(run: Run, *, footprints: FootprintLookup | None = None) -> dict[str, Any]:
    return memory_sample(run.shell, _ps(), shell_pid=run.shell_pid, engine_pid=run.shell.engine_pid(run.home),
                         seen_before=run.pids_before_launch, responsible=_responsible_pid, footprints=footprints)


def settled_memory_sample(sample: Callable[[], dict[str, Any]], *, min_s: float = MEMORY_SETTLE_MIN_S,
                          poll_s: float = MEMORY_SETTLE_POLL_S, stable_mb: float = MEMORY_SETTLE_STABLE_MB,
                          max_s: float = MEMORY_SETTLE_MAX_S, clock: Callable[[], float] = time.monotonic,
                          sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """A footprint sample taken once deck memory stops moving (the renderer's GC has run).

    Nothing is read before min_s: an ejected track's PCM sits unchanged until
    the GC, so an early pair of polls would look settled while still holding
    it. After that, two consecutive polls of deck_fp_mb within stable_mb are
    settled. At max_s the last poll is returned with settled False, so a
    still-moving number is reported as such and never passed off as settled.
    """
    started = clock()
    sleep(min_s)
    previous = sample()
    while True:
        sleep(poll_s)
        current = sample()
        waited = round(clock() - started, 1)
        if abs(current["deck_fp_mb"] - previous["deck_fp_mb"]) < stable_mb:
            return {**current, "settled": True, "settle_s": waited}
        if waited >= max_s:
            return {**current, "settled": False, "settle_s": waited}
        previous = current


def _note_owned_renderers(run: Run) -> None:
    """Record the renderers this launch owns right now. Only meaningful while the shell is alive."""
    if run.shell_pid is None:
        raise Unmeasurable("shell pid unknown: renderer ownership cannot be established")
    owned = run.shell.renderer_processes(_ps(), run.pids_before_launch, owner_pid=run.shell_pid,
                                         responsible=_responsible_pid)
    run.owned_renderers.update({p.pid: p.command for p in owned})


def _capture_owned_renderers(run: Run) -> None:
    """Record owned renderers now, while the shell is known to be up. A failed read is kept, not raised.

    WebKit helpers are launchd children whose commands name neither the bundle
    nor the run HOME, so a shell that later crashes leaves them invisible to
    _run_processes unless they were recorded here first.
    """
    try:
        _note_owned_renderers(run)
    except Unmeasurable as exc:
        run.ownership_unmeasured = str(exc)
        _log(f"renderer ownership unmeasurable: {exc}")


def _owned_renderers_alive(run: Run, procs: list[Proc]) -> list[Proc]:
    """Recorded renderers still running. A recycled pid with another command is not one."""
    return [p for p in procs if run.owned_renderers.get(p.pid) == p.command]


def _mirror(engine: Engine) -> dict[str, Any] | None:
    status, body, _ = engine.call("GET", "/api/v1/state/ui-mirror", timeout=10)
    return body if status == 200 and isinstance(body, dict) else None


def _deck(mirror: dict[str, Any], deck: str = "1") -> dict[str, Any]:
    return (mirror.get("decks") or {}).get(deck) or {}


def _command(engine: Engine, command: dict[str, Any]) -> tuple[int, Any]:
    status, body, _ = engine.call("POST", "/api/v1/commands", {"single": command}, timeout=60)
    return status, body


def _position_ms(mirror: dict[str, Any]) -> float | None:
    pos = _deck(mirror).get("position") or {}
    value = pos.get("ms") if isinstance(pos, dict) else None
    return float(value) if isinstance(value, (int, float)) else None


def _jobs(engine: Engine) -> list[dict[str, Any]]:
    body = engine.get("/api/v1/jobs?limit=200")
    return body if isinstance(body, list) else body.get("jobs", [])


def _job_seconds(job: dict[str, Any]) -> float | None:
    try:
        start = datetime.fromisoformat(job["started_at"])
        end = datetime.fromisoformat(job["finished_at"])
        return round((end - start).total_seconds(), 1)
    except (KeyError, TypeError, ValueError):
        return None


# ----- pure verdict rules (unit-tested in private-path-redacted) -----
def parse_shutdown_log(text: str) -> dict[str, Any]:
    """The shell's own quit record: '[shell shutdown]' lines from engine.log."""
    lines = [ln for ln in text.splitlines() if "[shell shutdown]" in ln]
    exit_ms = [int(m.group(1)) for ln in lines if (m := re.search(r"exited (\d+)ms after SIGTERM", ln))]
    return {"shutdown_lines": lines[-12:], "engine_exit_ms_after_sigterm": exit_ms,
            "sigkill_lines": [ln for ln in lines if "SIGKILL" in ln]}


def quit_problems(quit_s: float, survivors: int, exit_ms: list[int], sigkill_lines: list[str],
                  port_open: bool, *, sigkill_control_blind: bool = False) -> list[str] | None:
    """Problems with a quit, [] when clean, None when the exit time is unmeasured.

    A clean quit does not fail merely because SIGKILL was not logged: absence of
    survivors, a closed port, and no SIGKILL line pass together. ``sigkill_control_blind``
    is set when a sigterm-ignoring control child was left through quit but neither a
  survivor nor a SIGKILL line was recorded.
    """
    if not exit_ms:
        return None
    problems = []
    if survivors:
        problems.append(f"{survivors} process(es) still alive after quit")
    if quit_s > QUIT_TOTAL_MAX_S:
        problems.append(f"quit took {quit_s}s > {QUIT_TOTAL_MAX_S}s")
    if exit_ms[-1] > ENGINE_SIGTERM_EXIT_MAX_MS:
        problems.append(f"engine exited {exit_ms[-1]} ms after SIGTERM > {ENGINE_SIGTERM_EXIT_MAX_MS} ms")
    if sigkill_lines:
        problems.append(f"shell had to SIGKILL: {sigkill_lines[-1][:200]}")
    if port_open:
        problems.append("engine port still listening after quit")
    if sigkill_control_blind:
        problems.append("SIGKILL control child ignored SIGTERM but quit passed without survivor or SIGKILL evidence")
    return problems


def pending_stems_problem(job_id: str | None, status: str | None, seconds: float | None,
                          unstemmed: list[str], total: int, error: Any = None,
                          control_id: str | None = None,
                          resolved_ids: list[str] | None = None) -> str | None:
    """The whole-library job must stem every fixture track and leave the truncated control out.

    scope=pending is resolved at enqueue to the enrich card's not-yet songs
    (STEM-58, apps/webui/server/stems_scope.py). After analysis has read the
    truncated control it counts as cannot-be-made, so the card does not offer
    it and the job must not select it (alpha.2 and alpha.3 failed here
    because this check still expected the job to fail on it). The decode
    failure itself is proved by its own explicit job (decode_control_problem).
    """
    if not job_id:
        return "stems (whole library): the stems job was refused"
    if status not in TERMINAL_JOB_STATES:
        return f"stems (whole library): job {job_id} still {status} at the deadline; unstemmed {unstemmed}"
    if unstemmed:
        return (f"stems (whole library): job {job_id} {status} in {seconds}s but "
                f"{len(unstemmed)} of {total} fixture tracks have no real stem bundle: {unstemmed}")
    if status != "succeeded":
        return f"stems (whole library): job {job_id} {status} in {seconds}s: {str(error)[:200]}"
    if not isinstance(resolved_ids, list):
        return (f"stems (whole library): job {job_id} carries no resolved stable_ids, so what it "
                "selected cannot be judged")
    if control_id and control_id in resolved_ids:
        return (f"stems (whole library): job {job_id} selected the truncated control {control_id!r}, "
                "which the library already knows cannot be separated")
    return None


def decode_control_stems_payload(control_id: str) -> dict[str, Any]:
    """The negative control: separate ONLY the truncated file, by explicit id."""
    return {"stable_ids": [control_id], "tier": "LOCAL"}


def decode_control_problem(job_id: str | None, status: str | None, error: Any,
                           control_id: str | None) -> str | None:
    """The explicit control job must fail, and its error must name the truncated track.

    The local worker records each decode failure as ``<stable_id>: <error>``
    and exits nonzero (scripts/stems_local_worker.py); the runner keeps that
    stderr tail in the job's error.
    """
    if not job_id:
        return "stems decode control: the control job was not created"
    if status not in TERMINAL_JOB_STATES:
        return f"stems decode control: job {job_id} still {status} at the deadline"
    if status == "succeeded":
        return f"stems decode control: job {job_id} succeeded on the truncated control {control_id!r}"
    text = error if isinstance(error, str) else "" if error is None else str(error)
    if status == "failed" and control_id and control_id in text:
        return None
    return (f"stems decode control: job {job_id} {status} but its error does not name the truncated "
            f"control {control_id!r}: {text[:200]}")


def fixture_words_in(text: str, words: list[str]) -> list[str]:
    """The fixture words that appear in text as WHOLE words, in fixture order.

    "build" is not in "building" and "voice" is not in "invoice": a longer
    word that merely contains a fixture word is some other song's text.
    """
    spoken = set(re.findall(r"[a-z0-9]+", text.lower()))
    return [w for w in words if w.lower() in spoken]


def lyrics_problem(lyrics_present: bool, item: dict[str, Any], stems_real: bool,
                   matched_words: list[str] | None = None) -> str | None:
    """Lyrics judged by what GET /lyrics serves, then by how honestly the lane explains a miss.

    Served lyrics must contain at least one word the fixture actually speaks: a
    title collision serving some other song's text is not evidence.
    """
    if lyrics_present:
        if matched_words:
            return None
        return "lyrics: served text contains none of the fixture's spoken words (an unrelated match)"
    state, reason = item.get("state"), item.get("reason")
    # A private fixture is not on LRCLIB, and ASR transcripts come from a
    # CloudSync hub a new user does not have. The honest end of a real run
    # is no_lyrics_found. up_to_date with no lines is the bug: the job never ran.
    if state == "done" and reason == "no_lyrics_found" and item.get("started_at"):
        return None
    if state == "skipped" and reason == "up_to_date":
        return "lyrics: skipped, reason up_to_date"
    if state == "done" and not reason:
        return "lyrics: the lane reported done with no reason but GET /lyrics serves nothing"
    if reason == "no_source" and stems_real:
        return ("lyrics: the lane settled no_source ('track is not in the local stem bundle index') "
                f"although this track's stem bundle exists and streams: lyrics ran {item.get('started_at')}")
    if state in TERMINAL_LANE_STATES:
        return f"lyrics: not available in this build for a track without a public match: state={state} reason={reason}"
    return f"lyrics: no lyrics and no terminal state by the deadline (state={state})"


def host_refused(local_host_name: str) -> bool:
    return any(marker in local_host_name.lower() for marker in REFUSED_HOST_MARKERS)


def _finite_number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and abs(value) != float("inf"))


def bpm_problem(title: str, observed: Any, low: float, high: float) -> str | None:
    """BPM lane. A job phase is not an input: done with no number fails."""
    if not _finite_number(observed) or not (low <= float(observed) <= high):
        return f"analysis: bpm: {title}: observed {observed}, expected {low}..{high}"
    return None


def key_problem(title: str, observed: Any, accept: list[str]) -> str | None:
    """Key lane. ``accept`` is the app's own spellings of the constructed key."""
    if not accept:
        return None
    text = observed.strip() if isinstance(observed, str) else None
    if text not in accept:
        return f"analysis: key: {title}: observed {observed!r}, expected one of {accept}"
    return None


def beatgrid_problem(title: str, beats: Any, expected_first_s: float | None,
                     tolerance_s: float) -> str | None:
    """Beatgrid lane: a grid exists and its first beat time is the constructed one."""
    if not isinstance(beats, list) or not beats or not isinstance(beats[0], dict):
        return f"analysis: beatgrid: {title}: observed {beats!r}, expected a beat list with a first time"
    first = beats[0].get("t")
    if not _finite_number(first):
        return f"analysis: beatgrid: {title}: first beat time observed {first!r}, expected a number"
    if expected_first_s is not None and abs(float(first) - expected_first_s) > tolerance_s:
        return (f"analysis: beatgrid: {title}: first beat {first} s, "
                f"expected {expected_first_s} +/- {tolerance_s} s")
    return None


def waveform_problem(title: str, preview_points: Any, local_bytes: Any, own_status: Any) -> str | None:
    """Waveform lane. Any one stored shape is enough; a status of done is not."""
    points = preview_points if isinstance(preview_points, int) and preview_points > 0 else 0
    local = local_bytes if isinstance(local_bytes, int) and local_bytes > 0 else 0
    if points or local or own_status == "ok":
        return None
    return (f"analysis: waveform: {title}: observed preview_points={preview_points} "
            f"local_bytes={local_bytes} own_status={own_status!r}")


def loudness_problem(title: str, status: Any, value: Any) -> str | None:
    """Loudness lane. The app projects loudness_lufs; a missing value fails."""
    if status == "ok" and _finite_number(value):
        return None
    return f"analysis: loudness: {title}: observed status={status!r} value={value!r}, expected a finite LUFS"


def track_analysis_problems(title: str, observed: dict[str, Any], subject: dict[str, Any],
                            tolerance_s: float) -> list[str]:
    """Every lane of one known-answer track. Ignores job phase on purpose."""
    problems: list[str] = []
    if subject.get("bpm_min") is not None and subject.get("bpm_max") is not None:
        found = bpm_problem(title, observed.get("bpm"), float(subject["bpm_min"]), float(subject["bpm_max"]))
        if found:
            problems.append(found)
    # A subject names a grid only when it names a downbeat or a BPM. A
    # sustained chord has a key and no pulse; too_few_beats is the true result.
    if subject.get("first_downbeat_s") is not None or subject.get("bpm_min") is not None:
        found = beatgrid_problem(title, observed.get("beats"), subject.get("first_downbeat_s"), tolerance_s)
        if found:
            problems.append(found)
    found = key_problem(title, observed.get("key"), list(subject.get("key_accept") or []))
    if found:
        problems.append(found)
    found = waveform_problem(title, observed.get("preview_points"), observed.get("local_bytes"),
                             observed.get("waveform_status"))
    if found:
        problems.append(found)
    found = loudness_problem(title, observed.get("loudness_status"), observed.get("loudness_value"))
    if found:
        problems.append(found)
    return problems


def corrupt_error_visible(observed: dict[str, Any]) -> bool:
    """A per-track failure the UI can show. A job phase of done or error is not one."""
    lanes = (
        ("bpm_status", "bpm_reason"),
        ("key_status", "key_reason"),
        ("loudness_status", "loudness_reason"),
        ("beatgrid_status", "beatgrid_reason"),
        ("waveform_status", "waveform_reason"),
        ("local_status", "local_reason"),
    )
    for status_key, reason_key in lanes:
        if observed.get(status_key) in ("failed", "error") and observed.get(reason_key):
            return True
    # The deck's own waveform field says not_decoded, with the decoder's reason.
    # A retryable miss is the decoder being busy, not a fact about this file.
    if (observed.get("local_status") == "not_decoded" and observed.get("local_reason")
            and observed.get("local_retryable") is not True):
        return True
    needle = observed.get("needle") or ""
    for line in observed.get("log_lines") or []:
        low = str(line).lower()
        if needle and needle in str(line) and any(word in low for word in ("error", "fail", "unreadable", "invalid")):
            return True
    return False


def corrupt_observation_problem(title: str, observed: dict[str, Any]) -> str | None:
    """The negative control: never a stored success, then a visible per-track error.

    A lane error does not excuse a BPM, key, or beat list stored beside it.
    Reject those first. Only a control with no stored success, and a visible
    error, passes.
    """
    if observed.get("bpm") is not None or observed.get("beats") or observed.get("key"):
        return (f"analysis: negative: {title}: stored a result instead of a per-track error "
                f"(bpm={observed.get('bpm')} key={observed.get('key')!r} "
                f"beats={len(observed.get('beats') or [])} beatgrid={observed.get('beatgrid_status')!r})")
    if corrupt_error_visible(observed):
        return None
    return (f"analysis: negative: {title}: no visible per-track error "
            f"(bpm_status={observed.get('bpm_status')!r} beatgrid={observed.get('beatgrid_status')!r} "
            f"reason={observed.get('beatgrid_reason') or observed.get('local_reason')!r})")


def analysis_blocked_problem(negative_title: str, missing_titles: list[str],
                             job_phase: Any, job_error: Any) -> str | None:
    """The corrupt file must not be why every other track has no stored result."""
    if not missing_titles or job_phase != "error":
        return None
    return (f"analysis: negative: {negative_title}: blocked the other tracks, "
            f"which have no stored result ({missing_titles}); job error {str(job_error)[:200]}")


# ----- checks --------------------------------------------------------------------
def check_manifest_sha(run: Run) -> Check:
    check = Check("manifest_sha")
    identity = run.shell.manifest_identity()
    installed = identity.get("git_sha_full", "")
    assert run.engine is not None
    running = run.engine.get("/api/v1/build-info")
    running_sha = running.get("git_sha_full") or running.get("identity", {}).get("git_sha_full") or ""
    check.numbers = {"expected": run.expect_sha, "installed_manifest": installed,
                     "running_engine": running_sha, "running_source": running.get("source")}
    if not installed or not running_sha:
        return check.set(UNKNOWN, "manifest or running build-info carries no full sha")
    if installed == run.expect_sha and running_sha == run.expect_sha:
        return check.set(PASS, f"installed and running sha both {installed[:12]}")
    return check.set(FAIL, f"sha mismatch: expected {run.expect_sha[:12]}, installed {installed[:12]}, running {running_sha[:12]}")


def _rows(body: Any) -> list[dict[str, Any]]:
    """A list endpoint's rows, whether it answers a bare list or an envelope."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        rows = body.get("tracks", body.get("items", []))
        return rows if isinstance(rows, list) else []
    return []


def _import_fixture(run: Run, check: Check) -> str | None:
    """Run the folder import and wait for its job. Returns a FAIL reason or None."""
    engine = run.engine
    assert engine is not None
    library = run.home / "fixture-library"
    code, job, _ = engine.call("POST", "/api/v1/setup/import/folder", {"folders": [str(library)]})
    if code != 202:
        return f"folder import refused: {code} {str(job)[:300]}"
    run.our_job_ids.add(job["id"])
    t0 = time.monotonic()

    def finished() -> dict[str, Any] | None:
        current = engine.get(f"/api/v1/jobs/{job['id']}")
        return current if current.get("status") in TERMINAL_JOB_STATES else None

    done = _poll(finished, IMPORT_TIMEOUT_S)
    check.numbers["import_seconds"] = round(time.monotonic() - t0, 1)
    if done is None:
        return f"import job {job['id']} not finished after {IMPORT_TIMEOUT_S}s"
    if done["status"] != "succeeded":
        return f"import job {done['status']}: {done.get('error')}"
    return None


def _playlist_roundtrip(run: Run, check: Check) -> str | None:
    """Write the fixture playlist through the app's own API and read it back.

    A folder import has no playlist format to read, so this is the playlist
    half of the first-run check. Returns a FAIL reason or None.
    """
    engine = run.engine
    assert engine is not None
    code, created, headers = engine.call("POST", "/api/v1/playlists", {"name": run.fixture.playlist_name})
    if code != 201:
        return f"playlist create refused: {code} {str(created)[:200]}"
    pid = created["playlist_id"]
    etag = headers.get("ETag") or headers.get("etag") or created.get("etag")
    ids = [run.ids_by_title[t] for t in run.fixture.playlist_titles]
    code, filled, _ = engine.call("PUT", f"/api/v1/playlists/{pid}/tracks", {"stable_ids": ids},
                                  headers={"If-Match": str(etag)} if etag else None)
    if code != 200:
        return f"playlist fill refused: {code} {str(filled)[:200]}"
    after = engine.get("/api/v1/health").get("state_db") or {}
    readback = [r.get("stable_id") for r in _rows(engine.get(f"/api/v1/playlists/{pid}/tracks"))]
    check.numbers.update({"playlists_after_create": after.get("playlists"),
                          "playlist_tracks_readback": len(readback), "expected_playlist_tracks": len(ids)})
    if after.get("playlists") != run.fixture.expected_import_playlists + 1 or readback != ids:
        return (f"playlist readback {after.get('playlists')} playlists, members {readback}; "
                f"expected 1 playlist with members {ids} in that order")
    return None


def import_problem(fixture: Fixture, state: dict[str, Any], titles: set[str]) -> str | None:
    """The imported library against the fixture's own numbers."""
    expected = fixture.expected_tracks
    if state.get("tracks") != expected or state.get("tracks_playable") != expected:
        return f"tracks={state.get('tracks')} playable={state.get('tracks_playable')}, fixture has {expected}"
    missing = sorted({t["title"] for t in fixture.tracks} - titles)
    if missing:
        return f"fixture titles missing from /tracks: {missing}"
    if state.get("playlists") != fixture.expected_import_playlists:
        return f"import created playlists={state.get('playlists')}, fixture expects {fixture.expected_import_playlists}"
    return None


def foreign_import_jobs(jobs: list[dict[str, Any]], our_job_ids: set[str]) -> list[dict[str, Any]]:
    """Every import job this harness did not start, whatever its kind.

    Rekordbox import and folder import share setup.import-rekordbox today.
    Another process can still enqueue a different kind whose name contains
    import, change the isolated library, and walk past a guard that matches
    only that one kind.
    """
    foreign: list[dict[str, Any]] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        kind = job.get("kind")
        if not isinstance(kind, str) or "import" not in kind.casefold():
            continue
        if job.get("id") in our_job_ids:
            continue
        foreign.append(job)
    return foreign


_SIGKILL_CONTROL_CHILD = Path(__file__).with_name("app_acceptance_sigkill_control_child.py")


def _spawn_sigterm_ignoring_child(home: Path) -> subprocess.Popen[bytes]:
    """A child that survives SIGTERM, with the run HOME in its argv for the orphan probe."""
    if not _SIGKILL_CONTROL_CHILD.is_file():
        raise Unmeasurable(f"sigkill control script missing: {_SIGKILL_CONTROL_CHILD}")
    marker = home / ".opendj-acceptance-sigkill-control"
    return subprocess.Popen(
        [sys.executable, str(_SIGKILL_CONTROL_CHILD), str(marker)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _reap_sigkill_control_child(child: subprocess.Popen[bytes]) -> None:
    """Hard-kill the control child portably (Popen.kill is SIGKILL on POSIX, TerminateProcess on Windows)."""
    if child.poll() is None:
        with contextlib.suppress(OSError, ProcessLookupError):
            child.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        child.wait(timeout=5)


_SIGKILL_CONTROL_LOG = "[shell shutdown] engine pgid 99: SIGKILLed processes left behind by the exited engine\n"


def exercise_sigkill_quit_control(run: Run, check: Check, *,
                                  survivors: Callable[[], list[Proc]] | None = None) -> str | None:
    """Prove clean_quit can go red on a sigterm-ignoring child before the real quit.

    The child is counted by the same ``survivors`` collector clean_quit uses after quit,
    and the SIGKILL evidence goes through ``parse_shutdown_log``, so a blind collector
    or parser fails the control instead of letting it pass.
    """
    child = _spawn_sigterm_ignoring_child(run.home)
    home_marker = str(run.home)
    if survivors is None:
        def survivors() -> list[Proc]:
            """Default collector: processes carrying the run HOME in argv."""
            return [p for p in _ps() if home_marker in p.command]
    try:
        time.sleep(0.25)
        if child.poll() is not None:
            return "SIGKILL control: sigterm-ignoring child exited before the probe"
        visible = [p for p in survivors() if p.pid == child.pid]
        if not visible:
            return "SIGKILL control: child not visible to the orphan probe"
        if os.name != "nt":
            os.kill(child.pid, signal.SIGTERM)
            time.sleep(0.25)
            if child.poll() is not None:
                return "SIGKILL control: child died on SIGTERM instead of ignoring it"
        left = [p for p in survivors() if p.pid == child.pid]
        survivor_problem = quit_problems(1.0, len(left), [100], [], False)
        if survivor_problem is None or not any("still alive" in item for item in survivor_problem):
            return "SIGKILL control: survivor collector or quit_problems missed the sigterm-ignoring child"
        sigkill_lines = parse_shutdown_log(_SIGKILL_CONTROL_LOG)["sigkill_lines"]
        sigkill_problem = quit_problems(1.0, 0, [100], sigkill_lines, False)
        if sigkill_problem is None or not any("SIGKILL" in item for item in sigkill_problem):
            return "SIGKILL control: parse_shutdown_log or quit_problems missed a SIGKILL log line"
        check.numbers["sigkill_control_child_pid"] = child.pid
        check.evidence.append(f"SIGKILL control: child {child.pid} ignored SIGTERM and was visible before quit")
        run.quit_sigkill_control_exercised = True
        return None
    finally:
        _reap_sigkill_control_child(child)


def plant_foreign_import_control(run: Run, check: Check) -> str | None:
    """Start a foreign import job, require the guard to see it, then cancel and own it."""
    engine = run.engine
    assert engine is not None
    control_dir = run.home / ".opendj-acceptance-foreign-import-control"
    control_dir.mkdir(parents=True, exist_ok=True)
    code, job, _ = engine.call("POST", "/api/v1/setup/import/folder", {"folders": [str(control_dir)]})
    if code != 202 or not isinstance(job, dict) or not job.get("id"):
        return f"foreign import control refused: {code} {str(job)[:200]}"
    control_id = str(job["id"])
    foreign = foreign_import_jobs(_jobs(engine), run.our_job_ids)
    if not any(str(item.get("id")) == control_id for item in foreign):
        return f"foreign import control job {control_id} not listed as foreign"
    matched = next(item for item in foreign if str(item.get("id")) == control_id)
    roots = matched.get("payload", {}).get("roots") if isinstance(matched.get("payload"), dict) else None
    check.numbers["foreign_import_control_job_id"] = control_id
    check.evidence.append(f"foreign import control saw job {control_id} kind={matched.get('kind')} roots={roots}")
    cancel_code, cancel_body, _ = engine.call("POST", f"/api/v1/jobs/{control_id}/cancel", {})
    if cancel_code not in (200, 202):
        return f"foreign import control cancel refused: {cancel_code} {str(cancel_body)[:200]}"

    def finished() -> dict[str, Any] | None:
        current = engine.get(f"/api/v1/jobs/{control_id}")
        return current if current.get("status") in TERMINAL_JOB_STATES else None

    if _poll(finished, 60) is None:
        return f"foreign import control job {control_id} did not finish after cancel"
    run.our_job_ids.add(control_id)
    if foreign_import_jobs(_jobs(engine), run.our_job_ids):
        return f"foreign import control job {control_id} still foreign after claiming it"
    return None


def check_first_run_import(run: Run) -> Check:
    check = Check("first_run_import")
    engine = run.engine
    assert engine is not None
    status = engine.get("/api/v1/setup/status")
    check.numbers.update({"fresh_library_empty": status.get("library_empty"),
                          "fresh_should_show_wizard": status.get("should_show_wizard"),
                          "fresh_tracks": status.get("tracks")})
    if status.get("library_empty") is not True or status.get("tracks") != 0:
        return check.set(FAIL, f"fresh data dir is not an empty first run: tracks={status.get('tracks')}")
    if status.get("should_show_wizard") is not True:
        return check.set(FAIL, "first run on an empty data dir does not offer the setup wizard (should_show_wizard false)")
    failure = _import_fixture(run, check)
    if failure:
        return check.set(FAIL, failure)
    state = engine.get("/api/v1/health").get("state_db") or {}
    rows = _rows(engine.get("/api/v1/tracks?limit=500"))
    run.ids_by_title = {str(r["title"]): str(r["stable_id"]) for r in rows if r.get("stable_id") and r.get("title")}
    check.numbers.update({"tracks": state.get("tracks"), "tracks_playable": state.get("tracks_playable"),
                          "import_playlists": state.get("playlists"),
                          "expected_tracks": run.fixture.expected_tracks,
                          "expected_import_playlists": run.fixture.expected_import_playlists,
                          "titles_listed": sorted(t for t in run.ids_by_title if t)})
    failure = plant_foreign_import_control(run, check)
    if failure:
        return check.set(FAIL, failure)
    foreign = foreign_import_jobs(_jobs(engine), run.our_job_ids)
    if foreign:
        for job in foreign:
            payload = job.get("payload")
            roots = payload.get("roots") if isinstance(payload, dict) else None
            check.evidence.append(
                f"foreign import job {job.get('id')} kind={job.get('kind')} roots={roots}")
        return check.set(UNKNOWN, f"{len(foreign)} import job(s) this run did not start: someone else drove the isolated app")
    failure = import_problem(run.fixture, state, set(run.ids_by_title)) or _playlist_roundtrip(run, check)
    if failure:
        return check.set(FAIL, failure)
    return check.set(PASS, f"{state.get('tracks')}/{run.fixture.expected_tracks} tracks imported in "
                           f"{check.numbers['import_seconds']}s, playlist round-trips "
                           f"{check.numbers['playlist_tracks_readback']} tracks")


def _open_performance(run: Run, check: Check) -> dict[str, Any] | None:
    engine = run.engine
    assert engine is not None
    code, body, _ = engine.call("POST", "/api/v1/shell/navigate", {"route": "/performance"})
    if code != 202:
        raise Unmeasurable(f"shell navigate refused: {code} {str(body)[:200]}")

    def page_ready() -> dict[str, Any] | None:
        mirror = _mirror(engine)
        lease = engine.call("GET", "/api/v1/state/ui-mirror/lease", timeout=10)[1]
        return mirror if mirror and isinstance(lease, dict) and lease.get("held") else None

    t0 = time.monotonic()
    mirror = _poll(page_ready, PAGE_TIMEOUT_S)
    check.numbers["performance_page_s"] = round(time.monotonic() - t0, 1)
    return mirror


def check_deck_load(run: Run) -> Check:
    check = Check("deck_load")
    engine = run.engine
    assert engine is not None
    if _open_performance(run, check) is None:
        return check.set(UNKNOWN, f"performance page never published a mirror lease within {PAGE_TIMEOUT_S}s")
    track_id = run.ids_by_title.get(run.fixture.deck_title)
    if not track_id:
        return check.set(UNKNOWN, f"fixture deck track {run.fixture.deck_title!r} not in library")
    t0 = time.monotonic()
    code, body = _command(engine, {"type": "load", "deck": 1, "stable_id": track_id})
    check.numbers["load_command_status"] = code
    if code != 200:
        return check.set(FAIL, f"load command -> {code}: {str(body)[:300]}")
    loaded = _poll(lambda: (m := _mirror(engine)) and _deck(m).get("stable_id") == track_id and m, LOAD_TIMEOUT_S, 0.25)
    check.numbers["load_to_mirror_s"] = round(time.monotonic() - t0, 2)
    if not loaded:
        return check.set(FAIL, f"deck 1 never reported {track_id} loaded within {LOAD_TIMEOUT_S}s")
    duration = engine.get(f"/api/v1/tracks/{track_id}").get("duration_ms")
    expected_ms = run.fixture.duration_s(run.fixture.deck_title) * 1000
    anlz = engine.get(f"/api/v1/tracks/{track_id}/anlz?points=200", timeout=60)
    preview = (anlz.get("waveform") or {}).get("preview") or {}
    local = anlz.get("local_waveform") or {}
    preview_len = preview.get("length") or len(preview.get("mid") or [])
    local_b64 = local.get("preview_b64") or ""
    local_bytes = len(base64.b64decode(local_b64)) if local_b64 else 0
    check.numbers.update({"duration_ms": duration, "expected_duration_ms": expected_ms,
                          "waveform_kind": (anlz.get("waveform") or {}).get("kind"),
                          "waveform_preview_points": preview_len, "local_waveform_status": local.get("status"),
                          "local_waveform_bytes": local_bytes, "local_waveform_reason": local.get("reason")})
    if not isinstance(duration, (int, float)) or abs(duration - expected_ms) > DURATION_TOLERANCE_MS:
        return check.set(FAIL, f"duration {duration} ms, fixture {expected_ms} ms")
    if not preview_len and not local_bytes:
        return check.set(FAIL, f"no waveform for the loaded track (local_waveform {local.get('status')}: {local.get('reason')})")
    return check.set(PASS, f"deck 1 loaded {run.fixture.deck_title!r} in {check.numbers['load_to_mirror_s']}s, "
                           f"duration {duration} ms, waveform present")


def classify_pause_control(paused: dict[str, Any]) -> tuple[str, str]:
    """The 2 s post-pause sample is the negative control, not the silence poll alone."""
    if paused.get("fresh_samples", 0) <= 0 or paused.get("rms_max") is None:
        return UNKNOWN, "no fresh meter reading in the paused window"
    paused_moved = (paused["position_last"] or 0) - (paused["position_first"] or 0)
    rms = paused["rms_max"]
    if paused_moved > 0:
        return FAIL, (f"pause does not silence the output within {PAUSE_SILENCE_MAX_S}s: playhead moved "
                      f"{paused_moved:.0f} ms and rms {rms:.4f} in the 2s after")
    if rms >= RMS_AUDIBLE_MIN:
        return UNKNOWN, (f"paused deck is frozen but the meter still reads a FRESH rms {rms:.4f}: "
                         "the meter does not read zero when silent")
    return PASS, ""


def audio_verdict(moving: bool, silent: bool, playing: dict[str, Any], paused: dict[str, Any],
                  device_ok: bool) -> tuple[str, str]:
    """Playback judged by the page's own meter, with the paused deck as the negative control.

    ``silent`` records whether the pre-sample poll saw a fresh quiet reading; the paused
    window sample is authoritative and a failed poll does not fail a good control.
    """
    del silent  # timing evidence lives in check numbers only
    if playing.get("rms_max") is None or playing.get("fresh_samples", 0) <= 0:
        return UNKNOWN, "no fresh meter reading: the output level is unmeasurable"
    pause_verdict, pause_summary = classify_pause_control(paused)
    if pause_verdict != PASS:
        return pause_verdict, pause_summary
    advanced = (playing["position_last"] or 0) - (playing["position_first"] or 0)
    if not playing["playing_seen"] or not moving:
        return FAIL, f"deck never moved within {PLAY_START_MAX_S}s of the play command"
    if advanced < 1000:
        return FAIL, f"playhead advanced only {advanced:.0f} ms in {PLAY_SAMPLE_S}s"
    if playing["rms_max"] < RMS_AUDIBLE_MIN:
        return FAIL, (f"deck plays (playhead +{advanced:.0f} ms) but the meter max is {playing['rms_max']} "
                      f"< {RMS_AUDIBLE_MIN}: silent output ({playing['fresh_samples']} fresh samples)")
    first_audible = playing.get("first_audible_s")
    if first_audible is None or first_audible > AUDIBLE_WITHIN_S:
        return FAIL, (f"first audible meter reading {first_audible}s after play, over the "
                      f"{AUDIBLE_WITHIN_S}s limit")
    if not device_ok:
        return FAIL, f"playback is audible (rms max {playing['rms_max']:.4f}) but the output-health surface is broken"
    return PASS, (f"rms max {playing['rms_max']:.4f} while playing (+{advanced:.0f} ms), first audible "
                  f"{first_audible:.2f}s after play, silent after pause")


def check_audio_plays(run: Run) -> Check:
    check = Check("audio_plays")
    engine = run.engine
    assert engine is not None
    code, health, _ = engine.call("GET", "/api/v1/audio/output-health", timeout=15)
    if not isinstance(health, dict):
        return check.set(UNKNOWN, f"output-health -> {code}: {str(health)[:200]}")
    device_ok = health.get("verdict") == "ok" and health.get("device_delivering") is True
    check.numbers.update({"output_health_status": code, "output_health": health,
                          "output_device": health.get("default_device_name"), "device_ok": device_ok})
    if not device_ok:
        check.defects.append(f"output-health cannot measure the device: HTTP {code} "
                             f"{health.get('verdict')} {health.get('reason') or str(health)[:200]}")
    mirror = _mirror(engine)
    if not mirror or not _deck(mirror).get("stable_id"):
        return check.set(UNKNOWN, "no loaded deck to play (deck_load did not pass)")
    start_pos = _position_ms(mirror) or 0.0
    t0 = time.monotonic()
    code, body = _command(engine, {"type": "play", "deck": 1, "playing": True})
    if code != 200:
        return check.set(FAIL, f"play command -> {code}: {str(body)[:300]}")
    moving = _poll(lambda: (m := _mirror(engine)) and (_position_ms(m) or 0) > start_pos + 200, PLAY_START_MAX_S, 0.1)
    check.numbers["play_to_motion_s"] = round(time.monotonic() - t0, 2) if moving else None
    playing = _sample(engine, PLAY_SAMPLE_S, play_started=t0)
    t1 = time.monotonic()
    code, body = _command(engine, {"type": "play", "deck": 1, "playing": False})
    if code != 200:
        return check.set(UNKNOWN, f"pause command -> {code}: the negative control could not run")
    silent = _poll(lambda: _is_silent(engine), PAUSE_SILENCE_MAX_S, 0.25)
    check.numbers["pause_to_silence_s"] = round(time.monotonic() - t1, 2) if silent else None
    paused = _sample(engine, 2.0)
    check.numbers.update({"playing": playing, "paused": paused, "rms_audible_min": RMS_AUDIBLE_MIN,
                          "context_state": (_mirror(engine) or {}).get("context_state")})
    verdict, summary = audio_verdict(bool(moving), bool(silent), playing, paused, device_ok)
    if verdict != PASS:
        check.defects.append(summary)
    elif verdict == PASS:
        summary += (f", motion {check.numbers['play_to_motion_s']}s after play, silent "
                    f"{check.numbers['pause_to_silence_s']}s after pause, device {health.get('default_device_name')!r}")
    return check.set(verdict, summary)


def _is_silent(engine: Engine) -> bool:
    """Paused means a fresh meter under the audible line and a frozen playhead."""
    first = _mirror(engine)
    if not first:
        return False
    if "received_at" not in first:
        raise Unmeasurable("ui-mirror carries no received_at: two publishes cannot be told apart")
    # The page publishes about once a second: compare two DIFFERENT publishes,
    # or an unchanged document reads as a frozen playhead.
    second = _poll(lambda: (m := _mirror(engine)) and m.get("received_at") != first.get("received_at") and m, 3.0, 0.2)
    if not second:
        return False
    return pause_meter_is_silent(_meter(second), _position_ms(first) == _position_ms(second))


def pause_meter_is_silent(meter: dict[str, Any] | None, frozen: bool) -> bool:
    """Silence is a fresh meter under the audible line and a frozen playhead.

    A stale meter keeps its last value. That is not a measurement of silence.
    """
    if not frozen or not isinstance(meter, dict):
        return False
    rms = meter.get("rms")
    if meter.get("fresh") is not True or isinstance(rms, bool) or not isinstance(rms, (int, float)):
        return False
    return rms < RMS_AUDIBLE_MIN


def fresh_meter_rms(levels: list[float]) -> float | None:
    """The highest fresh meter level. No fresh sample is unmeasured, not zero."""
    if not levels:
        return None
    return max(levels)


def _meter(mirror: dict[str, Any]) -> dict[str, Any] | None:
    meter = (mirror.get("audio_health") or {}).get("meter")
    return meter if isinstance(meter, dict) else None


def _sample(engine: Engine, seconds: float, play_started: float | None = None) -> dict[str, Any]:
    """Sample the page's own output meter (audio_health.meter: rms + age + fresh).

    A level only counts when the meter calls it FRESH: the meter keeps its
    last value when sampling stops, so a stale rms is not a current level.
    """
    levels, stale, positions, playing_seen, audible_seen, meters = [], 0, [], False, False, 0
    first_audible_s: float | None = None
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        mirror = _mirror(engine)
        if mirror:
            meter = _meter(mirror)
            if meter is not None:
                meters += 1
                if meter.get("fresh") is True and isinstance(meter.get("rms"), (int, float)):
                    levels.append(float(meter["rms"]))
                    if (play_started is not None and first_audible_s is None
                            and float(meter["rms"]) >= RMS_AUDIBLE_MIN):
                        first_audible_s = round(time.monotonic() - play_started, 2)
                else:
                    stale += 1
            pos = _position_ms(mirror)
            if pos is not None:
                positions.append(pos)
            playing_seen |= bool(_deck(mirror).get("playing"))
            audible_seen |= bool(_deck(mirror).get("audible"))
        time.sleep(0.25)
    return {"meter_samples": meters, "fresh_samples": len(levels), "stale_samples": stale,
            "rms_max": fresh_meter_rms(levels),
            "rms_nonzero_samples": sum(1 for v in levels if v >= RMS_AUDIBLE_MIN),
            "position_first": positions[0] if positions else None,
            "position_last": positions[-1] if positions else None,
            "playing_seen": playing_seen, "audible_seen": audible_seen, "first_audible_s": first_audible_s}


def judge_memory_cycles(before: dict[str, Any], after: dict[str, Any], cycles: int) -> tuple[str, str, dict[str, Any]]:
    """Verdict, summary and numbers for deck memory across load/eject cycles (PERF-17246).

    Judged: the settled deck footprint (renderer plus engine process) retained
    per cycle, and that footprint against the register's warn and alarm lines.
    Job workers are engine children (analysis, stems); they are reported and
    never judged here: the alpha.3 run's 1.17 GB of them was a stems
    separation, not a deck. A sample that never settled cannot PASS.
    """
    retained = round(after["deck_fp_mb"] - before["deck_fp_mb"], 1)
    per_cycle = round(retained / cycles, 1)
    numbers: dict[str, Any] = {
        "retained_mb": retained, "retained_per_cycle_mb": per_cycle,
        "thresholds_mb": {"retained_per_cycle": MEMORY_RETAINED_PER_CYCLE_MB, "warn": RSS_WARN_MB,
                          "alarm": RSS_ALARM_MB, "measure": "phys_footprint after the renderer's GC settled",
                          "source": "private-path-redacted RAM / decoded PCM"},
    }
    watched = ("webview_fp_mb", "engine_main_fp_mb")
    over = [k for k in watched if after[k] >= RSS_WARN_MB]
    over_alarm = [k for k in over if after[k] >= RSS_ALARM_MB]
    numbers["over_budget"] = over
    if over_alarm:
        numbers["over_alarm_mb"] = {k: after[k] for k in over_alarm}
    summary = (f"deck footprint {before['deck_fp_mb']} -> {after['deck_fp_mb']} MB after {cycles} load/eject "
               f"cycles = {per_cycle} MB retained per cycle (renderer {after['webview_fp_mb']}, engine "
               f"{after['engine_main_fp_mb']}; job workers {after['job_workers_fp_mb']} MB, not judged)")
    problems = []
    if per_cycle > MEMORY_RETAINED_PER_CYCLE_MB:
        problems.append(f"retains {per_cycle} MB per cycle, over {MEMORY_RETAINED_PER_CYCLE_MB} MB: a leak")
    if over:
        problems.append(f"over the {RSS_WARN_MB} MB warn line: {over}"
                        + (f"; over the {RSS_ALARM_MB} MB alarm line: {over_alarm}" if over_alarm else ""))
    if problems:
        return FAIL, f"{summary}; " + "; ".join(problems), numbers
    unsettled = [name for name, sample in (("before", before), ("after", after)) if not sample.get("settled")]
    if unsettled:
        return UNKNOWN, f"{summary}; footprint still moving after {MEMORY_SETTLE_MAX_S:.0f}s: {unsettled}", numbers
    return PASS, summary, numbers


def _wait_deck(engine: Engine, stable_id: str | None) -> bool:
    """Deck 1 reports stable_id (None = empty) within MEMORY_LOAD_WAIT_S."""
    return bool(_poll(lambda: (m := _mirror(engine)) is not None and _deck(m).get("stable_id") == stable_id,
                      MEMORY_LOAD_WAIT_S, 0.25))


def check_memory(run: Run) -> Check:
    check = Check("memory")
    engine = run.engine
    assert engine is not None
    check.numbers["boot"] = run.memory_boot
    ids = [run.ids_by_title[t["title"]] for t in run.fixture.tracks if t["title"] in run.ids_by_title]
    sample = lambda: _memory_sample(run, footprints=_footprint_mb)  # noqa: E731
    code, body = _command(engine, {"type": "unload", "deck": 1})
    if code != 200 or not _wait_deck(engine, None):
        return check.set(UNKNOWN, f"deck 1 could not be emptied before the cycles: {code} {str(body)[:200]}")
    before = settled_memory_sample(sample)
    check.numbers["before_cycles"] = before
    for cycle in range(MEMORY_CYCLES):
        track_id = ids[cycle % len(ids)]
        for command, want in (({"type": "load", "deck": 1, "stable_id": track_id}, track_id),
                              ({"type": "unload", "deck": 1}, None)):
            code, body = _command(engine, command)
            if code != 200:
                return check.set(UNKNOWN, f"cycle {cycle + 1} {command['type']} -> {code}: {str(body)[:200]}")
            if not _wait_deck(engine, want):
                return check.set(UNKNOWN, f"cycle {cycle + 1}: deck 1 never reported {want!r} "
                                          f"within {MEMORY_LOAD_WAIT_S:.0f}s")
    after = settled_memory_sample(sample)
    check.numbers["after_cycles"] = after
    check.numbers["cycles"] = MEMORY_CYCLES
    verdict, summary, judged = judge_memory_cycles(before, after, MEMORY_CYCLES)
    check.numbers.update(judged)
    return check.set(verdict, summary)


def check_memory_after_boot(run: Run) -> Check:
    """Gate the memory check on a measured boot RSS: unmeasured boot is UNKNOWN, never PASS."""
    if not run.memory_boot.get("total_mb"):
        return Check("memory").set(UNKNOWN, f"boot RSS unmeasured: {run.memory_boot.get('error')}")
    return check_memory(run)

def _enqueue(engine: Engine, lane: str, track_id: str) -> tuple[int, Any]:
    code, body, _ = engine.call("POST", "/api/v1/library-jobs/enqueue",
                                {"lane": lane, "stable_ids": [track_id]})
    return code, body


REQUIRED_STEM_PARTS = STEM_PARTS


def stem_bundle_is_real(parts: list[str], seconds: float, min_seconds: float,
                        part_responses: dict[str, tuple[int, int]]) -> bool:
    """Each required part must stream, and the shared frames must cover the track.

    The manifest publishes one frame count. A bundle can name four parts and
    still hide a missing or truncated drums, bass, or other file when only
    the vocals body is read. Each part's own response is the coverage check
    the manifest cannot make: HTTP 200 and more than STEM_PART_MIN_BYTES.
    """
    if any(name not in parts for name in REQUIRED_STEM_PARTS):
        return False
    if seconds < 0.9 * min_seconds:
        return False
    for name in REQUIRED_STEM_PARTS:
        code, size = part_responses.get(name, (0, 0))
        if code != 200 or size <= STEM_PART_MIN_BYTES:
            return False
    return True


def _stem_bundle(engine: Engine, track_id: str, min_seconds: float) -> dict[str, Any] | None:
    """Presence of real stem output for one track, never a job status.

    Real = the track's stem state is local, the manifest names every canonical
    part (STEM_PARTS), its frame count covers the track, and each of those
    parts actually streams back more than STEM_PART_MIN_BYTES.
    """
    body = engine.call("GET", f"/api/v1/tracks/{track_id}/stems")[1]
    state = engine.call("GET", f"/api/v1/tracks/{track_id}/stems/state")[1]
    if not (isinstance(body, dict) and isinstance(body.get("parts"), dict)
            and isinstance(state, dict) and state.get("state") == "local"):
        return None
    parts = sorted(body["parts"])
    seconds = body.get("frame_count", 0) / max(body.get("sample_rate_hz", 1), 1)
    part_responses = {
        name: engine.get_size(f"/api/v1/tracks/{track_id}/stems/{name}")
        for name in REQUIRED_STEM_PARTS
    }
    vocal_code, vocal_size = part_responses["vocals"]
    missing = sorted(set(STEM_PARTS) - set(parts))
    not_streaming = [name for name, (code, size) in part_responses.items()
                     if name not in missing and (code != 200 or size <= STEM_PART_MIN_BYTES)]
    return {"parts": parts, "seconds": round(seconds, 1), "model": body.get("model"),
            "required_parts": list(STEM_PARTS), "missing_parts": missing,
            "part_responses": {name: {"status": code, "bytes": size}
                               for name, (code, size) in part_responses.items()},
            "parts_not_streaming": not_streaming,
            "probe_part": "vocals", "probe_part_status": vocal_code, "probe_part_bytes": vocal_size,
            "real": stem_bundle_is_real(parts, seconds, min_seconds, part_responses)}


def per_track_enqueue_problem(code: int | None, body: Any, track_id: str) -> str | None:
    """None when the library-lane enqueue accepted this track. Otherwise why it did not."""
    if code != 201 or not isinstance(body, dict):
        return f"stems: per-track library enqueue failed or did nothing (status={code})"
    ids: set[str] = set()
    items = body.get("items")
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("stable_id"), str):
                ids.add(item["stable_id"])
    running = body.get("already_running")
    if isinstance(running, list):
        ids.update(sid for sid in running if isinstance(sid, str))
    if track_id not in ids:
        return f"stems: per-track library enqueue did nothing for this track (status={code})"
    return None


def pending_scope_stems_payload() -> dict[str, Any]:
    """The whole-library stems job: every pending file, including the truncated control.

    Naming stable ids and leaving scope unset lets the job succeed without
    ever decoding the corrupt file. scope=pending is resolved by the worker
    after that file's bytes have been replaced, so the failure is part of
    the run. An explicit id list is the omission this check exists to reject.
    """
    return {"scope": "pending", "tier": "LOCAL"}


def _enqueue_record(code: int, body: Any) -> dict[str, Any]:
    """The part of an enqueue response that proves a job was created."""
    record: dict[str, Any] = {"status": code, "stable_ids": [], "already_running": []}
    if not isinstance(body, dict):
        return record
    items = body.get("items")
    if isinstance(items, list):
        record["stable_ids"] = [
            item["stable_id"] for item in items
            if isinstance(item, dict) and isinstance(item.get("stable_id"), str) and item["stable_id"]
        ]
    running = body.get("already_running")
    if isinstance(running, list):
        record["already_running"] = [item for item in running if isinstance(item, str) and item]
    return record


def stems_start_problem(numbers: dict[str, Any], evidence: list[str], track_id: str) -> str | None:
    """A start that threw, or a required job that was never created, is a failure.

    The later bundle check cannot pass this. A per-track lane can report a
    real bundle from some other path while this start never created its job.
    """
    start_error = numbers.get("start_error")
    if isinstance(start_error, str) and start_error:
        return f"stems_lyrics: start failed: {start_error}"
    for line in evidence:
        if isinstance(line, str) and line.startswith("enqueue failed:"):
            return f"stems_lyrics: start failed: {line}"
    for lane in ("stems", "lyrics"):
        record = _dict_at(numbers, f"{lane}_enqueue")
        status = record.get("status")
        ids = record.get("stable_ids")
        running = record.get("already_running")
        created = (
            status == 201
            and isinstance(ids, list)
            and isinstance(running, list)
            and (track_id in ids or track_id in running)
        )
        if not created:
            return f"stems_lyrics: {lane} job was not created for {track_id} (status {status})"
    status = numbers.get("pending_job_status")
    job_id = numbers.get("pending_job_id")
    if status != 201 or not isinstance(job_id, str) or not job_id:
        return (
            f"stems_lyrics: pending stems job was not created (status {status}, id {job_id!r})"
        )
    return None


def start_stems_lyrics(run: Run, check: Check) -> None:
    """Enqueue the per-track stems and lyrics lanes so they overlap the deck checks.

    Per track (right-click / library lane): stems + lyrics for the vocal track.
    The whole-library scope=pending job is not started here. It writes the same
    stem bundle, so it starts only after the per-track lane has its own terminal
    result (see start_pending_stems).
    """
    engine = run.engine
    assert engine is not None
    track_id = run.ids_by_title.get(run.fixture.stems_lyrics_title)
    if not track_id:
        return
    check.numbers["stems_tiers"] = engine.call("GET", "/api/v1/stems/tiers")[1]
    for lane in ("stems", "lyrics"):
        code, body = _enqueue(engine, lane, track_id)
        check.numbers[f"{lane}_enqueue_status"] = code
        check.numbers[f"{lane}_enqueue"] = _enqueue_record(code, body)
        if lane == "stems":
            check.numbers["stems_enqueue_judged"] = True
            check.numbers["stems_enqueue_problem"] = per_track_enqueue_problem(code, body, track_id)
        check.evidence.append(f"enqueue {lane} -> {code}: {str(body)[:300]}")


def start_pending_stems(run: Run, check: Check) -> None:
    """The readiness-panel 'generate stems for pending' job, after the per-track probe."""
    engine = run.engine
    assert engine is not None
    track_id = run.ids_by_title.get(run.fixture.stems_lyrics_title)
    if not track_id:
        return
    payload = pending_scope_stems_payload()
    code, job, _ = engine.call("POST", "/api/v1/jobs",
                               {"kind": "stems.separate", "payload": payload})
    check.numbers["pending_job_status"] = code
    check.numbers["pending_job_payload"] = payload
    if isinstance(job, dict) and isinstance(job.get("id"), str) and job["id"]:
        check.numbers["pending_job_id"] = job["id"]
    check.evidence.append(f"stems.separate {json.dumps(payload)} -> {code}: {str(job)[:300]}")
    problem = stems_start_problem(check.numbers, check.evidence, track_id)
    if problem:
        raise RuntimeError(problem)


def track_stems_problem(stems: dict[str, Any] | None, item: dict[str, Any],
                        enqueue_problem: str | None = None) -> str | None:
    """The per-track library-lane stems action, judged on its own enqueue and terminal state.

    A real bundle is not enough: the scope=pending job writes the same files,
    and a broken right-click action must still fail.
    """
    if enqueue_problem:
        return enqueue_problem
    state = item.get("state")
    real = bool(stems and stems.get("real"))
    if state == "done" and real:
        return None
    if real:
        return (f"stems: a real bundle exists but the per-track library lane did not finish it "
                f"(state={state})")
    if state == "done":
        return (f"stems: the lane reported done ({item.get('started_at')} -> {item.get('finished_at')}) "
                f"but no real stem bundle exists for the track ({stems})")
    if state in TERMINAL_LANE_STATES:
        return f"stems: honest failure, state={state} reason={item.get('reason')}"
    return f"stems: no bundle and no terminal state by the deadline (state={state})"


def _worker_mentions(logs_dir: Path) -> dict[str, int]:
    """How often each data-dir log names a stems worker (0 everywhere = output not captured)."""
    if not logs_dir.is_dir():
        return {}
    return {log.name: sum(log.read_text(errors="replace").count(w)
                          for w in ("stems_local_worker", "stems_r2_first_worker"))
            for log in sorted(logs_dir.glob("*")) if log.is_file()}


# The engine logs each job worker's start and exit with the worker's script name
# and its bounded, scrubbed stderr tail (apps/shared/worker_log.py, STEM-17243).
STEMS_WORKER_LOG_NEEDLE = " worker stems_"
WORKER_LOG_TAIL_LINES = 40


def stems_worker_log_tail(logs_dir: Path, limit: int = WORKER_LOG_TAIL_LINES) -> list[str]:
    """The engine log's last stems-worker lines (start, exit, stderr tail), oldest first."""
    lines: list[str] = []
    for name in ("engine.log", "engine-warn.log"):
        log = logs_dir / name
        if log.is_file():
            lines += [f"{name}: {line}" for line in log.read_text(errors="replace").splitlines()
                      if STEMS_WORKER_LOG_NEEDLE in line]
    return lines[-limit:]


@dataclass
class StemsProbe:
    engine: Engine
    track_id: str
    track_seconds: float
    pending_id: str | None

    def stems(self) -> dict[str, Any] | None:
        return _stem_bundle(self.engine, self.track_id, self.track_seconds)

    def lyrics(self) -> dict[str, Any] | None:
        code, body, _ = self.engine.call("GET", f"/api/v1/tracks/{self.track_id}/lyrics")
        return body if code == 200 and isinstance(body, dict) and body.get("lines") else None

    def lane_item(self, lane: str) -> dict[str, Any]:
        body = self.engine.call("GET", f"/api/v1/library-jobs?lane={lane}&include=settled")[1]
        items = body.get("items", []) if isinstance(body, dict) else []
        return next((i for i in items if i.get("stable_id") == self.track_id), {})

    def pending_job(self) -> dict[str, Any]:
        if not self.pending_id:
            return {}
        return self.engine.call("GET", f"/api/v1/jobs/{self.pending_id}")[1] or {}

    def wait_for_job(self, job_id: str, deadline: float) -> dict[str, Any]:
        """One job's terminal record, bounded by the shared stems deadline."""
        while True:
            body = self.engine.call("GET", f"/api/v1/jobs/{job_id}")[1]
            current = body if isinstance(body, dict) else {}
            if current.get("status") in TERMINAL_JOB_STATES or time.monotonic() >= deadline:
                return current
            time.sleep(3)

    def wait_until_lane_terminal(self, lane: str, deadline: float) -> dict[str, Any]:
        """This lane's own terminal item. A stem bundle from another job does not settle it."""
        item: dict[str, Any] = {}
        while True:
            item = self.lane_item(lane)
            if item.get("state") in TERMINAL_LANE_STATES or time.monotonic() >= deadline:
                return item
            time.sleep(5)

    def wait_for_pending_and_lyrics(self, deadline: float) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """After the per-track stems lane has already been judged."""
        stems = lyrics = None
        while True:
            stems = stems if stems and stems.get("real") else self.stems()
            lyrics = lyrics or self.lyrics()
            lyrics_settled = bool(lyrics) or self.lane_item("lyrics").get("state") in TERMINAL_LANE_STATES
            pending_settled = not self.pending_id or self.pending_job().get("status") in TERMINAL_JOB_STATES
            if (lyrics_settled and pending_settled) or time.monotonic() >= deadline:
                return stems, lyrics
            time.sleep(5)


def _run_decode_control(run: Run, check: Check, probe: StemsProbe, deadline: float) -> dict[str, Any]:
    """Enqueue the explicit truncated-file job after the pending job settled; wait for its end."""
    engine = run.engine
    assert engine is not None
    control_id = run.ids_by_title.get(run.fixture.negative_title)
    if not control_id:
        return {}
    payload = decode_control_stems_payload(control_id)
    code, job, _ = engine.call("POST", "/api/v1/jobs", {"kind": "stems.separate", "payload": payload})
    check.evidence.append(f"decode control stems.separate {json.dumps(payload)} -> {code}: {str(job)[:300]}")
    if code != 201 or not isinstance(job, dict) or not isinstance(job.get("id"), str):
        return {}
    current = probe.wait_for_job(job["id"], deadline)
    check.numbers["decode_control_job"] = {k: current.get(k) for k in ("id", "status", "error", "message")}
    return current


def _per_track_enqueue_problem(check: Check, track_id: str) -> str | None:
    if not check.numbers.get("stems_enqueue_judged"):
        return per_track_enqueue_problem(None, None, track_id)
    stored = check.numbers.get("stems_enqueue_problem")
    return stored if isinstance(stored, str) else None


def check_stems_lyrics(run: Run, check: Check, deadline: float) -> Check:
    engine = run.engine
    assert engine is not None
    track_id = run.ids_by_title.get(run.fixture.stems_lyrics_title)
    if not track_id:
        return check.set(UNKNOWN, f"fixture track {run.fixture.stems_lyrics_title!r} not in library")
    probe = StemsProbe(engine, track_id, run.fixture.duration_s(run.fixture.stems_lyrics_title), None)
    enqueue_problem = _per_track_enqueue_problem(check, track_id)
    # Finish the right-click lane before scope=pending can write the same bundle.
    per_track_item = (probe.wait_until_lane_terminal("stems", deadline) if enqueue_problem is None
                      else probe.lane_item("stems"))
    per_track_bundle = probe.stems()
    try:
        start_pending_stems(run, check)
    except Exception as exc:
        check.evidence.append(f"pending enqueue failed: {type(exc).__name__}: {exc}")
    start_problem = stems_start_problem(check.numbers, check.evidence, track_id)
    if start_problem:
        check.defects.append(start_problem)
        return check.set(FAIL, start_problem)
    pending_id = check.numbers.get("pending_job_id")
    probe.pending_id = pending_id if isinstance(pending_id, str) else None
    # One absolute deadline for the per-track lane and the scope=pending job:
    # a hang in either is bounded by the same stems deadline, never by two.
    stems, lyrics = probe.wait_for_pending_and_lyrics(deadline)
    control_job = _run_decode_control(run, check, probe, deadline)
    per_track = {t["title"]: _stem_bundle(engine, run.ids_by_title.get(t["title"], ""), t["duration_ms"] / 1000)
                 for t in run.fixture.tracks if t["title"] != run.fixture.negative_title}
    pending = probe.pending_job()
    items = {lane: probe.lane_item(lane) for lane in ("stems", "lyrics")}
    items["stems"] = per_track_item
    words_code, words, _ = engine.call("GET", f"/api/v1/tracks/{track_id}/lyrics/words")
    mentions = _worker_mentions(run.shell.data_dir(run.home) / "logs")
    check.numbers.update({
        "per_track_stems": per_track, "per_track_lane_stems": per_track_bundle,
        "library_job_items": items, "stems": stems,
        "lyrics_present": bool(lyrics), "lyrics_words_status": words_code, "lyrics_words": str(words)[:400],
        "pending_job": {**{k: pending.get(k) for k in ("id", "status", "message", "error", "started_at",
                                                        "finished_at", "worker_argv")},
                        "seconds": _job_seconds(pending) if pending else None},
        "worker_output_in_data_dir_logs": mentions,
        "library_readiness": engine.call("GET", "/api/v1/library/readiness")[1],
        "jobs": [{"id": j["id"], "kind": j["kind"], "status": j["status"], "seconds": _job_seconds(j),
                  "payload": j.get("payload"), "message": j.get("message")}
                 for j in _jobs(engine) if j.get("kind", "").startswith(("stems", "lyrics"))]})
    if lyrics:
        text = " ".join(str(line.get("text", "")) for line in lyrics.get("lines", []))
        check.numbers["lyrics_known_words_matched"] = fixture_words_in(text, run.fixture.lyrics_words)
    uncaptured = (None if sum(mentions.values()) else
                  f"stems worker output is not captured: 0 mentions of the worker in {sorted(mentions)}")
    unstemmed = [title for title, bundle in per_track.items() if not (bundle and bundle["real"])]
    control_id = run.ids_by_title.get(run.fixture.negative_title)
    check.numbers["truncated_control_id"] = control_id
    pending_payload = pending.get("payload") if isinstance(pending.get("payload"), dict) else {}
    resolved_ids = pending_payload.get("stable_ids")
    check.numbers["pending_job"]["resolved_from"] = pending_payload.get("resolved_from")
    check.numbers["pending_job"]["stable_ids"] = resolved_ids
    problems = [p for p in (
        pending_stems_problem(probe.pending_id, pending.get("status"), check.numbers["pending_job"]["seconds"],
                              unstemmed, len(per_track), pending.get("error"), control_id,
                              resolved_ids if isinstance(resolved_ids, list) else None),
        decode_control_problem(control_job.get("id"), control_job.get("status"), control_job.get("error"),
                               control_id),
        track_stems_problem(per_track_bundle, per_track_item, enqueue_problem),
        lyrics_problem(bool(lyrics), items["lyrics"], bool(stems and stems["real"]),
                       check.numbers.get("lyrics_known_words_matched")),
        uncaptured,
    ) if p]
    tail = stems_worker_log_tail(run.shell.data_dir(run.home) / "logs")
    check.numbers["stems_worker_log_tail"] = tail
    if problems:
        # The worker's own account of the failure, so the report says why.
        check.evidence.append("stems worker lines in the engine log (last "
                              f"{WORKER_LOG_TAIL_LINES}):\n" + ("\n".join(tail) or "(none)"))
    if not problems:
        return check.set(PASS, f"pending stems job left the truncated control out and stemmed all "
                               f"{len(per_track)} other fixture tracks; the explicit control job failed "
                               "naming it; each required part streamed; vocal track lyrics present")
    check.defects += problems
    return check.set(FAIL, "; ".join(problems))


def _rekordbox_masters(home: Path) -> list[str]:
    if not home.is_dir():
        return []
    return [str(path) for path in home.rglob("master.db")]


def _import_job(run: Run) -> dict[str, Any]:
    """The run's import of the fixture library, else its first job by id, else {}.

    ``our_job_ids`` is a set that also holds the foreign-import control job, so
    taking whichever id the set yields first judged the control half the time
    (demon-llama, Sat 28 Nov 2026).
    """
    engine = run.engine
    assert engine is not None
    library = str(run.home / "fixture-library")
    jobs: list[dict[str, Any]] = []
    for job_id in sorted(run.our_job_ids):
        _code, body, _headers = engine.call("GET", f"/api/v1/jobs/{job_id}", timeout=15)
        if isinstance(body, dict) and body.get("id") == job_id:
            jobs.append(body)
    for job in jobs:
        payload = _dict_at(job, "payload")
        if any(str(Path(root)) == library for root in payload.get("roots") or payload.get("folders") or []):
            return job
    return jobs[0] if jobs else {}


def _dict_at(source: dict[str, Any], key: str) -> dict[str, Any]:
    """``source[key]`` when it is a dict, else an empty dict."""
    value = source.get(key)
    return value if isinstance(value, dict) else {}


def _list_at(source: dict[str, Any], key: str) -> list[Any]:
    """``source[key]`` when it is a list, else an empty list."""
    value = source.get(key)
    return value if isinstance(value, list) else []


def _preview_points(waveform: dict[str, Any]) -> int:
    preview = _dict_at(waveform, "preview")
    length = preview.get("length")
    if isinstance(length, int) and length > 0:
        return length
    mid = _list_at(preview, "mid")
    return len(mid)


def _local_bytes(local: dict[str, Any]) -> int:
    encoded = local.get("preview_b64") or ""
    if isinstance(encoded, str) and encoded:
        try:
            return len(base64.b64decode(encoded))
        except (ValueError, TypeError):
            return 0
    size = local.get("bytes")
    return size if isinstance(size, int) and size > 0 else 0


def _lane(provenance: dict[str, Any], name: str) -> dict[str, Any]:
    item = provenance.get(name)
    return item if isinstance(item, dict) else {}


def _observe_track(engine: Engine, track_id: str) -> dict[str, Any]:
    """Stored analysis for one track, read the way the library and the deck read it."""
    _status, track, _headers = engine.call("GET", f"/api/v1/tracks/{track_id}", timeout=30)
    if not isinstance(track, dict):
        track = {}
    provenance = _dict_at(track, "provenance")
    bpm_lane = _lane(provenance, "bpm")
    key_lane = _lane(provenance, "key")
    loud_lane = _lane(provenance, "loudness_lufs")
    _code, anlz, _headers = engine.call("GET", f"/api/v1/tracks/{track_id}/anlz?points=200", timeout=30)
    if not isinstance(anlz, dict):
        anlz = {}
    grid = _dict_at(anlz, "beatgrid")
    waveform = _dict_at(anlz, "waveform")
    local = _dict_at(anlz, "local_waveform")
    beats = _list_at(grid, "beats")
    bpm = track.get("bpm") if _finite_number(track.get("bpm")) else bpm_lane.get("value")
    key = track.get("key") if isinstance(track.get("key"), str) and track.get("key") else key_lane.get("value")
    return {
        "bpm": bpm if _finite_number(bpm) else None,
        "key": key if isinstance(key, str) and key else None,
        "bpm_status": bpm_lane.get("status"), "bpm_reason": bpm_lane.get("reason"),
        "key_status": key_lane.get("status"), "key_reason": key_lane.get("reason"),
        "loudness_status": loud_lane.get("status"), "loudness_value": loud_lane.get("value"),
        "loudness_reason": loud_lane.get("reason"),
        "beats": beats, "beatgrid_status": grid.get("status"), "beatgrid_reason": grid.get("reason"),
        "waveform_status": waveform.get("status"), "waveform_reason": waveform.get("reason"),
        "preview_points": _preview_points(waveform), "local_bytes": _local_bytes(local),
        "local_status": local.get("status"), "local_reason": local.get("reason"),
        "local_retryable": local.get("retryable"),
        "needle": track_id, "log_lines": [],
    }


def _compact_observation(observed: dict[str, Any]) -> dict[str, Any]:
    beats = observed.get("beats") or []
    first = beats[0].get("t") if beats and isinstance(beats[0], dict) else None
    kept = {key: observed.get(key) for key in (
        "bpm", "key", "bpm_status", "bpm_reason", "key_status", "key_reason",
        "loudness_status", "loudness_value", "loudness_reason", "beatgrid_status",
        "beatgrid_reason", "waveform_status", "waveform_reason", "preview_points",
        "local_bytes", "local_status", "local_reason", "local_retryable")}
    kept["first_beat_s"] = first
    kept["beat_count"] = len(beats)
    return kept


def _subject_terminal(observed: dict[str, Any], subject: dict[str, Any], tolerance_s: float) -> bool:
    """Ready to judge only when every required lane is present. A failed lane keeps waiting for the others."""
    return not track_analysis_problems(subject["title"], observed, subject, tolerance_s)


def _negative_terminal(observed: dict[str, Any] | None) -> bool:
    if not observed:
        return False
    if corrupt_error_visible(observed):
        return True
    return bool(observed.get("bpm") is not None or observed.get("beats") or observed.get("key"))


def _staged_control_bytes(run: Run) -> tuple[bytes, str | None]:
    """The staged negative control's bytes, or a problem when they no longer match the verified digest."""
    title = run.fixture.negative_title
    try:
        payload = run.fixture.negative_file.read_bytes()
    except OSError as exc:
        return b"", f"analysis: negative: {title}: staged control unreadable: {exc}"
    digest = hashlib.sha256(payload).hexdigest()
    if digest != run.fixture.negative_sha256:
        return b"", (f"analysis: negative: {title}: staged control sha256 {digest[:12]} != verified "
                     f"{run.fixture.negative_sha256[:12]}: refusing to credit a control that changed")
    return payload, None


def _replace_truncated(run: Run, track: dict[str, Any]) -> str | None:
    """Point the imported carrier at the truncated mp3. Only inside this run's HOME.

    A symlink whose lexical path is inside HOME can resolve outside it.
    write_bytes follows that link, so refuse a symlink and any resolved path
    that is not under the run root, and open the target with O_NOFOLLOW.
    """
    raw = track.get("file_path")
    title = run.fixture.negative_title
    if not isinstance(raw, str) or not raw:
        return f"analysis: negative: {title}: track has no file_path ({raw!r})"
    dest = Path(raw)
    if dest.is_symlink():
        return f"analysis: negative: {title}: file_path {dest} is a symlink"
    try:
        resolved = dest.resolve(strict=True)
    except OSError as exc:
        return f"analysis: negative: {title}: could not resolve {dest}: {exc}"
    home = run.home.resolve()
    if home != resolved and home not in resolved.parents:
        return (f"analysis: negative: {title}: file_path {dest} resolves outside the isolated HOME "
                f"({resolved})")
    payload, problem = _staged_control_bytes(run)
    if problem is not None:
        return problem
    flags = os.O_WRONLY | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(resolved, flags)
    except OSError as exc:
        return f"analysis: negative: {title}: could not replace {dest.name}: {exc}"
    try:
        _write_fd_all(fd, payload)
    except OSError as exc:
        os.close(fd)
        return f"analysis: negative: {title}: could not replace {dest.name}: {exc}"
    os.close(fd)
    return None


def _refresh_view(engine: Engine) -> tuple[Any, Any, list[str]]:
    _code, body, _headers = engine.call("GET", "/api/v1/ingest/refresh/status", timeout=15)
    if not isinstance(body, dict):
        return None, None, []
    tail = _list_at(body, "log_tail")
    return body.get("phase"), body.get("error"), [str(line) for line in tail]


def analysis_drive_problems(index_status: Any, run_status: Any, bumps: dict[str, Any]) -> list[str]:
    """The HTTP that drives analysis. A stored result does not excuse a failed call.

    GET /tracks/index is 200, POST /analysis-queue/run is 202, and every
    POST /ahead-analysis/bump/{id} is 200. 503 means the drain is not armed.
    """
    problems: list[str] = []
    if index_status != TRACKS_INDEX_OK:
        problems.append(
            f"analysis: http: GET /tracks/index -> {index_status}, expected {TRACKS_INDEX_OK}")
    if run_status != ANALYSIS_QUEUE_RUN_OK:
        problems.append(
            f"analysis: http: POST /analysis-queue/run -> {run_status}, expected {ANALYSIS_QUEUE_RUN_OK}")
    if not bumps:
        problems.append("analysis: http: no POST /ahead-analysis/bump was sent")
    else:
        bad = {title: code for title, code in bumps.items() if code != AHEAD_BUMP_OK}
        if bad:
            shown = ", ".join(f"{title}={code}" for title, code in sorted(bad.items()))
            problems.append(
                f"analysis: http: POST /ahead-analysis/bump expected {AHEAD_BUMP_OK}, got {shown}")
    return problems


def _analysis_import_problems(run: Run, check: Check) -> list[str]:
    """Record the import source and return why it is not a rekordbox-free folder import."""
    masters = _rekordbox_masters(run.home)
    job = _import_job(run)
    payload = _dict_at(job, "payload")
    mode = payload.get("mode")
    roots = payload.get("roots") or payload.get("folders") or []
    library = str(run.home / "fixture-library")
    folder_import = mode == "folder" and any(str(Path(root)) == library for root in roots)
    check.numbers.update({"rekordbox_master_db": masters, "import_mode": mode, "import_roots": list(roots),
                          "octave_policy": "not accepted; see fixture.json analysis.octave_policy",
                          "relative_key_policy": "not accepted; see fixture.json analysis.relative_key_policy"})
    problems: list[str] = []
    if masters:
        problems.append(f"analysis: import: rekordbox master.db reachable at {masters}")
    if not folder_import:
        problems.append(
            f"analysis: import: source mode {mode!r} roots {list(roots)}, expected a folder import of {library}")
    return problems


def _replace_negative_for_analysis(run: Run, engine: Engine, check: Check, negative_id: str | None) -> list[str]:
    """Swap the negative control's bytes for the truncated file before the drain starts."""
    if not negative_id:
        return [f"analysis: negative: {run.fixture.negative_title}: not in the library after import"]
    _code, carrier, _headers = engine.call("GET", f"/api/v1/tracks/{negative_id}", timeout=30)
    replaced = _replace_truncated(run, carrier if isinstance(carrier, dict) else {})
    if replaced:
        return [replaced]
    check.numbers["negative_replaced"] = carrier.get("file_path") if isinstance(carrier, dict) else True
    return []


def _drive_analysis_http(run: Run, engine: Engine, check: Check) -> tuple[int, int, dict[str, int]]:
    """Serve the index, run the queue and bump every track; return each status."""
    # Grace ends when the library index is served. Do that after the bytes
    # are already the truncated file, so the drain never measures the carrier.
    index_code, _body, _headers = engine.call("GET", "/api/v1/tracks/index", timeout=60)
    run_code, run_body, _headers = engine.call("POST", "/api/v1/analysis-queue/run", timeout=30)
    check.numbers["tracks_index_status"] = index_code
    check.numbers["analysis_queue_run"] = {"status": run_code, "body": str(run_body)[:400]}
    bumps: dict[str, int] = {}
    for title, stable_id in run.ids_by_title.items():
        code, _body, _headers = engine.call("POST", f"/api/v1/ahead-analysis/bump/{stable_id}", timeout=15)
        bumps[title] = code
    check.numbers["bumps"] = bumps
    return index_code, run_code, bumps


def _analysis_settled(run: Run, observations: dict[str, dict[str, Any]], negative_id: str | None) -> bool:
    """True once every subject and the negative control reached a terminal state."""
    tolerance = run.fixture.downbeat_tolerance_s
    for subject in run.fixture.analysis_subjects:
        observed = observations.get(subject["title"])
        if observed is None or not _subject_terminal(observed, subject, tolerance):
            return False
    return not negative_id or _negative_terminal(observations.get(run.fixture.negative_title))


def _note_machine_load(run: Run) -> None:
    try:
        run.load_samples.append(machine_load_sample())
    except (Unmeasurable, OSError) as exc:
        run.load_unmeasured = str(exc)


def _poll_analysis(run: Run, engine: Engine,
                   negative_id: str | None) -> tuple[dict[str, dict[str, Any]], float, bool]:
    """Observe the subjects and the negative control until settled or the hard deadline.

    Machine load is sampled at the start and every LOAD_SAMPLE_EVERY_S.
    """
    started = time.monotonic()
    deadline = started + ANALYSIS_HARD_DEADLINE_S
    observations: dict[str, dict[str, Any]] = {}
    next_load = started
    settled = False
    while True:
        if time.monotonic() >= next_load:
            _note_machine_load(run)
            next_load = time.monotonic() + LOAD_SAMPLE_EVERY_S
        _phase, _error, logs = _refresh_view(engine)
        wanted = [(subject["title"], run.ids_by_title.get(subject["title"]))
                  for subject in run.fixture.analysis_subjects]
        if negative_id:
            wanted.append((run.fixture.negative_title, negative_id))
        for title, stable_id in wanted:
            if not stable_id:
                continue
            observed = _observe_track(engine, stable_id)
            observed["log_lines"] = [line for line in logs if stable_id in line][:8]
            observations[title] = observed
        settled = _analysis_settled(run, observations, negative_id)
        if settled or time.monotonic() >= deadline:
            break
        time.sleep(3)
    _note_machine_load(run)
    return observations, round(time.monotonic() - started, 1), settled


def _has_analysis_result(observed: dict[str, Any] | None) -> bool:
    observed = observed or {}
    return bool(observed.get("bpm") or observed.get("beats") or observed.get("key"))


def _analysis_observation_problems(run: Run, observations: dict[str, dict[str, Any]], phase: Any,
                                   error: Any, negative_id: str | None) -> list[str]:
    """Judge the observed tracks against the fixture's known answers."""
    subjects = run.fixture.analysis_subjects
    problems: list[str] = []
    missing = [subject["title"] for subject in subjects
               if not _has_analysis_result(observations.get(subject["title"]))]
    if len(missing) == len(subjects):
        blocked = analysis_blocked_problem(run.fixture.negative_title, missing, phase, error)
        if blocked:
            problems.append(blocked)
    for subject in subjects:
        title = subject["title"]
        if title not in run.ids_by_title:
            problems.append(f"analysis: bpm: {title}: not in the library after import")
            continue
        problems.extend(track_analysis_problems(title, observations.get(title) or {}, subject,
                                                run.fixture.downbeat_tolerance_s))
    if negative_id:
        found = corrupt_observation_problem(
            run.fixture.negative_title, observations.get(run.fixture.negative_title) or {})
        if found:
            problems.append(found)
    return problems


def check_analysis(run: Run) -> Check:
    """Known-answer analysis over the app's own HTTP, after a folder import with no rekordbox.

    POST /analysis-queue/run (202) is the setup wizard's analyze action.
    POST /ahead-analysis/bump (200) is what opening a track does to the installed
    app's own-lane drain (loudness, waveform, beatgrid, key). GET /tracks/index
    (200) ends that drain's startup grace, which is what opening the library does.
    Another status fails the check, and a stored result cannot clear it.
    The refresh job's phase is recorded and is never the verdict.
    """
    check = Check("analysis")
    engine = run.engine
    assert engine is not None
    problems = _analysis_import_problems(run, check)
    negative_id = run.ids_by_title.get(run.fixture.negative_title)
    problems.extend(_replace_negative_for_analysis(run, engine, check, negative_id))
    drive = analysis_drive_problems(*_drive_analysis_http(run, engine, check))
    if drive:
        problems.extend(drive)
        check.evidence.append(
            "analysis HTTP did not return its success status; stored results are not accepted")
        check.defects += problems
        return check.set(FAIL, "; ".join(problems))
    observations, elapsed, settled = _poll_analysis(run, engine, negative_id)
    run.analysis_elapsed_s, run.analysis_settled = elapsed, settled
    phase, error, _logs = _refresh_view(engine)
    subjects_seen = {t: o for t, o in observations.items() if t != run.fixture.negative_title}
    dead_lanes = lanes_without_any_record(subjects_seen)
    if dead_lanes:
        problems.append(f"analysis: lane(s) {dead_lanes} wrote no record for any track in {elapsed}s "
                        f"(hard deadline {ANALYSIS_HARD_DEADLINE_S}s): never started, not slow")
    check.numbers.update({"analysis_seconds": elapsed, "analysis_budget_s": ANALYSIS_BUDGET_S,
                          "analysis_hard_deadline_s": ANALYSIS_HARD_DEADLINE_S, "settled": settled,
                          "lanes_without_any_record": dead_lanes,
                          "refresh_phase": phase, "refresh_error": error,
                          "tracks": {title: _compact_observation(obs) for title, obs in observations.items()}})
    if elapsed > ANALYSIS_BUDGET_S:
        check.numbers["analysis_budget_exceeded"] = True
        check.evidence.append(
            f"analysis exceeded budget: {elapsed}s > {ANALYSIS_BUDGET_S}s"
        )
    check.evidence.append(f"refresh phase {phase} is recorded and is not a pass; error={str(error)[:200]}")
    problems.extend(_analysis_observation_problems(run, observations, phase, error, negative_id))
    if problems:
        check.defects += problems
        return check.set(FAIL, "; ".join(problems))
    summary = ", ".join(
        f"{subject['title']} bpm {observations[subject['title']].get('bpm')} "
        f"key {observations[subject['title']].get('key')}"
        for subject in run.fixture.analysis_subjects
    )
    return check.set(PASS, f"analyzed in {elapsed}s (budget {ANALYSIS_BUDGET_S}s); {summary}")


def check_analysis_speed(run: Run) -> Check:
    """The analysis budget, reported apart from correctness, with the machine's load beside it."""
    check = Check("analysis_speed")
    if run.analysis_elapsed_s is None:
        return check.set(UNKNOWN, "analysis did not run")
    reasons = machine_load_reasons(run.load_samples)
    check.numbers.update({"analysis_seconds": run.analysis_elapsed_s, "settled": run.analysis_settled,
                          "budget_s": ANALYSIS_BUDGET_S, "load_samples": run.load_samples,
                          "load_reasons": reasons, "load_unmeasured": run.load_unmeasured,
                          "thresholds": {"load_per_core": LOAD_PER_CORE_SLOW, "swap_used": SWAP_USED_SLOW,
                                         "memory_free_percent": MEMORY_FREE_SLOW_PERCENT}})
    verdict, summary = analysis_speed_verdict(run.analysis_elapsed_s, run.analysis_settled, ANALYSIS_BUDGET_S,
                                              reasons, measured=bool(run.load_samples))
    return check.set(verdict, summary)


def _restore_negative_carrier_for_analysis(run: Run, analysis: Check) -> None:
    """Put the verified carrier back after pending-scope stems judged the truncation."""
    replaced_path = analysis.numbers.get("negative_replaced")
    if not isinstance(replaced_path, str) or not replaced_path:
        return
    restore_problem = _restore_negative_carrier(run, replaced_path)
    if restore_problem:
        analysis.defects.append(restore_problem)
        if analysis.verdict == PASS:
            analysis.set(FAIL, restore_problem)
        else:
            analysis.summary = f"{analysis.summary}; {restore_problem}"
        return
    analysis.numbers["negative_restored"] = replaced_path


def check_clean_quit(run: Run) -> Check:
    check = Check("clean_quit")
    engine = run.engine
    assert engine is not None
    bundle_marker = str(run.shell.app) + "/Contents/"
    home_marker = str(run.home)

    def survivors() -> list[Proc]:
        procs = _ps()
        marked = [p for p in procs if bundle_marker in p.command or home_marker in p.command]
        seen = {p.pid for p in marked}
        return marked + [p for p in _owned_renderers_alive(run, procs) if p.pid not in seen]

    # Renderers run from a system path under launchd: neither marker sees them,
    # so they are recorded by ownership while the app that owns them is alive.
    _note_owned_renderers(run)
    check.numbers["owned_renderers_before_quit"] = len(run.owned_renderers)
    if not run.owned_renderers:
        return check.set(UNKNOWN, "orphan probe sees no renderer owned by this launch before quit: it cannot see "
                                  "the app's renderers, so an empty result after would mean nothing")
    before = survivors()
    check.numbers["processes_before_quit"] = len(before)
    if len(before) - len(_owned_renderers_alive(run, before)) < 2:
        return check.set(UNKNOWN, f"orphan probe sees {len(before)} app processes before quit: it cannot see "
                                  "the app, so an empty result after would mean nothing")
    failure = exercise_sigkill_quit_control(run, check, survivors=survivors)
    if failure:
        return check.set(FAIL, failure)
    t0 = time.monotonic()
    code, body, _ = engine.call("POST", "/api/v1/lifecycle/quit", {"force": True})
    if code != 200:
        return check.set(FAIL, f"lifecycle quit -> {code}: {str(body)[:200]}")
    _poll(lambda: not survivors(), 40, 0.2)
    quit_s = round(time.monotonic() - t0, 2)
    left = survivors()
    port_open = _port_listening(engine.port)
    findings = run.shell.quit_log_findings(run.home)
    exit_ms = findings["engine_exit_ms_after_sigterm"]
    check.numbers.update({"quit_seconds": quit_s, "quit_max_s": QUIT_TOTAL_MAX_S,
                          "engine_exit_ms_after_sigterm": exit_ms[-1] if exit_ms else None,
                          "engine_exit_max_ms": ENGINE_SIGTERM_EXIT_MAX_MS,
                          "survivors": [f"{p.pid} {p.command[:160]}" for p in left],
                          "port_listening_after": port_open,
                          "sigkill_control_exercised": run.quit_sigkill_control_exercised})
    check.evidence += findings["shutdown_lines"]
    problems = quit_problems(quit_s, len(left), exit_ms, findings["sigkill_lines"], port_open)
    if problems is None:
        return check.set(UNKNOWN, "shell logged no 'exited Nms after SIGTERM' line: engine exit time unmeasured")
    if problems:
        check.defects += problems
        return check.set(FAIL, "; ".join(problems))
    return check.set(PASS, f"quit in {quit_s}s, engine exited {exit_ms[-1]} ms after SIGTERM, 0 survivors, port released")


def _port_listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _preflight_fixture_library_tree(src: Path, record: FixtureRecord | None = None) -> None:
    """Refuse when any library file cannot be read (extras ditto might skip still fail closed)."""
    for path in sorted(src.rglob("*")):
        if path.is_file():
            # Mode 000 is unreadable even when the owner could still open it as root; refuse
            # before copy so the result carries the load-time fixture record (OPS-56).
            if (path.stat().st_mode & 0o444) == 0:
                raise Refused(f"fixture staging failed: {path}: [Errno 13] Permission denied", record)
            if not os.access(path, os.R_OK):
                raise Refused(f"fixture staging failed: {path}: [Errno 13] Permission denied", record)
            try:
                path.read_bytes()
            except OSError as exc:
                raise Refused(f"fixture staging failed: {path}: {exc}", record) from exc


def _stage_fixture_library(src: Path, dest: Path, record: FixtureRecord | None = None) -> None:
    """Copy the fixture library. A copy failure is a REFUSED result, not a crash."""
    _preflight_fixture_library_tree(src, record)
    if sys.platform == "darwin":
        try:
            subprocess.run(["/usr/bin/ditto", str(src), str(dest)], check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "").strip()
            message = f"fixture staging failed (ditto exit {exc.returncode})"
            if detail:
                message = f"{message}: {detail[:400]}"
            raise Refused(message, record) from exc
        except OSError as exc:
            raise Refused(f"fixture staging failed: /usr/bin/ditto: {exc}", record) from exc
        return
    try:
        shutil.copytree(src, dest, dirs_exist_ok=False)
    except OSError as exc:
        raise Refused(f"fixture staging failed: {exc}", record) from exc


def verify_staged_library(staged_library: Path, fixture: Fixture) -> None:
    """Refuse when the staged copy is not the verified fixture tracks.

    Call this after ditto and before the identity sidecar is written. The
    recorded digest then describes the bytes the run would import.
    """
    content = hashlib.sha256()
    for track in fixture.tracks:
        rel = Path(track["file"])
        if rel.parts and rel.parts[0] == "library":
            rel = Path(*rel.parts[1:])
        if rel.is_absolute() or ".." in rel.parts:
            raise Refused(f"staged fixture path {track['file']!r} escapes the library", fixture.record())
        path = staged_library / rel
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise Refused(f"staged fixture {path} unreadable: {exc}", fixture.record()) from exc
        digest = hashlib.sha256(data).hexdigest()
        if digest != track["sha256"]:
            raise Refused(
                f"staged fixture {rel} sha256 {digest[:12]} != verified {str(track['sha256'])[:12]}",
                fixture.record(),
            )
        content.update(data)
    try:
        negative = fixture.negative_file.read_bytes()
    except OSError as exc:
        raise Refused(f"staged negative control {fixture.negative_file} unreadable: {exc}", fixture.record()) from exc
    if hashlib.sha256(negative).hexdigest() != fixture.negative_sha256:
        raise Refused("staged negative control sha256 != verified load", fixture.record())
    content.update(negative)
    if content.hexdigest() != fixture.content_sha256:
        raise Refused("staged fixture content sha256 != verified load", fixture.record())


def stage_negative_control(fixture: Fixture, home: Path) -> Fixture:
    """Copy the negative control into HOME, reverify it, and return a fixture that names only the copy.

    Fixture.load verified the source once. The run is long, so analysis must not
    reopen the source: a swap there would be consumed under the old identity.
    """
    dest_dir = home / "fixture-negative"
    dest = dest_dir / fixture.negative_file.name
    try:
        data = fixture.negative_file.read_bytes()
        dest_dir.mkdir(parents=True, exist_ok=False)
        dest.write_bytes(data)
        staged = dest.read_bytes()
    except OSError as exc:
        raise Refused(f"negative control staging failed: {exc}", fixture.record()) from exc
    digest = hashlib.sha256(staged).hexdigest()
    if digest != fixture.negative_sha256:
        raise Refused(f"staged negative control sha256 {digest[:12]} != verified "
                      f"{fixture.negative_sha256[:12]}", fixture.record())
    return replace(fixture, negative_file=dest)


def bind_staged_fixture_identity(staged_library: Path, record: FixtureRecord) -> FixtureRecord:
    """Write the load-time identity onto the staged library and return that file.

    Callers use the returned record. They do not hash the original fixture directory again.
    """
    path = staged_library / STAGED_FIXTURE_IDENTITY
    try:
        path.write_text(json.dumps(record.as_dict()) + "\n", encoding="utf-8", newline="\n")
    except OSError as exc:
        raise Refused(f"staged fixture identity {path} could not be written: {exc}", record) from exc
    return read_staged_fixture_identity(staged_library, record)


def read_staged_fixture_identity(staged_library: Path, record: FixtureRecord | None = None) -> FixtureRecord:
    path = staged_library / STAGED_FIXTURE_IDENTITY
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise Refused(f"staged fixture identity {path} unreadable: {exc}", record) from exc
    if not isinstance(data, dict):
        raise Refused(f"staged fixture identity {path} must be a JSON object", record)
    schema, manifest, content = data.get("schema"), data.get("manifest_sha256"), data.get("content_sha256")
    if not all(isinstance(value, str) and value for value in (schema, manifest, content)):
        raise Refused(f"staged fixture identity {path} is incomplete", record)
    return FixtureRecord(schema, manifest, content)


def _capture_fixture_record(root: Path) -> FixtureRecord:
    """One read for a refusal that happened before Fixture.load. Not a second hash."""
    try:
        return Fixture.load(root).record()
    except Refused as exc:
        return exc.fixture_record if exc.fixture_record is not None else FixtureRecord()


# ----- orchestration ----------------------------------------------------------------
def _boot(run: Run, *, stale_engine_pid: int | None = None, app_args: tuple[str, ...] = ()) -> str | None:
    """Launch and wait for a healthy engine in the isolated data dir. None = ok.

    On a relaunch the last quit's lock file is still there: its port is read
    only once the lock names a new engine pid.
    """
    try:
        refuse_unisolated_launch(run.shell, run.home, run.env, run.account_home)
    except Refused as exc:
        raise Refused(str(exc), run.fixture.record()) from exc
    run.pids_before_launch = {p.pid for p in _ps()}
    run.launched_at = time.monotonic()
    run.shell.launch(run.env, app_args) if app_args else run.shell.launch(run.env)
    def fresh_port() -> int | None:
        if stale_engine_pid is not None and run.shell.engine_pid(run.home) in (stale_engine_pid, None):
            return None
        return run.shell.engine_port(run.home)

    port = _poll(fresh_port, BOOT_TIMEOUT_S)
    if port is None:
        return f"no .engine.lock in {run.shell.data_dir(run.home)} within {BOOT_TIMEOUT_S}s"
    engine = run.engine = Engine(port)
    healthy = _poll(lambda: engine.call("GET", "/api/v1/health", timeout=5)[0] == 200, BOOT_TIMEOUT_S)
    if not healthy:
        return f"engine on port {port} never answered /api/v1/health 200"
    shells = [p for p in _ps() if p.command.startswith(str(run.shell.executable)) and p.pid not in run.pids_before_launch]
    if len(shells) != 1:
        return f"expected 1 new shell process, found {len(shells)}"
    run.shell_pid = shells[0].pid
    _capture_owned_renderers(run)
    return None


def run_acceptance(args: argparse.Namespace) -> tuple[dict[str, Any], int, FixtureRecord]:
    source = Path(args.fixture).resolve()
    seeded: list[RealStoreSentinel] = []
    try:
        with _refused_with(FixtureRecord(), prefer_own=True):
            return _begin_acceptance(args, source, seeded)
    finally:
        for sentinel in seeded:
            _remove_real_store_sentinel(sentinel)


def _fresh_home(home: Path, captured: FixtureRecord) -> Path:
    """Create the run's isolated HOME, or refuse with the captured record."""
    if home.exists():
        raise Refused(f"{home} already exists: every run needs a fresh HOME", captured)
    try:
        home.mkdir(parents=True)
    except OSError as exc:
        raise Refused(f"could not create the isolated HOME {home}: {exc}", captured) from exc
    return home


@contextlib.contextmanager
def _refused_with(captured: FixtureRecord, *, prefer_own: bool = False) -> Iterator[None]:
    """Re-raise a Refused carrying a fixture record, chained to the original.

    The record is ``captured`` unless ``prefer_own`` is set and the refusal
    already names its own record.
    """
    try:
        yield
    except Refused as exc:
        own = exc.fixture_record if prefer_own else None
        raise Refused(str(exc), own if own is not None else captured) from exc


def _begin_acceptance(
    args: argparse.Namespace, source: Path, seeded: list[RealStoreSentinel] | None = None,
) -> tuple[dict[str, Any], int, FixtureRecord]:
    app = Path(args.app).resolve()
    fixture = Fixture.load(source)
    captured = fixture.record()
    with _refused_with(captured):
        host = _host_name()
    if host_refused(host):
        raise Refused(f"host {host!r} is silver: the acceptance never runs there (the maintainer's live store)", captured)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    root = Path(args.run_root).resolve() if args.run_root else ACCEPTANCE_ROOT / stamp
    home = root / "home"
    if not (app / "Contents" / "Info.plist").is_file():
        raise Refused(f"{app} is not an app bundle", captured)
    with _refused_with(captured):
        shell = Shell.detect(app)
    env = shell.launch_env(home)
    account_home = _account_home()
    with _refused_with(captured):
        refuse_unisolated_launch(shell, home, env, account_home)
    state_dir = shell.data_dir(Path.home()) / "state"
    real_store_sentinel_seeded = False
    try:
        if _store_file_record(state_dir / "state.db") is None:
            sentinel = _seed_real_store_sentinel(state_dir)
            if sentinel is not None:
                real_store_sentinel_seeded = True
                if seeded is not None:
                    seeded.append(sentinel)
        real_before = _real_store_stat(shell)
    except StoreUnreadable as err:
        raise Refused(f"real store could not be read before launch: {err}", captured) from err
    home = _fresh_home(home, captured)
    staged = home / "fixture-library"
    with _refused_with(captured, prefer_own=True):
        _stage_fixture_library(fixture.root / "library", staged, captured)
    with _refused_with(captured):
        running = _running_same_identifier(shell)
    if running:
        raise Refused(f"another {shell.identifier} instance is running ({'; '.join(running)}); "
                      "the single-instance plugin would swallow the launch. Quit it first.", captured)

    with _refused_with(captured, prefer_own=True):
        fixture = stage_negative_control(fixture, home)
        verify_staged_library(staged, fixture)
        captured = bind_staged_fixture_identity(staged, captured)
    run = Run(shell=shell, fixture=fixture, home=home, env=env, account_home=account_home,
              expect_sha=args.expect_sha, stems_timeout_s=args.stems_timeout, lyrics_timeout_s=args.lyrics_timeout,
              real_store_sentinel_seeded=real_store_sentinel_seeded)
    with _refused_with(captured):
        identity = shell.manifest_identity()
    result: dict[str, Any] = {"schema": SCHEMA, "started_at": _now(), "host": host, "app": str(app),
                              "identifier": shell.identifier, "shell": type(shell).__name__,
                              "run_root": str(root), "identity": identity, "checks": []}
    checks: list[Check] = []
    try:
        finished, code = _launch_and_check(run, result, checks, real_before)
    except Exception as exc:  # the app must never outlive the harness
        if isinstance(exc, Refused) and not run.launched_at:
            record = exc.fixture_record if exc.fixture_record is not None else captured
            raise Refused(str(exc), record) from exc
        checks.append(Check("harness").set(UNKNOWN, f"harness error {type(exc).__name__}: {exc}"))
        finished, code = _finish(result, checks, run, real_before)
    return finished, code, captured


def _launch_and_check(run: Run, result: dict[str, Any], checks: list[Check],
                      real_before: dict[str, str | None]) -> tuple[dict[str, Any], int]:
    shell, home = run.shell, run.home
    gatekeeper = check_gatekeeper_first_launch(shell.app)
    checks.append(gatekeeper)
    if gatekeeper.verdict != PASS:
        _log(f"gatekeeper is {gatekeeper.verdict}: not launching an app a person could not open")
        return _finish(result, checks, run, real_before)
    run.bundle_seal_before = bundle_seal_ok(shell.app)[0]
    run.bundle_before = bundle_file_list(shell.app)
    isolation = Check("isolation")
    checks.append(isolation)
    _log(f"launching {shell.app} with HOME={home}")
    boot_error = _boot(run)
    if boot_error:
        isolation.set(UNKNOWN, f"app did not boot: {boot_error}")
        return _finish(result, checks, run, real_before)
    assert run.engine is not None
    status = run.engine.get("/api/v1/setup/status")
    reported = Path(status.get("data_dir", ""))
    isolation.numbers = {"reported_data_dir": str(reported), "expected_data_dir": str(shell.data_dir(home)),
                         "boot_seconds": round(time.monotonic() - run.launched_at, 1)}
    run_data_dir = shell.data_dir(home)
    run_uuid = webkit_data_store_uuid(run_data_dir)
    webkit_store_dir = Path.home() / "Library" / "WebKit" / shell.identifier / "WebsiteData" / run_uuid
    isolation.numbers["webkit_data_store_uuid"] = run_uuid
    isolation.numbers["webkit_store_dir"] = str(webkit_store_dir)
    isolation.numbers["webkit_store_created"] = webkit_store_dir.is_dir()
    if reported != shell.data_dir(home):
        isolation.set(FAIL, f"engine data_dir {reported} is NOT the isolated {shell.data_dir(home)}: stopping before any write")
        _quit_quietly(run)
        return _finish(result, checks, run, real_before)
    isolation.set(PASS, f"engine data_dir is the isolated run dir (boot {isolation.numbers['boot_seconds']}s)")
    try:
        run.memory_boot = _memory_sample(run)
    except Unmeasurable as exc:
        run.memory_boot = {"error": str(exc)}
    stems_check = Check("stems_lyrics")
    checks.extend(_guarded(fn, run) for fn in (check_manifest_sha, check_first_run_import))
    first_run_import = checks[-1]
    if first_run_import.verdict != PASS:
        # OPS-9957: a FAIL or UNKNOWN import means the isolated library is
        # contaminated or unproven, so every later verdict would be untrusted.
        # Stop here, as the isolation branch does; the later checks are absent.
        _log(f"first_run_import is {first_run_import.verdict}: quitting before analysis, stems and playback")
        _quit_quietly(run)
        return _finish(result, checks, run, real_before)
    # Analysis before stems: the negative control replaces one track's bytes,
    # and that has to happen before a drain measures the intact carrier.
    # The stems job is scope=pending, so the truncated file is in it and the
    # local worker must fail the job. The other tracks still need bundles.
    # clean_quit stays last.
    analysis_check = _guarded(check_analysis, run)
    checks.append(analysis_check)
    checks.append(_guarded(check_analysis_speed, run))
    checks.extend(_guarded(fn, run) for fn in (check_deck_load, check_audio_plays))
    # Memory before stems start (PERF-17246): a running separation's job workers
    # (1.17 GB of torch in the alpha.3 run) are not deck memory, and were most
    # of what this check used to measure.
    checks.append(_guarded(check_memory_after_boot, run, "memory"))
    stems_deadline = time.monotonic() + max(run.stems_timeout_s, run.lyrics_timeout_s)
    _guarded_call(start_stems_lyrics, run, stems_check)
    checks.append(_guarded(lambda r: check_stems_lyrics(r, stems_check, stems_deadline), run, "stems_lyrics"))
    _restore_negative_carrier_for_analysis(run, analysis_check)
    checks.append(_guarded(check_clean_quit, run))
    checks.append(_guarded(check_bundle_unchanged, run))
    checks.append(_guarded(check_restore_after_quit, run))
    checks.append(_guarded(check_ax_named_controls, run))
    return _finish(result, checks, run, real_before)


def _guarded(fn: Callable[[Run], Check], run: Run, check_id: str | None = None) -> Check:
    name = check_id or fn.__name__.replace("check_", "")
    _log(f"check {name} ...")
    try:
        check = fn(run)
    except Unmeasurable as exc:
        check = Check(name).set(UNKNOWN, f"unmeasurable: {exc}")
    except Exception as exc:  # a crashed instrument is UNKNOWN, never a pass
        check = Check(name).set(UNKNOWN, f"instrument error {type(exc).__name__}: {exc}")
    _log(f"check {name}: {check.verdict} - {check.summary}")
    return check


def _guarded_call(fn: Callable[[Run, Check], None], run: Run, check: Check) -> None:
    """Record a start exception where check_stems_lyrics cannot ignore it.

    Evidence alone is not a verdict. start_error is, and the later check
    fails when it is set even if a per-track bundle exists.
    """
    try:
        fn(run, check)
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        check.evidence.append(f"enqueue failed: {message}")
        check.numbers["start_error"] = message


def _quit_quietly(run: Run) -> None:
    if run.engine is not None:
        run.engine.call("POST", "/api/v1/lifecycle/quit", {"force": True}, timeout=10)



def _unchanged_store_summary(before: dict[str, str | None], sentinel_seeded: bool) -> str:
    """Name what an unchanged real-store digest actually covered."""
    has_webkit = any(name.startswith("webkit.") for name in before)
    if sentinel_seeded and not has_webkit:
        return "acceptance state.db sentinel and WAL sidecars unchanged"
    if has_webkit and before.get("state.db"):
        return "real state.db, WAL sidecars, and WebKit Default plus real-store UUID unchanged"
    if has_webkit:
        return "WebKit Default plus real-store UUID unchanged"
    return "real state.db and its WAL sidecars unchanged"


def judge_real_store(
    before: dict[str, str | None] | None,
    before_problem: str | None,
    after: dict[str, str | None] | None,
    after_problem: str | None,
    *,
    sentinel_seeded: bool = False,
) -> Check:
    """PASS when a guardable store's digests match; UNKNOWN when nothing to protect.

    A read error is FAIL and names the file. Absent state.db before and after,
    with no acceptance sentinel, is UNKNOWN: it does not prove an existing store
    survived.
    """
    guard = Check("real_store_untouched")
    guard.numbers = {
        "before": before,
        "after": after,
        "before_problem": before_problem,
        "after_problem": after_problem,
        "sentinel_seeded": sentinel_seeded,
    }
    problems = [item for item in (before_problem, after_problem) if item]
    if problems:
        return guard.set(FAIL, "real store could not be read: " + "; ".join(problems))
    if before is None or after is None:
        return guard.set(FAIL, "real store could not be read: digest missing")
    guardable = before.get("state.db") is not None or sentinel_seeded
    if not guardable:
        return guard.set(
            UNKNOWN,
            "no real state.db on this host to protect (acceptance sentinel not written)",
        )
    if before == after:
        return guard.set(PASS, _unchanged_store_summary(before, sentinel_seeded))
    changed = [name for name in after if before.get(name) != after[name]]
    return guard.set(FAIL, f"the real app data dir CHANGED during the run: {changed}")


def _finish(result: dict[str, Any], checks: list[Check], run: Run,
            real_before: dict[str, str | None]) -> tuple[dict[str, Any], int]:
    leftover = _cleanup(run)
    if leftover:
        checks.append(Check("harness_cleanup").set(FAIL, leftover))
    try:
        real_after = _real_store_stat(run.shell)
        after_problem = None
    except StoreUnreadable as exc:
        real_after = None
        after_problem = str(exc)
    guard = judge_real_store(
        real_before,
        None,
        real_after,
        after_problem,
        sentinel_seeded=run.real_store_sentinel_seeded,
    )
    checks.append(guard)
    result["checks"] = [asdict(c) for c in checks]
    result["finished_at"] = _now()
    failed = failed_check_ids(checks)
    result["overall"] = PASS if not failed else FAIL
    result["failed_checks"] = failed
    result["slow_checks"] = slow_check_ids(checks)
    result["defects"] = [f"{c.id}: {d}" for c in checks for d in c.defects]
    return result, 0 if not failed else 1


def _run_processes(run: Run) -> list[Proc]:
    shell_exe = str(run.shell.executable)
    procs = _ps()
    marked = [p for p in procs if p.pid not in run.pids_before_launch
              and (p.command.startswith(shell_exe) or str(run.home) in p.command)]
    seen = {p.pid for p in marked}
    return marked + [p for p in _owned_renderers_alive(run, procs) if p.pid not in seen]


def _cleanup(run: Run) -> str | None:
    """Leave nothing running. Returns a note when it had to signal anything."""
    if not run.launched_at:
        return None
    ownership_note: str | None = None
    shell_alive = False
    if run.shell_pid is not None:
        try:
            shell_alive = _pid_alive(run.shell_pid)
        except Unmeasurable as exc:
            ownership_note = f"shell liveness unmeasurable: {exc}"
            _log(f"cleanup: {ownership_note}")
    if run.shell_pid is not None and shell_alive:
        # The app is still up (a run that stopped before clean_quit): record its
        # renderers now, while ownership can still be read. When it cannot,
        # harness_cleanup FAILs and the shell is still signalled by its markers.
        try:
            _note_owned_renderers(run)
        except Unmeasurable as exc:
            # WebKit renderers are launchd children on a system path: without
            # ownership the sweep below cannot see them, so the run must say so.
            ownership_note = (
                "renderer ownership unmeasurable while the shell was alive, "
                f"renderers not swept: {exc}"
            )
            _log(f"cleanup: {ownership_note}")
    elif run.ownership_unmeasured and not run.owned_renderers:
        # The shell is gone and no capture ever read ownership: its renderers may survive unseen.
        ownership_note = f"renderer ownership was never measured, renderers not swept: {run.ownership_unmeasured}"
        _log(f"cleanup: {ownership_note}")
    swept = _sweep(run)
    if ownership_note and swept:
        return f"{ownership_note}; {swept}"
    return ownership_note or swept


def _sweep(run: Run) -> str | None:
    """Quit, then SIGTERM, whatever _run_processes still finds. Returns a note when it had to signal anything."""
    if not _run_processes(run):
        return None
    port = run.shell.engine_port(run.home)
    if port is not None:
        Engine(port).call("POST", "/api/v1/lifecycle/quit", {"force": True}, timeout=10)
        if _poll(lambda: not _run_processes(run), 40, 0.5):
            return None
    left = _run_processes(run)
    for proc in left:
        with contextlib.suppress(OSError):
            os.kill(proc.pid, 15)
    _poll(lambda: not _run_processes(run), CLEANUP_SIGTERM_WAIT_S, 0.5)
    survivors = _run_processes(run)
    note = f"harness had to SIGTERM {len(left)} leftover process(es) after the run: " + \
        "; ".join(f"{p.pid} {p.command[:100]}" for p in left)
    if survivors:
        note += (f"; {len(survivors)} STILL ALIVE {CLEANUP_SIGTERM_WAIT_S}s later (left for a human, never SIGKILLed): "
                 + "; ".join(f"{p.pid} {p.command[:100]}" for p in survivors))
    return note


def _pid_alive(pid: int) -> bool:
    """True when pid still exists. Never signals it.

    os.kill(pid, 0) is CTRL_C_EVENT on Windows. This file is stdlib-only and
    staged as a copied file, so it cannot import apps.shared.process_liveness.
    """
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        error = ctypes.get_last_error()
        if error == 5:  # ERROR_ACCESS_DENIED: alive
            return True
        if error == 87:  # ERROR_INVALID_PARAMETER: no such pid
            return False
        raise ctypes.WinError(error)
    return any(p.pid == pid for p in _ps())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--app", required=True, help="installed .app bundle to test")
    parser.add_argument("--expect-sha", required=True, help="full git sha the build must carry")
    parser.add_argument("--fixture", required=True, help="fixture dir (fixture.json + library/)")
    parser.add_argument("--result", required=True, help="JSON result file to write")
    parser.add_argument("--run-root", help="per-run root (default ~/.opendj-acceptance/runs/<utc stamp>)")
    parser.add_argument("--stems-timeout", type=float, default=STEMS_TIMEOUT_S)
    parser.add_argument("--lyrics-timeout", type=float, default=LYRICS_TIMEOUT_S)
    args = parser.parse_args(argv)
    for flag, seconds in (("--stems-timeout", args.stems_timeout), ("--lyrics-timeout", args.lyrics_timeout)):
        if not (0 < seconds < float("inf")):  # also false for nan
            print(f"[ERROR] {flag} must be a positive number of seconds, got {seconds!r}", file=sys.stderr)
            return 2
    if not re.fullmatch(r"[0-9a-f]{40}", args.expect_sha):
        print(f"[ERROR] --expect-sha must be a full 40-char sha, got {args.expect_sha!r}", file=sys.stderr)
        return 2
    try:
        result, code, record = run_acceptance(args)
    except Refused as exc:
        result = {"schema": SCHEMA, "overall": "REFUSED", "refused": str(exc), "at": _now()}
        code = 2
        record = exc.fixture_record if exc.fixture_record is not None else FixtureRecord()
    result["fixture"] = record.as_dict()
    _print_report(result)
    try:
        Path(args.result).write_text(json.dumps(result, indent=2, default=str) + "\n")
    except OSError as exc:
        # No result file can carry this, so the exit code and stderr must. The
        # wrapper writes its own REFUSED result when none appears.
        print(f"[ERROR] could not write the result to {args.result}: {exc}", file=sys.stderr)
        return 2
    return code


def _print_report(result: dict[str, Any]) -> None:
    print("\n==== OPEN DJ INSTALLED-APP ACCEPTANCE ====")
    if result.get("overall") == "REFUSED":
        print(f"REFUSED: {result['refused']}")
        return
    print(f"app {result['app']} sha {result['identity'].get('git_sha_full', '')[:12]} host {result['host']}")
    for check in result["checks"]:
        print(f"  {check['verdict']:<12} {check['id']:<22} {check['summary']}")
    for defect in result["defects"]:
        print(f"  DEFECT  {defect}")
    if result.get("slow_checks"):
        print(f"SLOW MACHINE (not a failure): {', '.join(result['slow_checks'])}")
    print(f"OVERALL {result['overall']}" + (f" (failed: {', '.join(result['failed_checks'])})" if result["failed_checks"] else ""))


if __name__ == "__main__":
    sys.exit(main())
