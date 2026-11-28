"""Regression tests for scripts/live_detect.py cache compaction, verdict thresholds and main no-op runs.

- if cache file missing then _compact_cache returns empty set without creating file
- if the cache target is a symlink then compaction refuses before reading or writing it
- if a symlink is introduced before append then main refuses before writing or scoring
- if ok rows present then retained; missing/decode_error omitted for retry
- if incomplete unterminated final fragment then stderr notice and prior ok row kept
- if unterminated final fragment cannot be a cut-off JSON object then raises and bytes unchanged
- if final JSON object is cut mid-key, mid-string, mid-literal or mid-number then only it is dropped
- if complete final row lacks trailing newline then row retained and file normalized
- if malformed JSON in middle then raises with path:line and bytes unchanged
- if malformed JSON on newline-terminated last line then raises and bytes unchanged
- if invalid row shape then raises and bytes unchanged
- if a completed cache row has an empty path then raises and bytes unchanged
- if a completed cache row has a whitespace-only path then raises and bytes unchanged
- if status is not a string then raises with path:line before cache rewrite
- if ok row has a verdict other than live, likely or studio then compaction raises with path:line
- if an ok row's metrics are valid then the metric check passes it whatever its verdict; the verdict is checked once, by the row check
- if ok row has verdict live, likely or studio then compaction keeps its resumable row
- if an unknown verdict is present then the source cache bytes are not replaced
- if ok row has a nonfinite metric then compaction raises with line context
- if ok row has an out-of-range share metric then compaction raises with line context
- if metric validation raises then cache bytes remain unchanged
- if ok row has peak outside 0..1 then compaction raises naming peak and bytes unchanged
- if ok row has a zero or negative duration_s then compaction raises naming duration_s
- if ok row has peak 0.0 or 1.0 and duration_s 0.1 or 412.3 then compaction keeps it
- if ok row lacks edge_share, mid_share, peak or duration_s then compaction raises naming that field and bytes unchanged
- if ok row carries every numeric score field then compaction keeps all four values unchanged
- if duplicate ok rows for one path conflict then raises naming both lines and bytes unchanged
- if duplicate ok rows are equal then one row is kept
- if compaction rewrites cache then file uses LF-only JSONL bytes
- if another run holds the cache lock then main exits non-zero naming it and the cache is not replaced
- if a run ends then its cache lock is removed and a later run proceeds
- if compaction rewrites the cache then its temporary file has a unique name, never the shared .tmp sibling
- if a completed row arrives with shuffled keys then compaction rewrites it compact, in its own key order, and a rerun is byte-stable
- if compaction succeeds then replacement data is fsynced before rename and directory metadata is fsynced before return
- if file flush, file fsync or replacement fails then compaction propagates the error, closes the file, and removes its temporary file
- if directory open or fsync fails after replacement then compaction propagates the error, closes descriptors, and keeps the replacement payload
- if all rows need retry then compaction durably replaces the cache with an empty file
- if empty-cache replacement commits on linux/darwin then directory metadata is fsynced
- if empty-cache replacement commits on win32 then only the replacement file is fsynced before MoveFileExW
- if Windows replacement is selected then MoveFileExW receives absolute paths and durable replacement flags
- if the injected Windows replacement binding fails then the native error propagates
- if Windows replacement fails during compaction then the original cache stays intact and its temporary file is removed
- if compaction durability fails then main aborts before announcing progress or constructing the model
- if duplicate hashes mix absent and on-disk paths then _paths_from_db keeps the on-disk copy
- if distinct hashes each have on-disk files then _paths_from_db returns both paths
- if deleted tracks remain in the table then _paths_from_db omits them
- if hashes arrive in reverse lexical order, one with several paths, then _paths_from_db returns
  hash-sorted, lexically-first representatives on every run
- if _paths_from_db rows lack audio_hash identity then dedupe respects empty and null hashes
- if a row stores a blob file_path then _paths_from_db fails before Path with rowid context
- if a row stores a numeric file_path then _paths_from_db fails before Path with rowid context
- if a row stores empty or whitespace-only text file_path then _paths_from_db omits it from selection
- if all selected file_path values are non-empty text then _paths_from_db returns them
- if main runs against a db with blob file_path then Model is never constructed
- if database path selection succeeds then its readonly connection is closed before return
- if the tracks query raises then the readonly connection is still closed
- if a valid tracks table is queried with the closing connection then selection results are unchanged
- if db yields no paths then main exits without Model construction
- if every path is cached ok then main exits without Model construction
- if one path is uncached then main constructs Model before score_file
- if explicit paths repeat then each path is scored and appended once in first-occurrence order
- if explicit paths differ then their input order is retained for scoring and cache rows
- if repeated explicit paths are cached ok then they are not rescored or appended
- if output parent is absent then main exits before Model construction
- if output parent is a regular file then main exits before Model construction
- if output parent is an existing directory then main constructs Model and writes a row
- if output is a bare filename then main uses the current directory as its parent
- if edge share equals LIVE_EDGE then verdict is live
- if edge share equals LIKELY_EDGE below LIVE_EDGE then verdict is likely
- if only middle share equals LIKELY_MID then verdict is likely
- if both shares are below likely thresholds then verdict is studio
- if duration is shorter than EDGE_S then every edge window has start >= 0 and start + length <= duration
- if duration is shorter than EDGE_S then every requested window, middle ones too, starts at zero and ends within duration
- if duration is shorter than MID_S then every middle window has start >= 0 and start + length <= duration
- if duration is long enough for baseline windows then edge and mid tuples match the pre-fix unclamped geometry
- if edge and middle windows have unequal frame counts then shares are frame-weighted
- if a frame equals the threshold then it is not counted as crowd
- if no crowd frames are present then share is zero and the peak reflects present frames
- if every decoded window is under one second then score_file is decode_error
- if score_file decode_error then verdict and metric fields stay unset
- if any scoreable frame exists then score_file returns a normal ok verdict row
- if score_file writes rounded metrics through main then JSONL and compaction preserve their precision
- if decoded audio is shorter than one second then crowd_frames is empty and net is not called
- if decoded audio is exactly one second then crowd_frames invokes net and returns frames
- if decoded audio is longer than one second then crowd_frames invokes net and returns frames
- if YAMNet class map missing Applause then Model() raises RuntimeError naming the missing list
- if YAMNet class map missing multiple required crowd classes then Model() raises with the full missing list
- if YAMNet class map contains all crowd classes then Model() succeeds and crowd_idx matches map order
- if the largest crowd frame occurs in an edge window then persisted peak is the global max
- if the largest crowd frame occurs in a middle window then persisted peak is the global max
- if YAMNet returns a NaN or infinite crowd frame then score_file is decode_error with a bounded fixed reason and no verdict
- if a nonfinite frame appears only in a middle window then score_file is still decode_error
- if a nonfinite-frame decode_error row is cached then compaction drops it for retry without raising
- if YAMNet returns only finite crowd frames then score_file returns ok with finite metrics and a verdict
- if score_file receives a path that is not a file then status is missing and verdict stays unset
- if score_file receives a missing path then the model stub is never invoked
- if a missing result is serialized for JSONL then verdict, metrics and error stay unset
- if a missing cache row carries a verdict then compaction rejects it and leaves bytes unchanged
- if a decode_error cache row carries score metrics then compaction rejects it and leaves bytes unchanged
- if a retryable cache row includes a key outside its allowed diagnostics then compaction rejects before rewrite
- if an ok row contains an unknown result key then compaction rejects before rewrite
- if a retryable row contains an unknown diagnostic key then compaction rejects before rewrite
- if every row uses only documented Result keys then compaction succeeds
- if ffprobe reports a zero or negative duration then score_file is decode_error with no verdict
- if ffprobe reports NaN or infinity then score_file is decode_error with no verdict
- if ffprobe reports a positive finite duration then window scoring continues to an ok row
- if a configured decoder is a directory then startup refuses it as not an executable file
- if a configured decoder is a non-executable file then startup refuses it as not an executable file
- if a configured executable is relative then the resolver returns an absolute path
- if an invalid decoder override exists then it fails without falling through to PATH
- if MDT_FFPROBE is set then it wins over an executable ffprobe sibling
- if invalid MDT_FFPROBE is set then startup refuses it despite an executable sibling
- if an inferred ffprobe sibling is a directory then PATH lookup supplies the executable
"""

from __future__ import annotations

import contextlib
import errno
import importlib.util
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import types
from ctypes import wintypes
from dataclasses import asdict
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
LIVE_DETECT = REPO / "scripts" / "live_detect.py"

pytestmark = pytest.mark.requires_ffmpeg


@pytest.fixture(scope="module")
def live_detect_mod():
    # PEP 723 script deps are not in the repo venv; stub numpy so cache helpers load.
    sys.modules.setdefault("numpy", types.ModuleType("numpy"))
    saved_environment = {env_var: os.environ.get(env_var) for env_var in _DECODER_ENV_VARS}
    try:
        for env_var in _DECODER_ENV_VARS:
            os.environ.pop(env_var, None)
        spec = importlib.util.spec_from_file_location("live_detect_cache_test", LIVE_DETECT)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules["live_detect_cache_test"] = module
        spec.loader.exec_module(module)
        return module
    finally:
        for env_var, value in saved_environment.items():
            if value is None:
                os.environ.pop(env_var, None)
            else:
                os.environ[env_var] = value


_DECODER_ENV_VARS = ("MDT_FFMPEG", "ODJ_FFMPEG_BIN", "MDT_FFPROBE")


def _copy_executable(target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sys.executable, target)
    if os.name != "nt":
        target.chmod(target.stat().st_mode | stat.S_IXUSR)
    return target


def _executable_name(name: str) -> str:
    return f"{name}{Path(sys.executable).suffix}" if os.name == "nt" else name


def _load_fresh_live_detect(monkeypatch: pytest.MonkeyPatch, **environment: str):
    for env_var in _DECODER_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)
    for variable, value in environment.items():
        monkeypatch.setenv(variable, value)
    module_name = f"live_detect_fresh_{id(monkeypatch)}"
    spec = importlib.util.spec_from_file_location(module_name, LIVE_DETECT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, module_name, module)
    spec.loader.exec_module(module)
    return module


def _load_isolated_live_detect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ffmpeg = _copy_executable(tmp_path / "valid" / _executable_name("ffmpeg"))
    ffprobe = _copy_executable(tmp_path / "valid" / _executable_name("ffprobe"))
    module = _load_fresh_live_detect(
        monkeypatch,
        MDT_FFMPEG=str(ffmpeg),
        MDT_FFPROBE=str(ffprobe),
    )
    for env_var in _DECODER_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)
    return module


@pytest.mark.requirement("PLATFORM-16268")
@pytest.mark.parametrize(
    ("env_var", "name", "env_vars"),
    [
        ("MDT_FFMPEG", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("ODJ_FFMPEG_BIN", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("MDT_FFPROBE", "ffprobe", ("MDT_FFPROBE",)),
    ],
)
def test_resolve_bin_rejects_directory_override(
    tmp_path,
    monkeypatch,
    env_var: str,
    name: str,
    env_vars: tuple[str, ...],
):
    """[if] a decoder override names a directory [then] resolution refuses it, [else stop]."""
    module = _load_isolated_live_detect(tmp_path, monkeypatch)
    directory = tmp_path / "decoder-dir"
    directory.mkdir()
    directory.chmod(0o755)
    monkeypatch.setenv(env_var, str(directory))
    with pytest.raises(RuntimeError, match=rf"{env_var}=.*not an executable file"):
        module._resolve_bin(name, env_vars)


@pytest.mark.requirement("PLATFORM-16268")
@pytest.mark.parametrize(
    ("env_var", "name", "env_vars"),
    [
        ("MDT_FFMPEG", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("ODJ_FFMPEG_BIN", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("MDT_FFPROBE", "ffprobe", ("MDT_FFPROBE",)),
    ],
)
def test_resolve_bin_rejects_non_executable_file_override(
    tmp_path,
    monkeypatch,
    env_var: str,
    name: str,
    env_vars: tuple[str, ...],
):
    """[if] a decoder override is non-executable [then] resolution refuses it, [else stop]."""
    if os.name == "nt":
        pytest.skip("Windows does not expose POSIX executable permission bits through this check")
    module = _load_isolated_live_detect(tmp_path, monkeypatch)
    target = tmp_path / "decoder"
    target.write_bytes(b"not executable")
    target.chmod(0o644)
    monkeypatch.setenv(env_var, str(target))
    with pytest.raises(RuntimeError, match=rf"{env_var}=.*not an executable file"):
        module._resolve_bin(name, env_vars)


@pytest.mark.requirement("PLATFORM-16268")
@pytest.mark.parametrize("configured", ["absolute", "bare", "nested"])
@pytest.mark.parametrize(
    ("env_var", "name", "env_vars"),
    [
        ("MDT_FFMPEG", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("ODJ_FFMPEG_BIN", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("MDT_FFPROBE", "ffprobe", ("MDT_FFPROBE",)),
    ],
)
def test_resolve_bin_returns_absolute_executable_path(
    tmp_path,
    monkeypatch,
    configured: str,
    env_var: str,
    name: str,
    env_vars: tuple[str, ...],
):
    """[if] relative executable is configured [then] resolver returns an absolute path, [else stop]."""
    live_detect_mod = _load_isolated_live_detect(tmp_path, monkeypatch)
    if configured == "absolute":
        target = _copy_executable(tmp_path / "decoder")
        value = str(target)
    elif configured == "bare":
        target = _copy_executable(tmp_path / _executable_name("decoder"))
        value = target.name
    else:
        target = _copy_executable(tmp_path / "nested" / _executable_name("decoder"))
        value = str(Path("nested") / target.name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(env_var, value)
    resolved = live_detect_mod._resolve_bin(name, env_vars)
    assert resolved == str(target.absolute())


@pytest.mark.requirement("PLATFORM-16268")
@pytest.mark.parametrize(
    ("env_var", "name", "env_vars"),
    [
        ("MDT_FFMPEG", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("ODJ_FFMPEG_BIN", "ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")),
        ("MDT_FFPROBE", "ffprobe", ("MDT_FFPROBE",)),
    ],
)
def test_resolve_bin_invalid_override_does_not_fall_through_to_path(
    tmp_path,
    monkeypatch,
    env_var: str,
    name: str,
    env_vars: tuple[str, ...],
):
    """[if] override is missing [then] error names it instead of PATH, [else stop]."""
    module = _load_isolated_live_detect(tmp_path, monkeypatch)
    path_candidate = _copy_executable(tmp_path / _executable_name(name))
    missing = tmp_path / f"missing-{name}"
    monkeypatch.setenv("PATH", str(path_candidate.parent))
    monkeypatch.setenv(env_var, str(missing))
    with pytest.raises(
        RuntimeError,
        match=rf"{env_var}={re.escape(repr(str(missing)))}.*not an executable file",
    ):
        module._resolve_bin(name, env_vars)


@pytest.mark.requirement("PLATFORM-16268")
def test_resolve_bin_ffmpeg_override_precedence_and_path_resolution(tmp_path, monkeypatch):
    """[if] both ffmpeg overrides are set [then] MDT_FFMPEG wins, [else stop]."""
    live_detect_mod = _load_isolated_live_detect(tmp_path, monkeypatch)
    preferred = _copy_executable(tmp_path / "preferred")
    fallback = _copy_executable(tmp_path / "fallback")
    monkeypatch.setenv("MDT_FFMPEG", str(preferred))
    monkeypatch.setenv("ODJ_FFMPEG_BIN", str(fallback))
    assert live_detect_mod._resolve_bin("ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")) == str(preferred.absolute())
    monkeypatch.delenv("MDT_FFMPEG")
    monkeypatch.delenv("ODJ_FFMPEG_BIN")
    path_dir = tmp_path / "path"
    path_candidate = _copy_executable(path_dir / _executable_name("ffmpeg"))
    monkeypatch.setenv("PATH", str(path_dir))
    assert live_detect_mod._resolve_bin("ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN")) == str(path_candidate.absolute())


@pytest.mark.requirement("PLATFORM-16268")
def test_invalid_ffmpeg_override_fails_during_fresh_initialization(tmp_path, monkeypatch):
    """[if] MDT_FFMPEG is invalid [then] startup refuses before output changes, [else stop]."""
    output = tmp_path / "live.jsonl"
    sentinel = b"sentinel\n"
    output.write_bytes(sentinel)
    invalid = tmp_path / "not-a-file"
    invalid.mkdir()
    with pytest.raises(RuntimeError, match=r"MDT_FFMPEG=.*not an executable file"):
        _load_fresh_live_detect(monkeypatch, MDT_FFMPEG=str(invalid))
    assert output.read_bytes() == sentinel


@pytest.mark.requirement("PLATFORM-16268")
def test_explicit_ffprobe_wins_over_sibling_and_invalid_sibling_uses_path(tmp_path, monkeypatch):
    """[if] explicit probe is set [then] it wins over sibling discovery, [else stop]."""
    ffmpeg = _copy_executable(tmp_path / "bin" / "ffmpeg")
    sibling = _copy_executable(tmp_path / "bin" / "ffprobe")
    explicit = _copy_executable(tmp_path / "explicit" / "ffprobe")
    module = _load_fresh_live_detect(
        monkeypatch,
        MDT_FFMPEG=str(ffmpeg),
        MDT_FFPROBE=str(explicit),
    )
    expected_probe = str(explicit.absolute())
    assert expected_probe == module.FFPROBE
    sibling.unlink()
    sibling.mkdir()
    path_probe = _copy_executable(tmp_path / "path" / _executable_name("ffprobe"))
    module = _load_fresh_live_detect(monkeypatch, MDT_FFMPEG=str(ffmpeg), PATH=str(path_probe.parent))
    expected_probe = str(path_probe.absolute())
    assert expected_probe == module.FFPROBE


@pytest.mark.requirement("PLATFORM-16268")
def test_invalid_explicit_ffprobe_fails_despite_executable_sibling(tmp_path, monkeypatch):
    """[if] explicit probe is invalid [then] startup refuses despite a sibling, [else stop]."""
    ffmpeg = _copy_executable(tmp_path / "bin" / "ffmpeg")
    _copy_executable(tmp_path / "bin" / "ffprobe")
    invalid_probe = tmp_path / "invalid" / "ffprobe"
    with pytest.raises(RuntimeError, match=r"MDT_FFPROBE=.*not an executable file"):
        _load_fresh_live_detect(
            monkeypatch,
            MDT_FFMPEG=str(ffmpeg),
            MDT_FFPROBE=str(invalid_probe),
        )


@pytest.mark.requirement("PLATFORM-16268")
def test_relative_override_launches_with_controlled_path(tmp_path, monkeypatch):
    """[if] relative decoder resolves [then] child launch ignores PATH, [else stop]."""
    if os.name == "nt":
        pytest.skip("POSIX shebang execution is not portable to Windows")
    tools = tmp_path / "tools"
    tools.mkdir()
    ffmpeg = tools / "ffmpeg"
    ffprobe = tools / "ffprobe"
    script = f"#!{sys.executable}\n"
    ffmpeg.write_text(script, encoding="utf-8")
    ffprobe.write_text(script, encoding="utf-8")
    ffmpeg.chmod(0o755)
    ffprobe.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    module = _load_fresh_live_detect(
        monkeypatch,
        MDT_FFMPEG=str(Path("tools") / "ffmpeg"),
        MDT_FFPROBE=str(Path("tools") / "ffprobe"),
    )
    launched = subprocess.run(
        [module.FFMPEG],
        cwd=tmp_path,
        env={"PATH": str(tmp_path / "empty")},
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert launched.returncode == 0
    expected_ffmpeg = str(ffmpeg.absolute())
    assert expected_ffmpeg == module.FFMPEG


def _tracks_db(db_path: Path, rows: list[tuple[str | None, str, str | None]]) -> None:
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE tracks (audio_hash TEXT, file_path TEXT, deleted_at TEXT)")
    con.executemany(
        "INSERT INTO tracks (audio_hash, file_path, deleted_at) VALUES (?, ?, ?)",
        rows,
    )
    con.commit()
    con.close()


def _tracks_db_raw_file_path(
    db_path: Path,
    rows: list[tuple[str | None, object, str | None]],
) -> None:
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE tracks (audio_hash TEXT, file_path, deleted_at TEXT)")
    con.executemany(
        "INSERT INTO tracks (audio_hash, file_path, deleted_at) VALUES (?, ?, ?)",
        rows,
    )
    con.commit()
    con.close()


def _assert_windows_within_duration(
    edge: list[tuple[float, float]],
    mid: list[tuple[float, float]],
    duration: float,
) -> None:
    for start, length in edge + mid:
        assert 0.0 <= start <= duration
        assert length >= 0.0
        assert start + length <= duration + 1e-9


def _ok_row(path: str, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "path": path,
        "status": "ok",
        "verdict": "studio",
        "edge_share": 0.0,
        "mid_share": 0.0,
        "peak": 0.0,
        "duration_s": 1.0,
    }
    row.update(overrides)
    return row


def _ok_line(path: str, **overrides: object) -> str:
    return json.dumps(_ok_row(path, **overrides), separators=(",", ":"))


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError as exc:
        if exc.errno in {
            errno.EACCES,
            errno.EPERM,
            errno.ENOSYS,
            errno.ENOTSUP,
            errno.EOPNOTSUPP,
        }:
            pytest.skip(f"symlink creation unavailable: {exc}")
        raise


@pytest.mark.requirement("LIBRARY-HYGIENE-16106")
@pytest.mark.parametrize(
    ("target_exists", "target_contents"),
    [
        (True, b"not json\n"),
        (True, (_ok_line("/cached.mp3") + "\n").encode()),
        (False, None),
    ],
    ids=["existing-malformed", "existing-valid-jsonl", "dangling"],
)
def test_compact_rejects_symlink_cache_target(
    tmp_path, live_detect_mod, target_exists: bool, target_contents: bytes | None
):
    """[if] a cache target is a symlink [then] refuse without writes, [else stop]."""
    target = tmp_path / "target.jsonl"
    if target_contents is not None:
        target.write_bytes(target_contents)
    cache = tmp_path / "cache.jsonl"
    _symlink(cache, target)

    with pytest.raises(ValueError, match=r"cache\.jsonl: symlink"):
        live_detect_mod._compact_cache(cache)

    assert cache.is_symlink()
    assert cache.readlink() == target
    assert target.exists() is target_exists
    if target_contents is not None:
        assert target.read_bytes() == target_contents
    assert not cache.with_suffix(".jsonl.tmp").exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16106")
def test_missing_cache_returns_empty(tmp_path, live_detect_mod, monkeypatch):
    """[if] a cache target is missing [then] compaction performs no write or sync, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    opened: list[Path] = []
    fsynced = False
    real_open = live_detect_mod.Path.open

    def recording_open(path: Path, *args, **kwargs):
        opened.append(path)
        return real_open(path, *args, **kwargs)

    def recording_fsync(_fd: int) -> None:
        nonlocal fsynced
        fsynced = True

    monkeypatch.setattr(live_detect_mod.Path, "open", recording_open)
    monkeypatch.setattr(live_detect_mod.os, "fsync", recording_fsync)
    monkeypatch.setattr(
        live_detect_mod,
        "_commit_cache_replacement",
        lambda *_args, **_kwargs: pytest.fail("missing cache must not commit"),
    )
    assert live_detect_mod._compact_cache(cache) == set()
    assert not cache.exists()
    assert opened == []
    assert not fsynced


@pytest.mark.requirement("LIBRARY-HYGIENE-16119")
def test_missing_row_with_verdict_rejected(tmp_path, live_detect_mod):
    """[if] a missing cache row carries a verdict [then] compaction rejects it and keeps bytes, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    bad = json.dumps({"path": "/a.mp3", "status": "missing", "verdict": "live"}, separators=(",", ":"))
    before = (_ok_line("/good.mp3") + "\n" + bad + "\n").encode("utf-8")
    cache.write_bytes(before)
    with pytest.raises(ValueError, match=rf"{cache}:2: missing cache row must not include verdict"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before


@pytest.mark.requirement("LIBRARY-HYGIENE-16119")
def test_decode_error_row_with_score_metric_rejected(tmp_path, live_detect_mod):
    """[if] a decode_error row carries edge_share [then] compaction rejects and keeps bytes, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    bad = json.dumps({"path": "/a.mp3", "status": "decode_error", "edge_share": 0.1}, separators=(",", ":"))
    before = (_ok_line("/good.mp3") + "\n" + bad + "\n").encode("utf-8")
    cache.write_bytes(before)
    with pytest.raises(ValueError, match=rf"{cache}:2: decode_error cache row must not include edge_share"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before


_COMPLETED_FIELD_NAMES = ("verdict", "edge_share", "mid_share", "peak", "duration_s")


@pytest.mark.requirement("LIBRARY-HYGIENE-16119")
@pytest.mark.parametrize(
    ("status", "extra"),
    [
        *((status, key) for status in ("missing", "decode_error") for key in _COMPLETED_FIELD_NAMES),
        ("missing", "foo"),
        ("decode_error", "foo"),
    ],
)
def test_retryable_row_forbidden_keys_rejected(tmp_path, live_detect_mod, status: str, extra: str):
    """[if] a retryable row has a forbidden extra key [then] compaction rejects before rewrite, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    row: dict[str, object] = {"path": "/a.mp3", "status": status}
    if extra in _COMPLETED_FIELD_NAMES:
        row[extra] = "live" if extra == "verdict" else 0.1
    else:
        row[extra] = 1
    bad = json.dumps(row, separators=(",", ":"))
    before = (_ok_line("/good.mp3") + "\n" + bad + "\n").encode("utf-8")
    cache.write_bytes(before)
    pattern = rf"must not include {extra}" if extra in _COMPLETED_FIELD_NAMES else rf"unknown cache row key '{extra}'"
    with pytest.raises(ValueError, match=pattern):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before


@pytest.mark.requirement("LIBRARY-HYGIENE-16119")
def test_main_appends_diagnostic_only_missing_row(monkeypatch, tmp_path, live_detect_mod):
    """[if] main scores a missing path [then] the appended JSONL row has only path and status, [else stop]."""
    cache = tmp_path / "live.jsonl"
    missing = str(tmp_path / "gone.mp3")

    class StubModel:
        def __init__(self) -> None:
            pass

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(
        live_detect_mod,
        "score_file",
        lambda _model, path: live_detect_mod.Result(path, "missing"),
    )
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", missing, "--out", str(cache)])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()
    assert exited.value.code == 0
    line = cache.read_text(encoding="utf-8").strip()
    assert json.loads(line) == {"path": missing, "status": "missing"}


@pytest.mark.requirement("LIBRARY-HYGIENE-16106")
def test_ok_retained_missing_and_decode_error_dropped(tmp_path, live_detect_mod):
    """[if] a cache target is a normal file [then] compaction keeps ok rows, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    lines = [
        _ok_line("/a.mp3"),
        json.dumps({"path": "/b.mp3", "status": "missing"}, separators=(",", ":")),
        json.dumps({"path": "/c.mp3", "status": "decode_error"}, separators=(",", ":")),
        _ok_line("/d.mp3"),
    ]
    cache.write_text("\n".join(lines) + "\n", encoding="utf-8")
    done = live_detect_mod._compact_cache(cache)
    assert done == {"/a.mp3", "/d.mp3"}
    text = cache.read_text(encoding="utf-8")
    assert "/b.mp3" not in text
    assert "/c.mp3" not in text
    assert text.endswith("\n")


@pytest.mark.requirement("LIBRARY-HYGIENE-16092")
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX permission bits: Windows chmod only toggles read-only, so st_mode stays 0o666",
)
def test_compact_cache_preserves_restrictive_file_mode(tmp_path, live_detect_mod):
    """[if] cache has owner-only mode and compaction succeeds [then] mode is unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    lines = [
        _ok_line("/a.mp3"),
        json.dumps({"path": "/b.mp3", "status": "missing"}, separators=(",", ":")),
    ]
    cache.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cache.chmod(0o600)
    done = live_detect_mod._compact_cache(cache)
    assert done == {"/a.mp3"}
    assert (cache.stat().st_mode & 0o777) == 0o600
    assert "/b.mp3" not in cache.read_text(encoding="utf-8")


def test_incomplete_final_fragment_repaired(capsys, tmp_path, live_detect_mod):
    cache = tmp_path / "cache.jsonl"
    good = _ok_line("/good.mp3")
    cache.write_text(good + "\n" + '{"path":"/bad","status":"ok","ver', encoding="utf-8")
    done = live_detect_mod._compact_cache(cache)
    assert done == {"/good.mp3"}
    err = capsys.readouterr().err
    assert "discarding incomplete cache fragment" in err
    assert "will rescore" in err
    assert cache.read_text(encoding="utf-8") == good + "\n"


@pytest.mark.requirement("TESTINFRA-15481")
@pytest.mark.parametrize(
    "fragment",
    [
        "hello world",
        "[1, 2",
        "garbage{",
        '{"path":"/bad","status":"ok"}trailing text',
        '{"path": oops',
    ],
)
def test_unterminated_final_corruption_raises_and_preserves_bytes(tmp_path, live_detect_mod, fragment: str):
    """[if] the unterminated final fragment cannot be a cut-off JSON object [then] compaction raises and keeps the bytes, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/good.mp3") + "\n" + fragment
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(ValueError, match=r":2: malformed cache JSON"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.requirement("TESTINFRA-15481")
@pytest.mark.parametrize(
    "fragment",
    [
        "{",
        '{"path"',
        '{"path":"/bad","status":"ok","ver',
        '{"path":"/bad","status":"ok","edge_share":0.',
        '{"path":"/bad","status":"ok","peak":-',
        '{"path":"/bad","status":"ok","live":tr',
    ],
)
def test_cut_off_final_object_is_dropped_alone(capsys, tmp_path, live_detect_mod, fragment: str):
    """[if] a final JSON object is cut off by an interrupted append [then] compaction reports and drops only it, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    good = _ok_line("/good.mp3")
    cache.write_text(good + "\n" + fragment, encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == {"/good.mp3"}
    assert "discarding incomplete cache fragment" in capsys.readouterr().err
    assert cache.read_text(encoding="utf-8") == good + "\n"


def test_complete_final_row_without_trailing_newline_retained(tmp_path, live_detect_mod):
    cache = tmp_path / "cache.jsonl"
    line = _ok_line("/solo.mp3")
    cache.write_text(line, encoding="utf-8")
    done = live_detect_mod._compact_cache(cache)
    assert done == {"/solo.mp3"}
    assert cache.read_text(encoding="utf-8") == line + "\n"


def test_malformed_json_middle_raises_and_preserves_bytes(tmp_path, live_detect_mod):
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n{not json}\n" + _ok_line("/b.mp3") + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(ValueError, match=r":2: malformed cache JSON"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.requirement("LIBRARY-HYGIENE-16088")
def test_invalid_utf8_first_line_raises_and_preserves_bytes(tmp_path, live_detect_mod):
    """[if] a cache contains invalid utf-8 bytes [then] compaction raises path:1 and the cache bytes are unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = b'{"path":"/a\xff.mp3"}\n'
    cache.write_bytes(before)
    with pytest.raises(ValueError, match=r":1: cache is not valid UTF-8"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before
    assert not cache.with_suffix(".jsonl.tmp").exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16088")
def test_invalid_utf8_after_valid_ok_row_raises_and_preserves_bytes(tmp_path, live_detect_mod):
    """[if] invalid utf-8 bytes follow a valid completed row [then] compaction raises path:2 and writes nothing, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3").encode("utf-8") + b"\n" + b"\xc3\x28garbage\n"
    cache.write_bytes(before)
    with pytest.raises(ValueError, match=r":2: cache is not valid UTF-8"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before
    assert not cache.with_suffix(".jsonl.tmp").exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16088")
def test_valid_non_ascii_utf8_row_is_kept(tmp_path, live_detect_mod):
    """[if] utf-8 cache text is valid, including a non-ASCII path [then] the ok row is kept, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    path = "/Caf\u00e9-\u00dcn\u00efcode.mp3"
    cache.write_bytes((_ok_line(path) + "\n").encode("utf-8"))
    done = live_detect_mod._compact_cache(cache)
    assert done == {path}
    assert json.loads(cache.read_text(encoding="utf-8"))["path"] == path


def test_malformed_json_final_newline_terminated_raises(tmp_path, live_detect_mod):
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n{broken}\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(ValueError, match=r":2: malformed cache JSON"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.parametrize(
    "bad_line, pattern",
    [
        ("[]", "must be a JSON object"),
        ('{"status":"ok"}', "missing string path"),
        ('{"path":1,"status":"ok"}', "missing string path"),
        ('{"path":"/x","status":"bogus"}', "unknown status"),
        ('{"path":"/x","status":[]}', "missing string status"),
    ],
)
def test_invalid_row_shape_raises_and_preserves(tmp_path, live_detect_mod, bad_line: str, pattern: str):
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n" + bad_line + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises((TypeError, ValueError), match=pattern):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.parametrize("metric_value", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_ok_metric_raises_with_line_context(tmp_path, live_detect_mod, metric_value: float):
    """[if] ok row has nonfinite metric [then] compaction raises with line context, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n" + _ok_line("/b.mp3", edge_share=metric_value) + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(
        ValueError,
        match=rf"{re.escape(str(cache))}:2: cache row nonfinite metric edge_share",
    ):
        live_detect_mod._compact_cache(cache)


@pytest.mark.parametrize("edge_share", [-0.1, 1.01])
def test_out_of_range_share_metric_raises_with_line_context(tmp_path, live_detect_mod, edge_share: float):
    """[if] ok row has out-of-range share metrics [then] compaction raises with line context, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n" + _ok_line("/b.mp3", edge_share=edge_share) + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(
        ValueError,
        match=rf"{re.escape(str(cache))}:2: cache row out-of-range share metric edge_share",
    ):
        live_detect_mod._compact_cache(cache)


def test_invalid_metric_preserves_cache_bytes(tmp_path, live_detect_mod):
    """[if] metric validation raises [then] cache bytes remain unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n" + _ok_line("/b.mp3", mid_share=float("nan")) + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(ValueError, match="nonfinite metric mid_share"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.parametrize("peak", [1.5, -0.1])
def test_out_of_range_peak_raises_and_preserves_bytes(tmp_path, live_detect_mod, peak: float):
    """[if] an ok row has peak outside 0..1 [then] compaction raises naming peak and the cache bytes are unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n" + _ok_line("/b.mp3", peak=peak) + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(ValueError, match=rf"{cache}:2: .*\bpeak\b"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.requirement("LIBRARY-HYGIENE-16099")
@pytest.mark.parametrize("duration_s", [0.0, -3.0])
def test_nonpositive_duration_raises_naming_duration_s(tmp_path, live_detect_mod, duration_s: float):
    """[if] an ok row has a zero or negative duration_s [then] compaction raises naming duration_s and the cache bytes are unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = (_ok_line("/a.mp3", duration_s=duration_s) + "\n").encode("utf-8")
    cache.write_bytes(before)
    with pytest.raises(ValueError, match=rf"{cache}:1: .*nonpositive metric duration_s"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before


@pytest.mark.requirement("LIBRARY-HYGIENE-16099")
@pytest.mark.parametrize(("peak", "duration_s"), [(0.0, 0.1), (1.0, 412.3)])
def test_in_range_peak_and_duration_are_kept(tmp_path, live_detect_mod, peak: float, duration_s: float):
    """[if] an ok row has peak 0.0 or 1.0 and a positive finite duration_s 0.1 or 412.3 [then] compaction keeps it, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    cache.write_bytes((_ok_line("/a.mp3", peak=peak, duration_s=duration_s) + "\n").encode("utf-8"))
    assert live_detect_mod._compact_cache(cache) == {"/a.mp3"}


@pytest.mark.requirement("LIBHYG-15463")
@pytest.mark.parametrize("verdict", ["maybe", "", None, 1])
def test_unknown_ok_verdict_raises_with_path_line(tmp_path, live_detect_mod, verdict: object):
    """[if] an ok cache row has a verdict other than live, likely or studio [then] compaction fails with path:line, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    cache.write_text(_ok_line("/a.mp3") + "\n" + _ok_line("/b.mp3", verdict=verdict) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=rf"{cache}:2: unknown verdict"):
        live_detect_mod._compact_cache(cache)


@pytest.mark.requirement("LIBHYG-15463")
@pytest.mark.parametrize("verdict", ["live", "likely", "studio"])
def test_known_ok_verdict_is_kept_for_resume(tmp_path, live_detect_mod, verdict: str):
    """[if] an ok cache row has verdict live, likely or studio [then] compaction keeps its resumable row, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    cache.write_text(_ok_line("/a.mp3", verdict=verdict) + "\n", encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == {"/a.mp3"}
    assert json.loads(cache.read_text(encoding="utf-8"))["verdict"] == verdict


@pytest.mark.requirement("LIBHYG-15463")
def test_unknown_verdict_leaves_cache_bytes_unchanged(tmp_path, live_detect_mod):
    """[if] an unknown verdict is present [then] the source cache is not replaced, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = (_ok_line("/a.mp3") + "\n" + _ok_line("/b.mp3", verdict="unknown") + "\n").encode("utf-8")
    cache.write_bytes(before)
    with pytest.raises(ValueError, match="unknown verdict 'unknown'"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before
    assert not cache.with_suffix(cache.suffix + ".tmp").exists()


def _run_main(
    monkeypatch: pytest.MonkeyPatch, mod, cache: Path, path: str, lock_seen: list[bool] | None = None
) -> SystemExit:
    """Run main for one path with a stub model and a stub ok score; return how it exited.

    ``lock_seen`` records, per scored path, whether the cache lock existed while it was scored.
    """

    class StubModel:
        pass

    def stub_score(_model, p: str):
        if lock_seen is not None:
            lock_seen.append(cache.with_suffix(cache.suffix + ".lock").exists())
        return mod.Result(p, "ok", "studio", 0.0, 0.0, 0.0, 1.0)

    monkeypatch.setattr(mod, "Model", StubModel)
    monkeypatch.setattr(mod, "score_file", stub_score)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", path, "--out", str(cache)])
    with pytest.raises(SystemExit) as exited:
        mod.main()
    return exited.value


@pytest.mark.requirement("LIBHYG-16102")
def test_a_held_cache_lock_fails_the_run_without_replacing_the_cache(monkeypatch, tmp_path, live_detect_mod):
    """[if] one process holds the cache update lease [then] another run exits non-zero naming the lock and the cache bytes and the lock stay as they were, [else stop]."""
    cache = tmp_path / "live.jsonl"
    before = (_ok_line("/a.mp3") + "\n" + json.dumps({"path": "/b.mp3", "status": "missing"}) + "\n").encode()
    cache.write_bytes(before)
    lock = cache.with_suffix(".jsonl.lock")
    lock.write_text("4242\n", encoding="utf-8")

    exited = _run_main(monkeypatch, live_detect_mod, cache, "/todo.mp3")

    assert exited.code not in (0, None)
    assert str(lock) in str(exited.code)
    assert cache.read_bytes() == before
    assert lock.read_text(encoding="utf-8") == "4242\n"


@pytest.mark.requirement("LIBHYG-16102")
def test_a_finished_run_removes_its_lock_and_a_later_run_proceeds(monkeypatch, tmp_path, live_detect_mod):
    """[if] a cache update completes, or its compaction raises [then] the lock held during the run is removed and a later run proceeds, [else stop]."""
    cache = tmp_path / "live.jsonl"
    lock = cache.with_suffix(".jsonl.lock")
    lock_seen: list[bool] = []

    assert _run_main(monkeypatch, live_detect_mod, cache, "/one.mp3", lock_seen).code == 0
    assert not lock.exists()
    assert _run_main(monkeypatch, live_detect_mod, cache, "/two.mp3", lock_seen).code == 0
    assert not lock.exists()
    assert lock_seen == [True, True]
    assert [json.loads(line)["path"] for line in cache.read_text(encoding="utf-8").splitlines()] == [
        "/one.mp3",
        "/two.mp3",
    ]

    cache.write_text("not json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="malformed cache JSON"):
        _run_main(monkeypatch, live_detect_mod, cache, "/three.mp3")
    assert not lock.exists()


@pytest.mark.requirement("LIBHYG-16102")
def test_compaction_writes_through_a_unique_temporary_file(monkeypatch, tmp_path, live_detect_mod):
    """[if] compaction rewrites the cache [then] each rewrite uses its own uniquely named temporary file, never the shared .tmp sibling, and leaves none behind, [else stop]."""
    cache = tmp_path / "live.jsonl"
    shared = cache.with_suffix(".jsonl.tmp")
    shared.write_text("another run's half-written rows\n", encoding="utf-8")
    made: list[str] = []
    mkstemp = live_detect_mod.tempfile.mkstemp

    def recording_mkstemp(*args, **kwargs):
        fd, name = mkstemp(*args, **kwargs)
        made.append(name)
        return fd, name

    monkeypatch.setattr(live_detect_mod.tempfile, "mkstemp", recording_mkstemp)
    for _ in range(2):
        cache.write_text(_ok_line("/a.mp3") + "\n", encoding="utf-8")
        assert live_detect_mod._compact_cache(cache) == {"/a.mp3"}

    assert len(set(made)) == 2
    assert str(shared) not in made
    assert all(Path(name).parent == tmp_path and not Path(name).exists() for name in made)
    assert shared.read_text(encoding="utf-8") == "another run's half-written rows\n"


@pytest.mark.requirement("LIBRARY-HYGIENE-16107")
@pytest.mark.parametrize("blank_path", ["", "   \t  "])
def test_ok_row_blank_path_raises_and_preserves_bytes(tmp_path, live_detect_mod, blank_path: str):
    """[if] ok row path is empty or whitespace [then] compaction aborts without rewrite, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = (_ok_line("/a.mp3") + "\n" + _ok_line(blank_path) + "\n").encode("utf-8")
    cache.write_bytes(before)
    with pytest.raises(ValueError, match=rf"{cache}:2: ok cache row has blank path"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before
    assert not cache.with_suffix(cache.suffix + ".tmp").exists()


def test_unhashable_status_reports_path_line(tmp_path, live_detect_mod):
    cache = tmp_path / "cache.jsonl"
    before = _ok_line("/a.mp3") + "\n" + '{"path":"/x","status":[]}' + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(
        TypeError,
        match=rf"{re.escape(str(cache))}:2: cache row missing string status",
    ):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.requirement("TESTINFRA-15533")
@pytest.mark.parametrize("overrides", [{"verdict": "live"}, {"edge_share": 0.5}, {"duration_s": 2.0}])
def test_conflicting_duplicate_ok_rows_raise_and_preserve_bytes(tmp_path, live_detect_mod, overrides):
    """[if] duplicate ok rows for one path differ [then] compaction raises naming both lines and keeps bytes, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    before = "\n".join([_ok_line("/a.mp3"), _ok_line("/b.mp3"), _ok_line("/a.mp3", **overrides)]) + "\n"
    cache.write_bytes(before.encode("utf-8"))
    with pytest.raises(ValueError, match=rf"{cache}:3: ok row for '/a.mp3' conflicts with the ok row at line 1"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == before.encode("utf-8")


@pytest.mark.requirement("TESTINFRA-15533")
def test_equal_duplicate_ok_rows_keep_one_row(tmp_path, live_detect_mod):
    """[if] duplicate ok rows for one path are equal results [then] compaction keeps one row, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    spaced = json.dumps(_ok_row("/a.mp3"))
    cache.write_text("\n".join([_ok_line("/a.mp3"), _ok_line("/b.mp3"), spaced]) + "\n", encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == {"/a.mp3", "/b.mp3"}
    assert cache.read_text(encoding="utf-8") == _ok_line("/a.mp3") + "\n" + _ok_line("/b.mp3") + "\n"


@pytest.mark.requirement("TESTINFRA-15533")
def test_unique_ok_rows_keep_their_resume_order(tmp_path, live_detect_mod):
    """[if] only unique ok rows are present [then] compaction keeps every row in order unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    lines = [_ok_line("/a.mp3"), _ok_line("/b.mp3", verdict="live", edge_share=0.9), _ok_line("/c.mp3")]
    cache.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == {"/a.mp3", "/b.mp3", "/c.mp3"}
    assert cache.read_text(encoding="utf-8") == "\n".join(lines) + "\n"


@pytest.mark.requirement("TESTINFRA-13648")
@pytest.mark.parametrize("duration", [5.0, 12.0, 19.9])
def test_windows_short_edge_bounded(live_detect_mod, duration: float):
    """[if] duration is shorter than EDGE_S [then] every edge window lies inside [0, duration], [else stop]."""
    edge_s = live_detect_mod.CFG.EDGE_S
    assert duration < edge_s
    edge, mid = live_detect_mod._windows(duration)
    _assert_windows_within_duration(edge, mid, duration)
    for start, length in edge:
        assert start + length <= duration + 1e-9


@pytest.mark.requirement("LIBHYG-16078")
@pytest.mark.parametrize(
    ("duration", "expected_edge", "expected_mid"),
    [
        (5.0, [(0.0, 5.0)], []),
        (12.0, [(0.0, 12.0)], [(0.0, 10.0)]),
        (19.9, [(0.0, 19.9)], [(0.0, 10.0)]),
    ],
)
def test_windows_shorter_than_edge_all_start_at_zero(
    live_detect_mod,
    duration: float,
    expected_edge: list[tuple[float, float]],
    expected_mid: list[tuple[float, float]],
):
    """[if] duration is shorter than EDGE_S [then] retained windows start at zero and stay in bounds, [else stop]."""
    assert duration < live_detect_mod.CFG.EDGE_S
    edge, mid = live_detect_mod._windows(duration)
    _assert_windows_within_duration(edge, mid, duration)
    assert edge + mid
    assert [start for start, _length in edge + mid] == [0.0] * len(edge + mid)
    assert edge == expected_edge
    assert mid == expected_mid


@pytest.mark.requirement("TESTINFRA-13648")
@pytest.mark.parametrize("duration", [3.0, 8.0, 9.5])
def test_windows_short_mid_bounded(live_detect_mod, duration: float):
    """[if] duration is shorter than MID_S [then] every middle window lies inside [0, duration], [else stop]."""
    mid_s = live_detect_mod.CFG.MID_S
    assert duration < mid_s
    edge, mid = live_detect_mod._windows(duration)
    _assert_windows_within_duration(edge, mid, duration)


@pytest.mark.requirement("TESTINFRA-13648")
def test_windows_long_track_geometry_unchanged(live_detect_mod):
    """[if] the track is long enough for the baseline windows [then] edge and mid tuples keep the pre-fix geometry, [else stop]."""
    duration = 120.0
    edge, mid = live_detect_mod._windows(duration)
    assert edge == [(0.0, 20.0), (100.0, 20.0)]
    assert mid == [(31.0, 10.0), (55.0, 10.0), (79.0, 10.0)]


@pytest.mark.requirement("LIBRARY-HYGIENE-16081")
@pytest.mark.parametrize("duration", [5.0])
def test_windows_short_track_dedupes_clamped_intervals(live_detect_mod, duration: float):
    """[if] short windows repeat [then] each interval appears once, [else stop]."""
    edge_s = live_detect_mod.CFG.EDGE_S
    mid_s = live_detect_mod.CFG.MID_S
    assert duration < edge_s and duration < mid_s
    edge, mid = live_detect_mod._windows(duration)
    combined = edge + mid
    assert edge == [(0.0, 5.0)]
    assert mid == []
    for _start, length in combined:
        assert length > 0.0
    assert len(set(combined)) == len(combined)
    assert len(combined) == 1


@pytest.mark.requirement("LIBRARY-HYGIENE-16081")
def test_windows_zero_duration_omits_zero_length(live_detect_mod):
    """[if] duration is zero [then] no zero-length scoring windows are returned, [else stop]."""
    edge, mid = live_detect_mod._windows(0.0)
    assert edge == []
    assert mid == []


@pytest.mark.requirement("LIBRARY-HYGIENE-16081")
def test_score_file_decodes_each_unique_window_once(monkeypatch, tmp_path, live_detect_mod):
    """[if] short track dedupes windows [then] score_file decodes each unique window once, [else stop]."""
    audio = tmp_path / "short.mp3"
    audio.write_bytes(b"\x00")
    duration = 5.0
    recorded: list[tuple[float, float]] = []
    sr = live_detect_mod.CFG.SR

    def _decode(_path: str, start: float, length: float) -> np.ndarray:
        recorded.append((start, length))
        return np.zeros(sr, dtype=np.float32)

    monkeypatch.setattr(live_detect_mod, "_probe_duration", lambda _p: duration)
    monkeypatch.setattr(live_detect_mod, "_decode_window", _decode)
    result = live_detect_mod.score_file(_stub_model(live_detect_mod), str(audio))
    assert result.status == "ok"
    assert recorded == [(0.0, 5.0)]


def test_compacted_rewrite_is_lf_jsonl(tmp_path, live_detect_mod):
    cache = tmp_path / "cache.jsonl"
    lines = [
        _ok_line("/a.mp3"),
        json.dumps({"path": "/b.mp3", "status": "missing"}, separators=(",", ":")),
    ]
    cache.write_text("\n".join(lines) + "\n", encoding="utf-8")
    live_detect_mod._compact_cache(cache)
    raw = cache.read_bytes()
    assert b"\r" not in raw
    assert raw.endswith(b"\n")
    assert raw.count(b"\n") == 1


_REQ_LIB_HYGIENE = "LIBRARY-HYGIENE-16108"


@pytest.mark.requirement(_REQ_LIB_HYGIENE)
def test_paths_from_db_rejects_blob_file_path(tmp_path, live_detect_mod):
    """[if] a row stores a blob file_path [then] selection fails before Path, [else stop]."""
    db = tmp_path / "blob.db"
    _tracks_db_raw_file_path(db, [(None, sqlite3.Binary(b"\x00\xff"), None)])
    with pytest.raises(ValueError, match=r"blob\.db: tracks row \d+ has invalid file_path"):
        live_detect_mod._paths_from_db(str(db))


@pytest.mark.requirement(_REQ_LIB_HYGIENE)
def test_paths_from_db_rejects_numeric_file_path(tmp_path, live_detect_mod):
    """[if] a row stores a numeric file_path [then] selection fails before Path, [else stop]."""
    db = tmp_path / "numeric.db"
    _tracks_db_raw_file_path(db, [(None, 42, None)])
    with pytest.raises(ValueError, match=r"numeric\.db: tracks row \d+ has invalid file_path.* got int"):
        live_detect_mod._paths_from_db(str(db))


@pytest.mark.requirement(_REQ_LIB_HYGIENE)
def test_paths_from_db_accepts_non_empty_text_paths(tmp_path, live_detect_mod):
    """[if] all paths are non-empty text [then] selection returns them, [else stop]."""
    first = tmp_path / "a.mp3"
    second = tmp_path / "b.mp3"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    db = tmp_path / "text.db"
    _tracks_db(
        db,
        [
            ("hash-a", str(first), None),
            ("hash-b", str(second), None),
        ],
    )
    assert set(live_detect_mod._paths_from_db(str(db))) == {str(first), str(second)}


@pytest.mark.requirement(_REQ_LIB_HYGIENE)
def test_main_rejects_blob_db_path_before_model(monkeypatch, tmp_path, live_detect_mod):
    """[if] db has blob file_path [then] main fails before Model construction, [else stop]."""
    cache = tmp_path / "live.jsonl"
    db = tmp_path / "blob.db"
    _tracks_db_raw_file_path(db, [(None, sqlite3.Binary(b"path"), None)])
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--db", str(db), "--out", str(cache)])
    with pytest.raises(ValueError, match="invalid file_path"):
        live_detect_mod.main()
    assert built == []


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_compaction_fsyncs_file_before_rename_and_directory_after(tmp_path, live_detect_mod, monkeypatch):
    """[if] compaction succeeds [then] fsyncs precede return, [else stop]."""
    if live_detect_mod.sys.platform not in {"linux", "darwin"}:
        pytest.skip("UNAVAILABLE: POSIX directory fsync primitive")
    cache = tmp_path / "cache.jsonl"
    payload = _ok_line("/a.mp3") + "\n"
    cache.write_text(payload, encoding="utf-8")
    created: list[Path] = []
    events: list[str] = []
    real_mkstemp = live_detect_mod.tempfile.mkstemp
    real_fsync = live_detect_mod.os.fsync
    real_replace = Path.replace
    real_open = live_detect_mod.os.open
    real_close = live_detect_mod.os.close
    opened_directory_fds: list[int] = []
    fsynced_directory_fds: list[int] = []

    def recording_fsync(fd: int) -> None:
        mode = os.fstat(fd).st_mode
        if stat.S_ISREG(mode):
            expected = payload.encode("utf-8")
            assert os.fstat(fd).st_size == len(expected)
            assert len(created) == 1
            readable_fd = real_open(str(created[0]), os.O_RDONLY)
            try:
                assert os.read(readable_fd, len(expected) + 1) == expected
            finally:
                real_close(readable_fd)
            events.append("file_fsync")
        elif stat.S_ISDIR(mode):
            fsynced_directory_fds.append(fd)
            actual = os.fstat(fd)
            expected = os.stat(cache.parent)
            assert (actual.st_dev, actual.st_ino) == (expected.st_dev, expected.st_ino)
            events.append("directory_fsync")
        return real_fsync(fd)

    def recording_open(path: str, flags: int, mode: int = 0o777) -> int:
        fd = real_open(path, flags, mode)
        if Path(path) == cache.parent:
            opened_directory_fds.append(fd)
        return fd

    def recording_replace(source: Path, destination: Path) -> Path:
        events.append("rename")
        return real_replace(source, destination)

    def recording_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        created.append(Path(name))
        return fd, name

    monkeypatch.setattr(live_detect_mod.os, "fsync", recording_fsync)
    monkeypatch.setattr(live_detect_mod.os, "open", recording_open)
    monkeypatch.setattr(Path, "replace", recording_replace)
    monkeypatch.setattr(live_detect_mod.tempfile, "mkstemp", recording_mkstemp)
    assert live_detect_mod._compact_cache(cache) == {"/a.mp3"}
    assert events == ["file_fsync", "rename", "directory_fsync"]
    assert len(opened_directory_fds) == 1
    assert len(fsynced_directory_fds) == 1
    assert len(created) == 1
    assert not created[0].exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
@pytest.mark.parametrize("failure_stage", ["file_fsync", "rename"])
def test_compaction_precommit_failure_propagates_and_cleans_temp(
    tmp_path, live_detect_mod, monkeypatch, failure_stage: str
):
    """[if] precommit fails [then] compaction raises and keeps bytes, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    original = (_ok_line("/old.mp3") + "\n").encode("utf-8")
    cache.write_bytes(original)
    real_fsync = live_detect_mod.os.fsync
    real_replace = Path.replace
    directory_fsync_called = False
    file_fd: int | None = None

    def failing_fsync(fd: int) -> None:
        nonlocal directory_fsync_called, file_fd
        if failure_stage == "file_fsync" and stat.S_ISREG(os.fstat(fd).st_mode):
            file_fd = fd
            raise OSError("file fsync failed")
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            directory_fsync_called = True
        return real_fsync(fd)

    def failing_replace(source: Path, destination: Path) -> Path:
        if failure_stage == "rename":
            raise OSError("rename failed")
        return real_replace(source, destination)

    platform = live_detect_mod.sys.platform
    monkeypatch.setattr(live_detect_mod.os, "fsync", failing_fsync)
    if failure_stage == "rename":
        if platform in {"linux", "darwin"}:
            monkeypatch.setattr(Path, "replace", failing_replace)
        elif platform == "win32":

            def failing_move_file(*_args: object, **_kwargs: object) -> None:
                raise OSError("rename failed")

            monkeypatch.setattr(live_detect_mod, "_move_file_ex_windows", failing_move_file)
        else:
            pytest.skip(f"UNAVAILABLE: durable cache replacement unsupported on {platform!r}")
    else:
        monkeypatch.setattr(Path, "replace", failing_replace)
    with pytest.raises(OSError, match="failed"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == original
    assert not cache.with_suffix(cache.suffix + ".tmp").exists()
    assert not directory_fsync_called
    if file_fd is not None:
        with pytest.raises(OSError):
            os.fstat(file_fd)


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_compaction_flush_failure_propagates_and_closes_file(tmp_path, live_detect_mod, monkeypatch):
    """[if] replacement flush fails [then] compaction raises and closes the file, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    cache.write_text(_ok_line("/old.mp3") + "\n", encoding="utf-8")
    created: list[Path] = []
    temp_fds: set[int] = set()
    real_mkstemp = live_detect_mod.tempfile.mkstemp
    real_fdopen = live_detect_mod.os.fdopen
    handles: list[object] = []

    class FlushFailure:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def write(self, data: str) -> int:
            return self.handle.write(data)

        def flush(self) -> None:
            raise OSError("file flush failed")

        def fileno(self) -> int:
            return self.handle.fileno()

    def recording_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        created.append(Path(name))
        temp_fds.add(fd)
        return fd, name

    def failing_fdopen(fd: int, *args, **kwargs):
        handle = real_fdopen(fd, *args, **kwargs)
        if fd in temp_fds:
            handles.append(handle)
            return FlushFailure(handle)
        return handle

    monkeypatch.setattr(live_detect_mod.tempfile, "mkstemp", recording_mkstemp)
    monkeypatch.setattr(live_detect_mod.os, "fdopen", failing_fdopen)
    with pytest.raises(OSError, match="file flush failed"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_text(encoding="utf-8") == _ok_line("/old.mp3") + "\n"
    assert len(created) == 1
    assert not created[0].exists()
    assert handles and handles[0].closed


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
@pytest.mark.parametrize("failure_stage", ["open", "fsync"])
def test_directory_commit_failure_keeps_replacement_and_closes_descriptor(
    tmp_path, live_detect_mod, monkeypatch, failure_stage: str
):
    """[if] directory commit fails [then] replacement stays and descriptors close, [else stop]."""
    if live_detect_mod.sys.platform not in {"linux", "darwin"}:
        pytest.skip("UNAVAILABLE: POSIX directory fsync primitive")
    cache = tmp_path / "cache.jsonl"
    payload = _ok_line("/retained.mp3") + "\n"
    cache.write_text(payload, encoding="utf-8")
    opened: list[int] = []
    closed: list[int] = []
    real_open = live_detect_mod.os.open
    real_close = live_detect_mod.os.close
    real_fsync = live_detect_mod.os.fsync

    def recording_open(path: str, flags: int, mode: int = 0o777) -> int:
        if failure_stage == "open" and Path(path) == tmp_path:
            raise OSError("directory open failed")
        fd = real_open(path, flags, mode)
        if Path(path) == tmp_path:
            opened.append(fd)
        return fd

    def recording_close(fd: int) -> None:
        if fd in opened:
            closed.append(fd)
        return real_close(fd)

    def failing_directory_fsync(fd: int) -> None:
        if failure_stage == "fsync" and fd in opened:
            raise OSError("directory fsync failed")
        return real_fsync(fd)

    monkeypatch.setattr(live_detect_mod.os, "open", recording_open)
    monkeypatch.setattr(live_detect_mod.os, "close", recording_close)
    monkeypatch.setattr(live_detect_mod.os, "fsync", failing_directory_fsync)
    with pytest.raises(OSError, match=f"directory {failure_stage} failed"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_text(encoding="utf-8") == payload
    assert opened == closed
    assert not cache.with_suffix(cache.suffix + ".tmp").exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_all_retry_rows_compact_to_empty_file(tmp_path, live_detect_mod, monkeypatch):
    """[if] all rows need retry [then] cache is empty with no paths, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    cache.write_text(
        json.dumps({"path": "/missing.mp3", "status": "missing"})
        + "\n"
        + json.dumps({"path": "/decode.mp3", "status": "decode_error"})
        + "\n",
        encoding="utf-8",
    )
    created: list[Path] = []
    events: list[tuple[str, bytes | None]] = []
    real_mkstemp = live_detect_mod.tempfile.mkstemp
    real_fsync = live_detect_mod.os.fsync
    real_open = live_detect_mod.os.open
    real_close = live_detect_mod.os.close

    def recording_fsync(fd: int) -> None:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            assert len(created) == 1
            readable_fd = real_open(str(created[0]), os.O_RDONLY)
            try:
                events.append(("file", os.read(readable_fd, 1)))
            finally:
                real_close(readable_fd)
        else:
            events.append(("directory", None))
        return real_fsync(fd)

    def recording_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        created.append(Path(name))
        return fd, name

    monkeypatch.setattr(live_detect_mod.os, "fsync", recording_fsync)
    monkeypatch.setattr(live_detect_mod.tempfile, "mkstemp", recording_mkstemp)
    platform = live_detect_mod.sys.platform
    assert live_detect_mod._compact_cache(cache) == set()
    assert cache.read_bytes() == b""
    if platform in {"linux", "darwin"}:
        expected_events: list[tuple[str, bytes | None]] = [("file", b""), ("directory", None)]
    elif platform == "win32":
        expected_events = [("file", b"")]
    else:
        pytest.skip(f"UNAVAILABLE: durable cache replacement unsupported on {platform!r}")
    assert events == expected_events
    assert len(created) == 1
    assert not created[0].exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_windows_replacement_uses_write_through_move_file_binding(tmp_path, live_detect_mod):
    """[if] Windows replacement is selected [then] durable flags are used, [else stop]."""
    source = tmp_path / "cache.jsonl.tmp"
    destination = tmp_path / "cache.jsonl"
    calls: list[tuple[str, str, int]] = []

    def move_file(source_path: str, destination_path: str, flags: int) -> None:
        calls.append((source_path, destination_path, flags))

    live_detect_mod._commit_cache_replacement(
        source,
        destination,
        platform_name="win32",
        windows_move_file=move_file,
    )
    assert calls == [
        (
            str(source.absolute()),
            str(destination.absolute()),
            live_detect_mod._MOVEFILE_REPLACE_EXISTING | live_detect_mod._MOVEFILE_WRITE_THROUGH,
        )
    ]


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_windows_replacement_binding_error_propagates(tmp_path, live_detect_mod):
    """[if] Windows binding fails [then] its error propagates, [else stop]."""
    source = tmp_path / "cache.jsonl.tmp"
    destination = tmp_path / "cache.jsonl"

    def fail_move_file(source_path: str, destination_path: str, flags: int) -> None:
        raise OSError("native replacement failed")

    with pytest.raises(OSError, match="native replacement failed"):
        live_detect_mod._move_file_ex_windows(
            source,
            destination,
            live_detect_mod._MOVEFILE_REPLACE_EXISTING | live_detect_mod._MOVEFILE_WRITE_THROUGH,
            win_dll=types.SimpleNamespace(MoveFileExW=fail_move_file),
            get_last_error=lambda: 0,
        )


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_windows_binding_declares_wide_args_bool_and_propagates_native_error(tmp_path, live_detect_mod):
    """[if] MoveFileExW fails [then] the wrapper preserves Win32 binding and error behavior, [else stop]."""
    source = tmp_path / "cache.jsonl.tmp"
    destination = tmp_path / "cache.jsonl"
    calls: list[tuple[str, str, int]] = []

    class FakeMoveFileExW:
        argtypes = None
        restype = None

        def __call__(self, source_path: str, destination_path: str, flags: int) -> bool:
            calls.append((source_path, destination_path, flags))
            return False

    binding = FakeMoveFileExW()
    native_error = OSError("native MoveFileExW error")
    with pytest.raises(OSError) as raised:
        live_detect_mod._move_file_ex_windows(
            source,
            destination,
            live_detect_mod._MOVEFILE_REPLACE_EXISTING | live_detect_mod._MOVEFILE_WRITE_THROUGH,
            win_dll=types.SimpleNamespace(MoveFileExW=binding),
            get_last_error=lambda: 5,
            win_error=lambda _code: native_error,
        )
    assert raised.value is native_error
    assert binding.argtypes == [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    assert binding.restype is wintypes.BOOL
    assert calls == [
        (
            str(source.absolute()),
            str(destination.absolute()),
            live_detect_mod._MOVEFILE_REPLACE_EXISTING | live_detect_mod._MOVEFILE_WRITE_THROUGH,
        )
    ]


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_windows_compaction_replacement_failure_cleans_temp(tmp_path, live_detect_mod, monkeypatch):
    """[if] Windows replacement fails [then] compaction keeps original bytes and cleans temp, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    original = (_ok_line("/old.mp3") + "\n").encode("utf-8")
    cache.write_bytes(original)

    def fail_move_file(*_args, **_kwargs) -> None:
        raise OSError("Windows replacement failed")

    monkeypatch.setattr(live_detect_mod.sys, "platform", "win32")
    monkeypatch.setattr(live_detect_mod, "_move_file_ex_windows", fail_move_file)
    with pytest.raises(OSError, match="Windows replacement failed"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == original
    assert not cache.with_suffix(cache.suffix + ".tmp").exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16109")
def test_main_propagates_compaction_durability_failure_before_progress(tmp_path, live_detect_mod, monkeypatch, capsys):
    """[if] compaction fails [then] main stops before progress, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    cache.write_text(_ok_line("/a.mp3") + "\n", encoding="utf-8")
    model_constructed = False

    real_fsync = live_detect_mod.os.fsync

    def fail_file_fsync(fd: int) -> None:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("durability failed")
        return real_fsync(fd)

    def fail_model() -> None:
        nonlocal model_constructed
        model_constructed = True
        raise AssertionError("model should not be constructed")

    monkeypatch.setattr(live_detect_mod.os, "fsync", fail_file_fsync)
    monkeypatch.setattr(live_detect_mod, "Model", fail_model)
    monkeypatch.setattr(
        live_detect_mod.sys,
        "argv",
        ["live_detect", "--paths", "/a.mp3", "--out", str(cache)],
    )
    with pytest.raises(OSError, match="durability failed"):
        live_detect_mod.main()
    assert not model_constructed
    assert "paths," not in capsys.readouterr().out


@pytest.mark.requirement("TESTINFRA-14282")
def test_paths_from_db_prefers_on_disk_copy_for_duplicate_hash(tmp_path, live_detect_mod):
    """[if] duplicate hashes mix absent and on-disk paths [then] on-disk path wins, [else stop]."""
    missing = tmp_path / "gone.mp3"
    present = tmp_path / "live.mp3"
    present.write_bytes(b"x")
    db = tmp_path / "tracks.db"
    _tracks_db(
        db,
        [
            ("same-hash", str(missing), None),
            ("same-hash", str(present), None),
        ],
    )
    assert live_detect_mod._paths_from_db(str(db)) == [str(present)]


@pytest.mark.requirement("TESTINFRA-14282")
def test_paths_from_db_returns_both_distinct_hashes(tmp_path, live_detect_mod):
    """[if] distinct hashes each have on-disk files [then] both paths are returned, [else stop]."""
    first = tmp_path / "a.mp3"
    second = tmp_path / "b.mp3"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    db = tmp_path / "tracks.db"
    _tracks_db(
        db,
        [
            ("hash-a", str(first), None),
            ("hash-b", str(second), None),
        ],
    )
    assert set(live_detect_mod._paths_from_db(str(db))) == {str(first), str(second)}


@pytest.mark.requirement("TESTINFRA-14282")
def test_paths_from_db_excludes_deleted_tracks(tmp_path, live_detect_mod):
    """[if] deleted tracks remain in the table [then] they are omitted from paths, [else stop]."""
    active = tmp_path / "active.mp3"
    tomb = tmp_path / "deleted.mp3"
    active.write_bytes(b"a")
    tomb.write_bytes(b"b")
    db = tmp_path / "tracks.db"
    _tracks_db(
        db,
        [
            ("hash-live", str(active), None),
            ("hash-dead", str(tomb), "2026-11-01T00:00:00Z"),
        ],
    )
    assert live_detect_mod._paths_from_db(str(db)) == [str(active)]


@pytest.mark.requirement("TESTINFRA-14282")
def test_paths_from_db_orders_representatives_by_hash_then_path(tmp_path, live_detect_mod):
    """[if] hashes and paths vary [then] return ordered representatives, [else stop]."""
    for name in ("c.mp3", "b-z.mp3", "b-m.mp3", "b-a.mp3", "a.mp3"):
        (tmp_path / name).write_bytes(b"x")
    rows: list[tuple[str | None, str, str | None]] = [
        ("hash-c", str(tmp_path / "c.mp3"), None),
        ("hash-b", str(tmp_path / "b-z.mp3"), None),
        ("hash-b", str(tmp_path / "b-m.mp3"), None),
        ("hash-b", str(tmp_path / "b-a.mp3"), None),
        ("hash-a", str(tmp_path / "a.mp3"), None),
    ]
    expected = [str(tmp_path / "a.mp3"), str(tmp_path / "b-a.mp3"), str(tmp_path / "c.mp3")]
    reverse_db = tmp_path / "reverse.db"
    forward_db = tmp_path / "forward.db"
    _tracks_db(reverse_db, rows)
    _tracks_db(forward_db, list(reversed(rows)))
    runs = [live_detect_mod._paths_from_db(str(reverse_db)) for _ in range(3)]
    assert runs == [expected] * 3
    assert live_detect_mod._paths_from_db(str(forward_db)) == expected


@pytest.mark.requirement("LIBRARY-HYGIENE-16110")
def test_paths_from_db_skips_blank_file_paths(tmp_path, live_detect_mod):
    """[if] active rows have empty or whitespace-only file paths [then] only the real file path is selected, [else stop]."""
    real = tmp_path / "real.mp3"
    real.write_bytes(b"a")
    db = tmp_path / "tracks.db"
    _tracks_db(
        db,
        [
            ("hash-empty", "", None),
            ("hash-space", " \t\n", None),
            (None, "", None),
            ("", "   ", None),
            ("hash-real", str(real), None),
        ],
    )
    assert live_detect_mod._paths_from_db(str(db)) == [str(real)]


@pytest.mark.requirement("TESTINFRA-14309")
def test_main_skips_model_when_db_yields_no_paths(monkeypatch, tmp_path, live_detect_mod):
    """[if] db selection yields no paths [then] main exits without Model construction, [else stop]."""
    cache = tmp_path / "live.jsonl"
    db = tmp_path / "state.db"
    db.write_bytes(b"")
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "_paths_from_db", lambda _db: [])
    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--db", str(db), "--out", str(cache)])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()
    assert exited.value.code == 0
    assert built == []


@pytest.mark.requirement("TESTINFRA-14309")
def test_main_skips_model_when_every_path_cached_ok(monkeypatch, tmp_path, live_detect_mod):
    """[if] every path is cached ok [then] main exits without Model construction, [else stop]."""
    path = "/cached.mp3"
    cache = tmp_path / "live.jsonl"
    cache.write_text(_ok_line(path) + "\n", encoding="utf-8")
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", path, "--out", str(cache)])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()
    assert exited.value.code == 0
    assert built == []


@pytest.mark.requirement("LIBRARY-HYGIENE-16106")
@pytest.mark.parametrize("target_exists", [True, False], ids=["existing", "dangling"])
def test_main_rejects_symlink_cache_target_before_model(monkeypatch, tmp_path, live_detect_mod, target_exists: bool):
    """[if] a cache target is a symlink [then] main refuses before model startup, [else stop]."""
    target = tmp_path / "target.jsonl"
    original = b"not json\n"
    if target_exists:
        target.write_bytes(original)
    cache = tmp_path / "live.jsonl"
    _symlink(cache, target)
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", "/uncached.mp3", "--out", str(cache)])
    with pytest.raises(ValueError, match=r"live\.jsonl: symlink"):
        live_detect_mod.main()

    assert built == []
    assert cache.is_symlink()
    assert cache.readlink() == target
    assert target.exists() is target_exists
    if target_exists:
        assert target.read_bytes() == original
    assert not cache.with_suffix(".jsonl.tmp").exists()


@pytest.mark.requirement("LIBRARY-HYGIENE-16106")
def test_main_rejects_symlink_introduced_before_append(monkeypatch, tmp_path, live_detect_mod):
    """[if] append target is a symlink [then] main refuses without scoring, [else stop]."""
    cache = tmp_path / "live.jsonl"
    target = tmp_path / "target.jsonl"
    original = b"sentinel\n"
    target.write_bytes(original)
    events: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            events.append("model")
            _symlink(cache, target)

    def score_file(_model, _path: str):
        events.append("score")
        raise AssertionError("score_file must not run after the append guard")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(live_detect_mod, "score_file", score_file)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", "/uncached.mp3", "--out", str(cache)])
    with pytest.raises(ValueError, match=r"live\.jsonl: symlink"):
        live_detect_mod.main()

    assert events == ["model"]
    assert cache.is_symlink()
    assert cache.readlink() == target
    assert target.read_bytes() == original
    assert not cache.with_suffix(".jsonl.tmp").exists()


@pytest.mark.requirement("TESTINFRA-14309")
def test_main_loads_model_before_score_when_uncached(monkeypatch, tmp_path, live_detect_mod):
    """[if] one path is uncached [then] Model is constructed before score_file, [else stop]."""
    cache = tmp_path / "live.jsonl"
    uncached = "/todo.mp3"
    events: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            events.append("model")

    def stub_score(_model, path: str):
        events.append("score")
        return live_detect_mod.Result(path, "missing")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(live_detect_mod, "score_file", stub_score)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", uncached, "--out", str(cache)])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()
    assert exited.value.code == 0
    assert events == ["model", "score"]
    assert json.loads(cache.read_text(encoding="utf-8")) == {
        "path": uncached,
        "status": "missing",
    }


@pytest.mark.requirement("LIBHYG-16401")
@pytest.mark.parametrize(
    "result_status",
    ["ok", "missing"],
    ids=["ok", "retryable"],
)
def test_main_schedules_duplicate_paths_once(monkeypatch, tmp_path, live_detect_mod, result_status: str):
    """[if] explicit paths repeat [then] each is scored and appended once, [else stop]."""
    cache = tmp_path / "live.jsonl"
    paths = [str(tmp_path / name) for name in ("b.mp3", "a.mp3", "b.mp3", "c.mp3", "a.mp3")]
    calls: list[str] = []

    class StubModel:
        pass

    def stub_score(_model, path: str):
        calls.append(path)
        if result_status == "ok":
            return live_detect_mod.Result(path, "ok", "studio", 0.0, 0.0, 0.0, 1.0)
        return live_detect_mod.Result(path, "missing")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(live_detect_mod, "score_file", stub_score)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", *paths, "--out", str(cache)])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    expected = [paths[0], paths[1], paths[3]]
    assert exited.value.code == 0
    assert calls == expected
    rows = [json.loads(line) for line in cache.read_text(encoding="utf-8").splitlines()]
    assert [row["path"] for row in rows] == expected
    assert len(rows) == len(expected)


@pytest.mark.requirement("LIBHYG-16401")
def test_main_retains_distinct_path_order(monkeypatch, tmp_path, live_detect_mod):
    """[if] explicit paths differ [then] their input order is retained, [else stop]."""
    cache = tmp_path / "live.jsonl"
    paths = [str(tmp_path / name) for name in ("c.mp3", "a.mp3", "b.mp3")]
    calls: list[str] = []

    class StubModel:
        pass

    def stub_score(_model, path: str):
        calls.append(path)
        return live_detect_mod.Result(path, "missing")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(live_detect_mod, "score_file", stub_score)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", *paths, "--out", str(cache)])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    rows = [json.loads(line) for line in cache.read_text(encoding="utf-8").splitlines()]
    assert exited.value.code == 0
    assert calls == paths
    assert [row["path"] for row in rows] == paths


@pytest.mark.requirement("LIBHYG-16401")
@pytest.mark.parametrize(
    ("paths", "expected_calls", "expected_rows", "expected_models"),
    [
        (["cached.mp3", "cached.mp3"], [], ["cached.mp3"], 0),
        (
            ["cached.mp3", "fresh-b.mp3", "fresh-a.mp3", "cached.mp3", "fresh-b.mp3"],
            ["fresh-b.mp3", "fresh-a.mp3"],
            ["cached.mp3", "fresh-b.mp3", "fresh-a.mp3"],
            1,
        ),
    ],
    ids=["all-cached", "mixed"],
)
def test_main_skips_repeated_cached_ok_path(
    monkeypatch,
    tmp_path,
    live_detect_mod,
    paths: list[str],
    expected_calls: list[str],
    expected_rows: list[str],
    expected_models: int,
):
    """[if] repeated paths are cached ok [then] they are not rescored or appended, [else stop]."""
    cache = tmp_path / "live.jsonl"
    paths = [str(tmp_path / path) for path in paths]
    expected_calls = [str(tmp_path / path) for path in expected_calls]
    expected_rows = [str(tmp_path / path) for path in expected_rows]
    cached = str(tmp_path / "cached.mp3")
    original = _ok_line(cached) + "\n"
    cache.write_text(original, encoding="utf-8", newline="\n")
    calls: list[str] = []
    models: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            models.append("model")

    def stub_score(_model, path: str):
        calls.append(path)
        return live_detect_mod.Result(path, "missing")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(live_detect_mod, "score_file", stub_score)
    monkeypatch.setattr(
        sys,
        "argv",
        ["live_detect", "--paths", *paths, "--out", str(cache)],
    )
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    assert exited.value.code == 0
    assert calls == expected_calls
    assert len(models) == expected_models
    rows = [json.loads(line) for line in cache.read_text(encoding="utf-8").splitlines()]
    assert [row["path"] for row in rows] == expected_rows
    assert [row["path"] for row in rows].count(cached) == 1
    assert rows[0] == _ok_row(cached)


@pytest.mark.requirement("PLATFORM-16086")
def test_main_rejects_missing_output_parent_before_model(monkeypatch, capsys, tmp_path, live_detect_mod):
    """[if] output parent is absent [then] main exits before Model construction, [else stop]."""
    output_parent = tmp_path / "absent"
    output = output_parent / "live.jsonl"
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(
        sys,
        "argv",
        ["live_detect", "--paths", str(tmp_path / "missing.mp3"), "--out", str(output)],
    )
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    assert exited.value.code == 2
    error = capsys.readouterr().err
    assert str(output_parent) in error
    assert "does not exist" in error
    assert built == []
    assert not output_parent.exists()
    assert not output.exists()


@pytest.mark.requirement("PLATFORM-16086")
def test_main_rejects_file_output_parent_before_model(monkeypatch, capsys, tmp_path, live_detect_mod):
    """[if] output parent is a regular file [then] main exits before Model construction, [else stop]."""
    output_parent = tmp_path / "parent-file"
    sentinel = b"keep this file"
    output_parent.write_bytes(sentinel)
    output = output_parent / "live.jsonl"
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(
        sys,
        "argv",
        ["live_detect", "--paths", str(tmp_path / "missing.mp3"), "--out", str(output)],
    )
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    assert exited.value.code == 2
    error = capsys.readouterr().err
    assert str(output_parent) in error
    assert "not a directory" in error
    assert built == []
    assert output_parent.read_bytes() == sentinel
    assert not output.exists()


@pytest.mark.requirement("PLATFORM-16086")
def test_main_accepts_existing_output_parent_and_writes_missing_row(monkeypatch, tmp_path, live_detect_mod):
    """[if] output parent exists [then] main writes a missing row after Model construction, [else stop]."""
    output_parent = tmp_path / "nested" / "output"
    output_parent.mkdir(parents=True)
    output = output_parent / "live.jsonl"
    missing = tmp_path / "missing.mp3"
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", str(missing), "--out", str(output)])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    assert exited.value.code == 0
    assert built == ["model"]
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "path": str(missing),
        "status": "missing",
    }


@pytest.mark.requirement("PLATFORM-16086")
def test_main_accepts_relative_output_filename(monkeypatch, tmp_path, live_detect_mod):
    """[if] output is a bare filename [then] main uses the current directory, [else stop]."""
    monkeypatch.chdir(tmp_path)
    built: list[str] = []

    class StubModel:
        def __init__(self) -> None:
            built.append("model")

    monkeypatch.setattr(live_detect_mod, "Model", StubModel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", "missing.mp3", "--out", "live.jsonl"])
    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    assert exited.value.code == 0
    assert built == ["model"]
    assert json.loads((tmp_path / "live.jsonl").read_text(encoding="utf-8"))["status"] == "missing"


@pytest.mark.requirement("TESTINFRA-14279")
def test_verdict_live_at_live_edge_threshold(live_detect_mod):
    """[if] edge share equals LIVE_EDGE [then] verdict is live, [else stop]."""
    cfg = live_detect_mod.CFG
    assert live_detect_mod._verdict(cfg.LIVE_EDGE, 0.0) == "live"


@pytest.mark.requirement("TESTINFRA-14279")
def test_verdict_likely_at_likely_edge_below_live_edge(live_detect_mod):
    """[if] edge share equals LIKELY_EDGE below LIVE_EDGE [then] verdict is likely, [else stop]."""
    cfg = live_detect_mod.CFG
    assert cfg.LIKELY_EDGE < cfg.LIVE_EDGE
    assert live_detect_mod._verdict(cfg.LIKELY_EDGE, 0.0) == "likely"


@pytest.mark.requirement("TESTINFRA-14279")
def test_verdict_likely_when_only_mid_share_hits_likely_mid(live_detect_mod):
    """[if] only middle share equals LIKELY_MID [then] verdict is likely, [else stop]."""
    cfg = live_detect_mod.CFG
    below_likely_edge = max(0.0, cfg.LIKELY_EDGE - 0.01)
    assert live_detect_mod._verdict(below_likely_edge, cfg.LIKELY_MID) == "likely"


@pytest.mark.requirement("TESTINFRA-14279")
def test_verdict_studio_when_both_shares_below_likely_thresholds(live_detect_mod):
    """[if] both shares are below likely thresholds [then] verdict is studio, [else stop]."""
    cfg = live_detect_mod.CFG
    edge = max(0.0, cfg.LIKELY_EDGE - 0.01)
    mid = max(0.0, cfg.LIKELY_MID - 0.01)
    assert edge < cfg.LIKELY_EDGE
    assert mid < cfg.LIKELY_MID
    assert live_detect_mod._verdict(edge, mid) == "studio"


@pytest.mark.parametrize("group", ["edge", "middle"])
@pytest.mark.parametrize("include_empty", [False, True])
def test_share_aggregates_frame_weighted_across_windows(live_detect_mod, group: str, include_empty: bool):
    """[if] windows have unequal frame counts [then] _share weights every frame, [else stop]."""
    threshold = live_detect_mod.CFG.FRAME_THRESHOLD
    # Deliberately synthesized unit inputs make the unequal frame counts explicit.
    if group == "edge":
        windows = [np.array([0.9]), np.array([0.1, threshold, 0.1])]
        expected_share, expected_peak = 1 / 4, 0.9
    else:
        windows = [np.array([0.8]), np.array([0.1, threshold, 0.1]), np.array([0.1])]
        expected_share, expected_peak = 1 / 5, 0.8
    if include_empty:
        windows.append(np.array([]))

    share, peak = live_detect_mod._share(windows)

    assert share == pytest.approx(expected_share)
    assert peak == pytest.approx(expected_peak)


@pytest.mark.parametrize("case", ["no_windows", "empty_window", "no_crossings"])
def test_share_handles_empty_and_non_crossing_frames(live_detect_mod, case: str):
    """[if] no crowd frames are present [then] _share returns zero metrics, [else stop]."""
    threshold = live_detect_mod.CFG.FRAME_THRESHOLD
    # Deliberately synthesized unit inputs cover absent and non-crossing frames.
    windows = {
        "no_windows": [],
        "empty_window": [np.array([])],
        "no_crossings": [np.array([]), np.array([threshold, 0.1])],
    }[case]
    expected_peak = threshold if case == "no_crossings" else 0.0

    share, peak = live_detect_mod._share(windows)

    assert share == pytest.approx(0.0)
    assert peak == pytest.approx(expected_peak)


def test_score_file_ffprobe_failure_is_decode_error_without_verdict(tmp_path, live_detect_mod, monkeypatch):
    """[if] ffprobe fails for an existing path [then] decode_error row has no verdict, [else stop]."""
    audio = tmp_path / "exists.mp3"
    audio.write_bytes(b"\x00")
    monkeypatch.setattr(
        live_detect_mod,
        "_probe_duration",
        lambda _path: (_ for _ in ()).throw(subprocess.CalledProcessError(1, "ffprobe")),
    )
    result = live_detect_mod.score_file(MagicMock(), str(audio))
    assert result.status == "decode_error"
    assert result.verdict is None


def test_score_file_decode_window_failure_is_decode_error_without_verdict(tmp_path, live_detect_mod, monkeypatch):
    """[if] one decode window fails [then] decode_error row has no verdict, [else stop]."""
    audio = tmp_path / "exists.mp3"
    audio.write_bytes(b"\x00")
    monkeypatch.setattr(live_detect_mod, "_probe_duration", lambda _path: 120.0)
    monkeypatch.setattr(
        live_detect_mod,
        "_decode_window",
        lambda _path, _start, _length: (_ for _ in ()).throw(subprocess.CalledProcessError(1, "ffmpeg")),
    )
    result = live_detect_mod.score_file(MagicMock(), str(audio))
    assert result.status == "decode_error"
    assert result.verdict is None


def test_score_file_decode_error_text_is_bounded(tmp_path, live_detect_mod, monkeypatch):
    """[if] decode failure includes tool output [then] stored error text is bounded, [else stop]."""
    audio = tmp_path / "exists.mp3"
    audio.write_bytes(b"\x00")
    long_tail = "x" * 500

    def fail_probe(_path: str) -> float:
        raise subprocess.CalledProcessError(1, "ffprobe", stderr=long_tail)

    monkeypatch.setattr(live_detect_mod, "_probe_duration", fail_probe)
    result = live_detect_mod.score_file(MagicMock(), str(audio))
    assert result.status == "decode_error"
    assert result.error is not None
    assert len(result.error) <= 200


def _write_yamnet_class_map_csv(tmp_path: Path, display_names: list[str]) -> Path:
    csv_path = tmp_path / "yamnet_class_map.csv"
    lines = ["index,mid,display_name"]
    for index, name in enumerate(display_names):
        lines.append(f'{index},/m/test{index},"{name}"' if "," in name else f"{index},/m/test{index},{name}")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return csv_path


def _install_fake_tensorflow_hub(
    monkeypatch: pytest.MonkeyPatch,
    live_detect_mod,
    class_map_csv: Path,
) -> list[str]:
    load_urls: list[str] = []

    class _ClassMapPath:
        def numpy(self) -> object:
            class _Arr:
                def decode(self) -> str:
                    return str(class_map_csv)

            return _Arr()

    class _FakeNet:
        def class_map_path(self) -> _ClassMapPath:
            return _ClassMapPath()

    fake_hub = types.ModuleType("tensorflow_hub")

    def load(url: str) -> _FakeNet:
        load_urls.append(url)
        return _FakeNet()

    fake_hub.load = load
    monkeypatch.setitem(sys.modules, "tensorflow_hub", fake_hub)
    return load_urls


def test_model_raises_when_class_map_lacks_applause(monkeypatch, tmp_path, live_detect_mod):
    names = [
        "Speech",
        *[c for c in live_detect_mod.CFG.CROWD_CLASSES if c != "Applause"],
        "Music",
    ]
    csv_path = _write_yamnet_class_map_csv(tmp_path, names)
    _install_fake_tensorflow_hub(monkeypatch, live_detect_mod, csv_path)
    with pytest.raises(RuntimeError, match=r"YAMNet class map lacks") as exc:
        live_detect_mod.Model()
    assert "Applause" in str(exc.value)


def test_model_raises_when_class_map_lacks_multiple_crowd_classes(monkeypatch, tmp_path, live_detect_mod):
    names = [c for c in live_detect_mod.CFG.CROWD_CLASSES if c not in ("Applause", "Crowd")]
    csv_path = _write_yamnet_class_map_csv(tmp_path, names)
    _install_fake_tensorflow_hub(monkeypatch, live_detect_mod, csv_path)
    with pytest.raises(RuntimeError, match=r"YAMNet class map lacks") as exc:
        live_detect_mod.Model()
    msg = str(exc.value)
    assert "Applause" in msg
    assert "Crowd" in msg


def test_model_builds_crowd_idx_when_class_map_complete(monkeypatch, tmp_path, live_detect_mod):
    names = ["Speech", *list(live_detect_mod.CFG.CROWD_CLASSES), "Music"]
    csv_path = _write_yamnet_class_map_csv(tmp_path, names)
    load_urls = _install_fake_tensorflow_hub(monkeypatch, live_detect_mod, csv_path)
    model = live_detect_mod.Model()
    expected = [names.index(c) for c in live_detect_mod.CFG.CROWD_CLASSES]
    assert model.crowd_idx == expected
    assert load_urls == [live_detect_mod.CFG.MODEL_URL]


def _crowd_model() -> object:
    """Every window scores one crowd frame (0.9) and one quiet frame (0.0)."""

    class _CrowdModel:
        def crowd_frames(self, _wav: np.ndarray) -> np.ndarray:
            return np.array([0.9, 0.0], dtype=np.float32)

    return _CrowdModel()


@pytest.mark.requirement("LIBHYG-16121")
@pytest.mark.parametrize("stage", ["probe", "decode"])
def test_score_file_os_error_is_bounded_decode_error(tmp_path, live_detect_mod, monkeypatch, stage: str):
    """[if] probing or decoding raises an OSError [then] score_file returns decode_error with bounded error text, [else stop]."""
    audio = tmp_path / "locked.mp3"
    audio.write_bytes(b"\x00")

    def refuse(*_args: object) -> object:
        raise PermissionError(13, "Permission denied " + "y" * 500, str(audio))

    monkeypatch.setattr(live_detect_mod, "_probe_duration", refuse if stage == "probe" else lambda _p: 120.0)
    if stage == "decode":
        monkeypatch.setattr(live_detect_mod, "_decode_window", refuse)
    result = live_detect_mod.score_file(MagicMock(), str(audio))
    assert result.status == "decode_error"
    assert result.verdict is None
    assert result.error is not None and "Permission denied" in result.error
    assert len(result.error) <= 200


@pytest.mark.requirement("LIBHYG-16121")
def test_score_file_ffmpeg_not_launchable_is_decode_error(tmp_path, live_detect_mod, monkeypatch):
    """[if] ffmpeg cannot be launched during a score [then] score_file returns decode_error with no verdict, [else stop]."""
    audio = tmp_path / "exists.mp3"
    audio.write_bytes(b"\x00")

    def no_ffmpeg(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError(2, "No such file or directory", "ffmpeg")

    monkeypatch.setattr(live_detect_mod, "_probe_duration", lambda _p: 120.0)
    monkeypatch.setattr(subprocess, "run", no_ffmpeg)
    result = live_detect_mod.score_file(MagicMock(), str(audio))
    assert result.status == "decode_error"
    assert result.verdict is None
    assert result.edge_share is None


@pytest.mark.requirement("LIBHYG-16121")
def test_valid_score_after_an_os_failure_keeps_its_verdict_and_metrics(tmp_path, live_detect_mod, monkeypatch):
    """[if] a valid score follows an OS failure in the same batch [then] its verdict and metrics are unchanged, [else stop]."""
    locked = tmp_path / "locked.mp3"
    good = tmp_path / "good.mp3"
    locked.write_bytes(b"\x00")
    good.write_bytes(b"\x00")
    sr = live_detect_mod.CFG.SR

    def probe(path: str) -> float:
        if path == str(locked):
            raise PermissionError(13, "Permission denied", path)
        return 120.0

    monkeypatch.setattr(live_detect_mod, "_probe_duration", probe)
    monkeypatch.setattr(live_detect_mod, "_decode_window", lambda _p, _s, _n: np.zeros(sr, dtype=np.float32))
    model = _crowd_model()
    rows = [live_detect_mod.score_file(model, str(path)) for path in (locked, good)]
    assert rows[0].status == "decode_error"
    assert asdict(rows[1]) == {
        "path": str(good),
        "status": "ok",
        "verdict": "live",
        "edge_share": 0.5,
        "mid_share": 0.5,
        "peak": 0.9,
        "duration_s": 120.0,
        "error": None,
    }


def _stub_model(mod) -> object:
    """Minimal model stand-in: under-one-second windows score empty; longer windows get quiet frames."""

    class _StubModel:
        def crowd_frames(self, wav: np.ndarray) -> np.ndarray:
            if wav.size < mod.CFG.SR:
                return np.zeros(0, dtype=np.float32)
            return np.array([0.0, 0.0], dtype=np.float32)

    return _StubModel()


def _production_model_with_fake_net(mod) -> tuple[object, MagicMock]:
    """Real Model.crowd_frames with a fake net so TensorFlow is never loaded."""
    Model = mod.Model
    CFG = mod.CFG
    n_classes = len(CFG.CROWD_CLASSES)
    fake_scores = np.array([[0.1] * n_classes, [0.2] * n_classes], dtype=np.float32)

    class _Scores:
        def numpy(self) -> np.ndarray:
            return fake_scores

    model = Model.__new__(Model)
    fake_net = MagicMock(return_value=(_Scores(), None, None))
    model.net = fake_net
    model.crowd_idx = list(range(n_classes))
    return model, fake_net


def test_crowd_frames_shorter_than_one_second_suppresses_without_net(live_detect_mod):
    """[if] audio under one second [then] crowd_frames is empty and net uncalled, [else stop]."""
    model, fake_net = _production_model_with_fake_net(live_detect_mod)
    wav = np.zeros(live_detect_mod.CFG.SR - 1, dtype=np.float32)
    frames = model.crowd_frames(wav)
    assert frames.size == 0
    assert frames.dtype == np.float32
    fake_net.assert_not_called()


def test_crowd_frames_exactly_one_second_invokes_net(live_detect_mod):
    """[if] audio at one second [then] crowd_frames calls net and returns frames, [else stop]."""
    model, fake_net = _production_model_with_fake_net(live_detect_mod)
    wav = np.zeros(live_detect_mod.CFG.SR, dtype=np.float32)
    frames = model.crowd_frames(wav)
    assert frames.size > 0
    fake_net.assert_called_once()


def test_crowd_frames_longer_than_one_second_invokes_net(live_detect_mod):
    """[if] audio over one second [then] crowd_frames calls net and returns frames, [else stop]."""
    model, fake_net = _production_model_with_fake_net(live_detect_mod)
    wav = np.zeros(live_detect_mod.CFG.SR + 1, dtype=np.float32)
    frames = model.crowd_frames(wav)
    assert frames.size > 0
    fake_net.assert_called_once()


def _patch_all_short_windows(monkeypatch: pytest.MonkeyPatch, mod) -> None:
    sr = mod.CFG.SR

    def _decode(_path: str, _start: float, _length: float) -> np.ndarray:
        return np.zeros(sr - 1, dtype=np.float32)

    monkeypatch.setattr(mod, "_probe_duration", lambda _p: 120.0)
    monkeypatch.setattr(mod, "_decode_window", _decode)


def test_short_windows_yield_decode_error(monkeypatch, tmp_path, live_detect_mod):
    """[if] every decoded window is under one second [then] score_file is decode_error, [else stop]."""
    audio = tmp_path / "short.mp3"
    audio.write_bytes(b"\x00")
    _patch_all_short_windows(monkeypatch, live_detect_mod)
    result = live_detect_mod.score_file(_stub_model(live_detect_mod), str(audio))
    assert result.status == "decode_error"
    assert result.error == "no scoreable audio frames decoded"


def test_decode_error_row_omits_verdict_metrics(monkeypatch, tmp_path, live_detect_mod):
    """[if] score_file decode_error [then] verdict and metrics stay unset on wire, [else stop]."""
    audio = tmp_path / "short.mp3"
    audio.write_bytes(b"\x00")
    _patch_all_short_windows(monkeypatch, live_detect_mod)
    result = live_detect_mod.score_file(_stub_model(live_detect_mod), str(audio))
    assert result.verdict is None
    assert result.edge_share is None
    assert result.mid_share is None
    assert result.peak is None
    assert result.duration_s is None
    row = live_detect_mod._result_to_cache_dict(result)
    assert "verdict" not in row
    assert "edge_share" not in row
    assert "mid_share" not in row
    assert "peak" not in row
    assert "duration_s" not in row


def test_score_file_missing_path_omits_verdict_and_skips_model(tmp_path, live_detect_mod):
    """[if] score_file gets a missing path [then] missing row has no verdict and no model calls, [else stop]."""
    missing = tmp_path / "missing.mp3"
    model = MagicMock()
    path_str = str(missing)
    result = live_detect_mod.score_file(model, path_str)
    assert result.path == path_str
    assert result.status == "missing"
    assert result.verdict is None
    assert result.edge_share is None
    assert result.mid_share is None
    assert result.peak is None
    assert result.duration_s is None
    assert result.error is None
    assert model.mock_calls == []
    row = live_detect_mod._result_to_cache_dict(result)
    assert set(row.keys()) == {"path", "status"}
    parsed = json.loads(json.dumps(row, separators=(",", ":")))
    assert parsed == row


def test_one_scoreable_frame_yields_ok_verdict(monkeypatch, tmp_path, live_detect_mod):
    """[if] one scoreable frame exists [then] score_file returns ok with a verdict, [else stop]."""
    audio = tmp_path / "scoreable.mp3"
    audio.write_bytes(b"\x00")
    sr = live_detect_mod.CFG.SR

    def _decode(_path: str, start: float, _length: float) -> np.ndarray:
        if start == 0.0:
            return np.zeros(sr, dtype=np.float32)
        return np.zeros(sr - 1, dtype=np.float32)

    monkeypatch.setattr(live_detect_mod, "_probe_duration", lambda _p: 120.0)
    monkeypatch.setattr(live_detect_mod, "_decode_window", _decode)
    result = live_detect_mod.score_file(_stub_model(live_detect_mod), str(audio))
    assert result.status == "ok"
    assert result.verdict == "studio"
    assert result.edge_share is not None
    assert result.mid_share is not None
    assert result.peak is not None
    assert result.duration_s is not None


def test_score_file_rounds_metrics_in_jsonl_cache(monkeypatch, tmp_path, live_detect_mod):
    """[if] scores need rounding [then] JSONL keeps 3-place scores and 1-place duration, [else stop]."""
    audio = tmp_path / "scoreable.mp3"
    cache = tmp_path / "live.jsonl"
    # The sentinel satisfies score_file's existence check; decoding is stubbed below.
    audio.write_bytes(b"\x00")
    sr = live_detect_mod.CFG.SR

    monkeypatch.setattr(live_detect_mod, "_probe_duration", lambda _path: 412.36789)

    def _decode(_path: str, _start: float, length: float) -> np.ndarray:
        return np.zeros(int(length * sr), dtype=np.float64)

    class _RoundingModel:
        def crowd_frames(self, wav: np.ndarray) -> np.ndarray:
            if wav.size == int(live_detect_mod.CFG.EDGE_S * sr):
                return np.array([0.876543, 0.0, 0.0], dtype=np.float64)
            assert wav.size == int(live_detect_mod.CFG.MID_S * sr)
            return np.array([0.765432, 0.543219, 0.0], dtype=np.float64)

    monkeypatch.setattr(live_detect_mod, "_decode_window", _decode)
    monkeypatch.setattr(live_detect_mod, "Model", _RoundingModel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--paths", str(audio), "--out", str(cache)])

    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()
    assert exited.value.code == 0

    lines = cache.read_text(encoding="utf-8").splitlines(keepends=True)
    assert len(lines) == 1
    assert lines[0].endswith("\n")
    row = json.loads(lines[0])
    assert row["path"] == str(audio)
    assert row["status"] == "ok"
    assert row["verdict"] == "live"
    assert row["edge_share"] == 0.333
    assert row["mid_share"] == 0.667
    assert row["peak"] == 0.877
    assert row["duration_s"] == 412.4

    assert live_detect_mod._compact_cache(cache) == {str(audio)}
    assert json.loads(cache.read_text(encoding="utf-8")) == row


def test_score_file_pins_frame_weighted_edge_and_middle_shares(monkeypatch, tmp_path, live_detect_mod):
    """[if] unequal frames are decoded [then] score_file pins weighted shares, [else stop]."""
    # This unit test uses synthesized decode and model outputs, not real classifier inference.
    audio = tmp_path / "weighted.mp3"
    audio.write_bytes(b"\x00")
    threshold = live_detect_mod.CFG.FRAME_THRESHOLD
    crowd_by_start = {
        0.0: np.array([0.9]),
        100.0: np.array([0.1, threshold, 0.1]),
        31.0: np.array([0.8]),
        55.0: np.array([0.1, threshold, 0.1]),
        79.0: np.array([0.1]),
    }

    def _decode(_path: str, start: float, _length: float) -> np.ndarray:
        return np.array([start])

    class _Model:
        def crowd_frames(self, wav: np.ndarray) -> np.ndarray:
            return crowd_by_start[float(wav[0])]

    monkeypatch.setattr(live_detect_mod, "_probe_duration", lambda _path: 120.0)
    monkeypatch.setattr(live_detect_mod, "_decode_window", _decode)

    result = live_detect_mod.score_file(_Model(), str(audio))

    assert result.status == "ok"
    assert result.edge_share == pytest.approx(0.25)
    assert result.mid_share == pytest.approx(0.2)
    assert result.peak == pytest.approx(0.9)
    assert result.duration_s == pytest.approx(120.0)
    assert result.verdict == "likely"


_PEAK_BY_START: dict[str, dict[float, float]] = {
    "edge": {0.0: 0.88, 100.0: 0.12, 31.0: 0.40, 55.0: 0.40, 79.0: 0.40},
    "mid": {0.0: 0.20, 100.0: 0.20, 31.0: 0.35, 55.0: 0.92, 79.0: 0.30},
}
_EXPECTED_GLOBAL_PEAK = {"edge": 0.88, "mid": 0.92}


@pytest.mark.parametrize("dominant", ["edge", "mid"], ids=["edge_dominant", "mid_dominant"])
def test_score_file_peak_is_global_max_across_edge_and_middle(monkeypatch, tmp_path, live_detect_mod, dominant: str):
    """[if] the largest crowd frame is in edge or middle [then] peak equals the global max, [else stop]."""
    audio = tmp_path / "peak.mp3"
    audio.write_bytes(b"\x00")
    sr = live_detect_mod.CFG.SR
    peaks = _PEAK_BY_START[dominant]
    window_start = [0.0]

    def _decode(_path: str, start: float, _length: float) -> np.ndarray:
        window_start[0] = start
        return np.full(sr, 1.0, dtype=np.float32)

    class _PeakModel:
        def crowd_frames(self, _wav: np.ndarray) -> np.ndarray:
            peak = peaks.get(window_start[0], 0.05)
            return np.array([peak], dtype=np.float32)

    monkeypatch.setattr(live_detect_mod, "_probe_duration", lambda _p: 120.0)
    monkeypatch.setattr(live_detect_mod, "_decode_window", _decode)
    expected = round(_EXPECTED_GLOBAL_PEAK[dominant], 3)
    result = live_detect_mod.score_file(_PeakModel(), str(audio))
    assert result.status == "ok"
    assert result.peak == expected
    assert result.verdict is not None
    assert result.edge_share is not None
    assert result.mid_share is not None


class _FramesModel:
    """Model stand-in returning fixed crowd frames; a nonfinite frame can be held back to the last call only."""

    def __init__(self, frames: np.ndarray, last_call_frames: np.ndarray | None = None, calls: int = 0) -> None:
        self.frames = frames
        self.last_call_frames = last_call_frames
        self.calls_left = calls

    def crowd_frames(self, _wav: np.ndarray) -> np.ndarray:
        self.calls_left -= 1
        if self.last_call_frames is not None and self.calls_left == 0:
            return self.last_call_frames.copy()
        return self.frames.copy()


def _patch_scoreable_windows(monkeypatch: pytest.MonkeyPatch, mod) -> None:
    sr = mod.CFG.SR
    monkeypatch.setattr(mod, "_probe_duration", lambda _p: 120.0)
    monkeypatch.setattr(mod, "_decode_window", lambda _p, _s, _n: np.zeros(sr, dtype=np.float32))


def _assert_nonfinite_decode_error(mod, result) -> None:
    assert result.status == "decode_error"
    assert result.error == mod.NONFINITE_FRAMES_ERROR
    assert len(result.error) <= 200
    assert result.verdict is None
    assert result.edge_share is None
    assert result.mid_share is None
    assert result.peak is None
    assert result.duration_s is None


@pytest.mark.requirement("LIBRARY-HYGIENE-16087")
@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf], ids=["nan", "inf", "neg-inf"])
def test_nonfinite_crowd_frame_is_decode_error(monkeypatch, tmp_path, live_detect_mod, bad: float):
    """[if] YAMNet returns a NaN or infinite crowd frame [then] score_file is decode_error with a fixed reason, [else stop]."""
    audio = tmp_path / "bad.mp3"
    audio.write_bytes(b"\x00")
    _patch_scoreable_windows(monkeypatch, live_detect_mod)
    model = _FramesModel(np.array([0.1, bad, 0.2], dtype=np.float32))
    result = live_detect_mod.score_file(model, str(audio))
    _assert_nonfinite_decode_error(live_detect_mod, result)


@pytest.mark.requirement("LIBRARY-HYGIENE-16087")
def test_nonfinite_frame_in_one_middle_window_only_is_decode_error(monkeypatch, tmp_path, live_detect_mod):
    """[if] a nonfinite frame appears only in the last middle window [then] score_file is still decode_error, [else stop]."""
    audio = tmp_path / "bad_mid.mp3"
    audio.write_bytes(b"\x00")
    _patch_scoreable_windows(monkeypatch, live_detect_mod)
    edge_w, mid_w = live_detect_mod._windows(120.0)
    model = _FramesModel(
        np.array([0.1, 0.2], dtype=np.float32),
        last_call_frames=np.array([np.nan], dtype=np.float32),
        calls=len(edge_w) + len(mid_w),
    )
    result = live_detect_mod.score_file(model, str(audio))
    assert model.calls_left == 0
    _assert_nonfinite_decode_error(live_detect_mod, result)


@pytest.mark.requirement("LIBRARY-HYGIENE-16087")
def test_nonfinite_frame_row_is_retried_by_compaction(monkeypatch, tmp_path, live_detect_mod):
    """[if] a nonfinite-frame decode_error row is cached [then] compaction drops it for retry without raising, [else stop]."""
    audio = tmp_path / "bad.mp3"
    audio.write_bytes(b"\x00")
    _patch_scoreable_windows(monkeypatch, live_detect_mod)
    result = live_detect_mod.score_file(_FramesModel(np.array([np.nan], dtype=np.float32)), str(audio))
    line = json.dumps(asdict(result), allow_nan=False)
    cache = tmp_path / "cache.jsonl"
    cache.write_text(line + "\n", encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == set()


@pytest.mark.requirement("LIBRARY-HYGIENE-16087")
def test_finite_crowd_frames_yield_ok_verdict(monkeypatch, tmp_path, live_detect_mod):
    """[if] YAMNet returns only finite crowd frames [then] score_file returns ok with finite metrics, [else stop]."""
    audio = tmp_path / "good.mp3"
    audio.write_bytes(b"\x00")
    _patch_scoreable_windows(monkeypatch, live_detect_mod)
    result = live_detect_mod.score_file(_FramesModel(np.array([0.0, 0.5, 0.9], dtype=np.float32)), str(audio))
    assert result.status == "ok"
    assert result.verdict in {"live", "likely", "studio"}
    for value in (result.edge_share, result.mid_share, result.peak, result.duration_s):
        assert value is not None
        assert math.isfinite(value)
    assert result.peak == 0.9
    json.dumps(asdict(result), allow_nan=False)


@pytest.mark.parametrize("drop", ["verdict", "edge_share", "mid_share", "peak", "duration_s"])
def test_ok_row_missing_result_field_rejected_before_rewrite(tmp_path, live_detect_mod, drop: str):
    """[if] an ok cache row omits verdict or a score field [then] compaction rejects it before rewriting bytes, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    row = _ok_row("/partial.mp3")
    del row[drop]
    original = (_ok_line("/a.mp3") + "\n" + json.dumps(row) + "\n").encode("utf-8")
    cache.write_bytes(original)
    message = "unknown verdict None" if drop == "verdict" else f"ok cache row missing metric {drop}"
    with pytest.raises(ValueError, match=rf"cache\.jsonl:2: {message}$"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == original


@pytest.mark.requirement("LIBRARY-HYGIENE-16100")
def test_ok_row_unknown_result_key_rejected_before_rewrite(tmp_path, live_detect_mod):
    """[if] an ok row has an unknown result key [then] compaction rejects before rewrite, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    row = _ok_row("/partial.mp3")
    row["stale_field"] = 1
    original = (_ok_line("/a.mp3") + "\n" + json.dumps(row) + "\n").encode("utf-8")
    cache.write_bytes(original)
    with pytest.raises(ValueError, match=r"cache\.jsonl:2: unknown cache row key 'stale_field'"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == original


@pytest.mark.requirement("LIBRARY-HYGIENE-16100")
def test_retryable_row_unknown_diagnostic_key_rejected_before_rewrite(tmp_path, live_detect_mod):
    """[if] a retryable row has an unknown key [then] compaction rejects before rewrite, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    row = {"path": "/x.mp3", "status": "decode_error", "error": "x", "diag_typo": "y"}
    original = (_ok_line("/a.mp3") + "\n" + json.dumps(row) + "\n").encode("utf-8")
    cache.write_bytes(original)
    with pytest.raises(ValueError, match=r"cache\.jsonl:2: unknown cache row key 'diag_typo'"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == original


@pytest.mark.requirement("LIBRARY-HYGIENE-16100")
def test_documented_result_schema_rows_accepted_by_compaction(tmp_path, live_detect_mod):
    """[if] rows use only documented Result keys [then] compaction succeeds, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    missing = json.dumps({"path": "/missing.mp3", "status": "missing"}, separators=(",", ":"))
    decode_err = json.dumps(
        {"path": "/bad.mp3", "status": "decode_error", "error": "decode failed"},
        separators=(",", ":"),
    )
    cache.write_text(_ok_line("/good.mp3") + "\n" + missing + "\n" + decode_err + "\n", encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == {"/good.mp3"}
    rows = [json.loads(line) for line in cache.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["path"] == "/good.mp3"


def test_complete_ok_row_retained_and_its_path_skipped(tmp_path, live_detect_mod):
    """[if] an ok cache row has every required result field [then] compaction retains it and skips its path, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    cache.write_text(_ok_line("/whole.mp3", verdict="live", edge_share=0.4) + "\n", encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == {"/whole.mp3"}
    assert json.loads(cache.read_text(encoding="utf-8"))["verdict"] == "live"


@pytest.mark.parametrize("drop", ["edge_share", "mid_share", "peak", "duration_s"])
def test_ok_row_missing_numeric_score_names_the_field(tmp_path, live_detect_mod, drop: str):
    """[if] an ok cache row lacks edge_share, mid_share, peak or duration_s [then] compaction raises naming it, bytes unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    row = _ok_row("/partial.mp3", verdict="live")
    del row[drop]
    original = (_ok_line("/a.mp3") + "\n" + json.dumps(row) + "\n").encode("utf-8")
    cache.write_bytes(original)
    with pytest.raises(ValueError, match=rf"^{re.escape(str(cache))}:2: ok cache row missing metric {drop}$"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == original


def test_ok_row_with_full_score_record_is_kept_verbatim(tmp_path, live_detect_mod):
    """[if] an ok cache row carries every numeric result field [then] compaction keeps it with all four values unchanged, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    scores = {"edge_share": 0.31, "mid_share": 0.07, "peak": 0.92, "duration_s": 245.5}
    cache.write_text(_ok_line("/whole.mp3", verdict="live", **scores) + "\n", encoding="utf-8")
    assert live_detect_mod._compact_cache(cache) == {"/whole.mp3"}
    kept = json.loads(cache.read_text(encoding="utf-8"))
    assert {key: kept[key] for key in scores} == scores


@pytest.mark.requirement("LIBHYG-16104")
def test_ok_metric_check_leaves_the_verdict_to_the_row_check(tmp_path, live_detect_mod):
    """[if] an ok row's metrics are valid but its verdict is not [then] the metric check passes it and only the row check rejects it, [else stop]."""
    row = _ok_row("/odd.mp3", verdict="maybe")
    live_detect_mod._validate_ok_metrics(row, tmp_path / "cache.jsonl", 1)
    with pytest.raises(ValueError, match=r"cache\.jsonl:1: unknown verdict 'maybe'$"):
        live_detect_mod._validate_cache_row(row, tmp_path / "cache.jsonl", 1)


def test_rejected_row_before_valid_rows_keeps_cache_byte_identical(tmp_path, live_detect_mod):
    """[if] a rejected row is followed by valid rows [then] the original cache remains byte-identical, [else stop]."""
    cache = tmp_path / "cache.jsonl"
    bad = json.dumps({"path": "/bad.mp3", "status": "ok", "verdict": "maybe"})
    original = "\r\n".join([bad, _ok_line("/b.mp3"), _ok_line("/c.mp3")]).encode("utf-8") + b"\r\n"
    cache.write_bytes(original)
    with pytest.raises(ValueError, match=r"cache\.jsonl:1: unknown verdict 'maybe'$"):
        live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == original
    assert not cache.with_suffix(".jsonl.tmp").exists()


#: A completed row as another writer might leave it: keys out of the detector's order, default separators.
_SHUFFLED_OK = {
    "duration_s": 1.0,
    "verdict": "likely",
    "peak": 0.5,
    "path": "/shuffled.mp3",
    "mid_share": 0.2,
    "status": "ok",
    "edge_share": 0.1,
}


def _shuffled_cache(tmp_path: Path) -> Path:
    cache = tmp_path / "cache.jsonl"
    cache.write_text(json.dumps(_SHUFFLED_OK) + "\n" + _ok_line("/other.mp3") + "\n", encoding="utf-8")
    return cache


def test_shuffled_completed_row_is_kept_with_its_values(tmp_path, live_detect_mod):
    """[if] a valid completed row uses shuffled JSON key order [then] compaction keeps it with every value intact, [else stop]."""
    cache = _shuffled_cache(tmp_path)
    assert live_detect_mod._compact_cache(cache) == {"/shuffled.mp3", "/other.mp3"}
    rows = [json.loads(line) for line in cache.read_text(encoding="utf-8").splitlines()]
    assert rows[0] == _SHUFFLED_OK


def test_compaction_rewrites_a_shuffled_row_compact_in_its_key_order(tmp_path, live_detect_mod):
    """[if] cache compaction rewrites a shuffled completed row [then] it is compact JSON in the row's own key order, [else stop]."""
    cache = _shuffled_cache(tmp_path)
    live_detect_mod._compact_cache(cache)
    first = cache.read_bytes().split(b"\n")[0]
    assert first == json.dumps(_SHUFFLED_OK, separators=(",", ":")).encode("utf-8")
    assert list(json.loads(first)) == list(_SHUFFLED_OK)


def test_repeated_compaction_without_new_work_is_byte_stable(tmp_path, live_detect_mod):
    """[if] compaction runs again without new work [then] the rewritten cache bytes do not change, [else stop]."""
    cache = _shuffled_cache(tmp_path)
    live_detect_mod._compact_cache(cache)
    once = cache.read_bytes()
    live_detect_mod._compact_cache(cache)
    live_detect_mod._compact_cache(cache)
    assert cache.read_bytes() == once


@pytest.mark.requirement("TESTINFRA-14336")
def test_paths_from_db_empty_audio_hash_keeps_distinct_paths(tmp_path, live_detect_mod):
    """[if] two rows have empty audio_hash and different paths [then] _paths_from_db returns both, [else stop]."""
    db = tmp_path / "state.db"
    _tracks_db(db, [("", "/a.mp3", None), ("", "/b.mp3", None)])
    assert set(live_detect_mod._paths_from_db(str(db))) == {"/a.mp3", "/b.mp3"}


@pytest.mark.requirement("TESTINFRA-14336")
def test_paths_from_db_nonempty_audio_hash_dedupes(tmp_path, live_detect_mod):
    """[if] two rows share a nonempty audio_hash [then] _paths_from_db returns one path, [else stop]."""
    shared = "sha256:" + "ab" * 32
    db = tmp_path / "state.db"
    _tracks_db(db, [(shared, "/a.mp3", None), (shared, "/b.mp3", None)])
    assert live_detect_mod._paths_from_db(str(db)) == ["/a.mp3"]


@pytest.mark.requirement("TESTINFRA-14336")
def test_paths_from_db_null_audio_hash_uses_file_path(tmp_path, live_detect_mod):
    """[if] a row has null audio_hash [then] _paths_from_db returns that file_path, [else stop]."""
    db = tmp_path / "state.db"
    _tracks_db(db, [(None, "/solo.mp3", None)])
    assert live_detect_mod._paths_from_db(str(db)) == ["/solo.mp3"]


def _spy_connect(monkeypatch, live_detect_mod) -> list[sqlite3.Connection]:
    opened: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def connect(*args, **kwargs):
        con = real_connect(*args, **kwargs)
        opened.append(con)
        return con

    monkeypatch.setattr(
        live_detect_mod,
        "sqlite3",
        types.SimpleNamespace(connect=connect, DatabaseError=sqlite3.DatabaseError),
    )
    return opened


def _assert_closed(con: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.ProgrammingError):
        con.execute("select 1")


@pytest.mark.requirement("LIBHYG-16049")
def test_paths_from_db_closes_readonly_connection(monkeypatch, tmp_path, live_detect_mod):
    """[if] database path selection succeeds [then] its readonly connection is closed before return, [else stop]."""
    db = tmp_path / "state.db"
    _tracks_db(db, [(None, "/solo.mp3", None)])
    opened = _spy_connect(monkeypatch, live_detect_mod)
    live_detect_mod._paths_from_db(str(db))
    assert len(opened) == 1
    _assert_closed(opened[0])


@pytest.mark.requirement("LIBHYG-16049")
def test_paths_from_db_closes_connection_when_query_raises(monkeypatch, tmp_path, live_detect_mod):
    """[if] the tracks query raises [then] the readonly connection is still closed, [else stop]."""
    db = tmp_path / "no-tracks.db"
    sqlite3.connect(db).close()
    opened = _spy_connect(monkeypatch, live_detect_mod)
    with pytest.raises(ValueError, match="live detector database contract"):
        live_detect_mod._paths_from_db(str(db))
    assert len(opened) == 1
    _assert_closed(opened[0])


@pytest.mark.requirement("LIBHYG-16393")
@pytest.mark.parametrize("missing", ["tracks", "audio_hash", "file_path", "deleted_at"])
def test_paths_from_db_reports_schema_contract(tmp_path, live_detect_mod, missing: str):
    """[if] tracks schema is incompatible [then] selection names its contract, [else stop]."""
    db = tmp_path / "incompatible.db"
    _incompatible_tracks_db(db, missing)
    before = db.read_bytes()
    with pytest.raises(ValueError) as raised:
        live_detect_mod._paths_from_db(str(db))
    _assert_database_contract_message(str(raised.value), db)
    assert db.read_bytes() == before


def _incompatible_tracks_db(db: Path, missing: str) -> None:
    with contextlib.closing(sqlite3.connect(db)) as con:
        if missing != "tracks":
            columns = [name for name in ("audio_hash", "file_path", "deleted_at") if name != missing]
            con.execute(f"CREATE TABLE tracks ({', '.join(name + ' TEXT' for name in columns)})")


def _assert_database_contract_message(message: str, db: Path) -> None:
    assert f"--db {db}" in message
    assert "live detector database contract tracks(audio_hash, file_path, deleted_at)" in message
    assert "supply a readable compatible Open DJ state database" in message


@pytest.mark.requirement("LIBHYG-16393")
@pytest.mark.parametrize("cache_exists", [False, True])
@pytest.mark.parametrize("missing", ["tracks", "audio_hash", "file_path", "deleted_at", "database", "sqlite"])
def test_main_reports_database_contract_without_mutation(
    monkeypatch, capsys, tmp_path, live_detect_mod, missing: str, cache_exists: bool
):
    """[if] database input is unsupported [then] CLI fails without mutations, [else stop]."""
    db = tmp_path / "unsupported.db"
    if missing == "sqlite":
        db.write_bytes(b"This is not a SQLite database")
    elif missing != "database":
        _incompatible_tracks_db(db, missing)
    before = db.read_bytes() if db.exists() else None
    cache = tmp_path / "live.jsonl"
    sentinel = b"cache must not be read or rewritten\n"
    if cache_exists:
        cache.write_bytes(sentinel)
    monkeypatch.setattr(sys, "argv", ["live_detect", "--db", str(db), "--out", str(cache)])

    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    assert exited.value.code == 2
    captured = capsys.readouterr()
    _assert_database_contract_message(captured.err, db)
    assert "Traceback" not in captured.err
    assert "sqlite3." not in captured.err
    assert captured.out == ""
    assert (db.read_bytes() if db.exists() else None) == before
    assert (cache.read_bytes() if cache.exists() else None) == (sentinel if cache_exists else None)
    assert not cache.with_suffix(cache.suffix + ".lock").exists()


@pytest.mark.requirement("LIBHYG-16393")
def test_main_accepts_empty_compatible_database(monkeypatch, capsys, tmp_path, live_detect_mod):
    """[if] compatible database is empty [then] CLI succeeds without scoring, [else stop]."""
    db = tmp_path / "empty.db"
    _tracks_db(db, [])
    before = db.read_bytes()
    cache = tmp_path / "live.jsonl"
    monkeypatch.setattr(sys, "argv", ["live_detect", "--db", str(db), "--out", str(cache)])

    with pytest.raises(SystemExit) as exited:
        live_detect_mod.main()

    assert exited.value.code == 0
    assert "0 paths, 0 to score" in capsys.readouterr().out
    assert db.read_bytes() == before
    assert not cache.exists()
    assert not cache.with_suffix(cache.suffix + ".lock").exists()


@pytest.mark.requirement("LIBHYG-16049")
@pytest.mark.requirement("LIBHYG-16393")
def test_paths_from_db_selection_unchanged_with_closed_connection(monkeypatch, tmp_path, live_detect_mod):
    """[if] tracks schema is valid [then] selection is unchanged and connection closed, [else stop]."""
    present = tmp_path / "live.mp3"
    present.write_bytes(b"x")
    db = tmp_path / "state.db"
    _tracks_db(
        db,
        [
            ("same-hash", str(tmp_path / "gone.mp3"), None),
            ("same-hash", str(present), None),
            ("", "/a.mp3", None),
            (None, "/b.mp3", None),
            ("hash-dead", "/dead.mp3", "2026-11-01T00:00:00Z"),
        ],
    )
    opened = _spy_connect(monkeypatch, live_detect_mod)
    assert live_detect_mod._paths_from_db(str(db)) == ["/a.mp3", "/b.mp3", str(present)]
    _assert_closed(opened[0])


def _patch_ffprobe_output(monkeypatch: pytest.MonkeyPatch, mod, out: str) -> list[float]:
    """ffprobe prints ``out``; every decode window is two seconds of silence and is recorded."""
    starts: list[float] = []

    def _run(_args, **_kwargs):
        return types.SimpleNamespace(stdout=f"{out}\n")

    def _decode(_path: str, start: float, _length: float) -> np.ndarray:
        starts.append(start)
        return np.zeros(2 * mod.CFG.SR, dtype=np.float32)

    monkeypatch.setattr(mod.subprocess, "run", _run)
    monkeypatch.setattr(mod, "_decode_window", _decode)
    return starts


@pytest.mark.requirement("LIBHYG-16096")
@pytest.mark.parametrize("out", ["0", "0.0", "-1.5"])
def test_nonpositive_probed_duration_is_decode_error(monkeypatch, tmp_path, live_detect_mod, out):
    """[if] ffprobe returns zero or a negative duration [then] score_file returns decode_error with no verdict and decodes no window, [else stop]."""
    audio = tmp_path / "exists.mp3"
    audio.write_bytes(b"\x00")
    starts = _patch_ffprobe_output(monkeypatch, live_detect_mod, out)
    result = live_detect_mod.score_file(_stub_model(live_detect_mod), str(audio))
    assert (result.status, result.verdict, result.duration_s) == ("decode_error", None, None)
    assert starts == []


@pytest.mark.requirement("LIBHYG-16096")
@pytest.mark.parametrize("out", ["nan", "inf", "-inf"])
def test_nonfinite_probed_duration_is_decode_error(monkeypatch, tmp_path, live_detect_mod, out):
    """[if] ffprobe returns NaN or infinity [then] score_file returns decode_error with no verdict and decodes no window, [else stop]."""
    audio = tmp_path / "exists.mp3"
    audio.write_bytes(b"\x00")
    starts = _patch_ffprobe_output(monkeypatch, live_detect_mod, out)
    result = live_detect_mod.score_file(_stub_model(live_detect_mod), str(audio))
    assert (result.status, result.verdict, result.duration_s) == ("decode_error", None, None)
    assert starts == []


@pytest.mark.requirement("LIBHYG-16096")
def test_positive_probed_duration_keeps_window_scoring(monkeypatch, tmp_path, live_detect_mod):
    """[if] ffprobe returns positive finite duration [then] edge and middle windows decode and score_file returns ok row, [else stop]."""
    audio = tmp_path / "exists.mp3"
    audio.write_bytes(b"\x00")
    starts = _patch_ffprobe_output(monkeypatch, live_detect_mod, "120.0")
    result = live_detect_mod.score_file(_stub_model(live_detect_mod), str(audio))
    edge, mid = live_detect_mod._windows(120.0)
    assert (result.status, result.verdict, result.duration_s) == ("ok", "studio", 120.0)
    assert starts == [start for start, _length in edge + mid]
