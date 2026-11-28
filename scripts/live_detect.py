# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = [
#     "tensorflow>=2.16,<2.19",
#     "tensorflow-hub>=0.16",
#     "numpy<2.1",
#     "setuptools<81",
# ]
# ///
"""Live-recording detector: scores crowd sound (AudioSet applause/cheering/crowd) with YAMNet.

Standalone PEP 723 script so TensorFlow never enters the repo venv (house rule: heavy ML
deps stay out). Results go to a resumable JSONL cache; nothing is written to state.db.

Requirements
  ✔︎ R1 score crowd-sound share on edge windows (first/last 20 s) and 3 middle 10 s windows
     [if] a file cannot be decoded [then ⛔️ row has status=decode_error, never a verdict]
     [if] ffprobe reports a zero, negative, NaN or infinite duration [then ⛔️ row has status=decode_error, never a verdict]
     [if] YAMNet class map lacks a crowd class [then ⛔️ raise at startup]
     [if] an explicit decoder is not an executable file [then ⛔️ raise before scoring]
  ✔︎ R2 verdict live | likely | studio from thresholds in CFG, with the scores that drove it
     [if] edge crowd share >= CFG.LIVE_EDGE [then ⛔️ verdict is live]
     [if] YAMNet returns a NaN crowd frame [then ⛔️ row is decode_error with a fixed reason, never ok]
     [if] YAMNet returns an infinite crowd frame [then ⛔️ row is decode_error with a fixed reason, never ok]
     [if] YAMNet returns only finite crowd frames [then ⛔️ row is ok with finite metrics and a verdict]
  ✔︎ R3 resumable: ok rows are skipped; missing/decode_error rows retry; retryable rows
     must not carry verdict or score metrics on read or write; an incomplete final fragment
     is reported on stderr and repaired; symlink output targets are refused before cache
     access; any other malformed record aborts without altering the cache file.
     [if] the cache holds invalid utf-8 bytes [then ⛔️ raise path:line, cache bytes unchanged]
     Successful compaction flushes and fsyncs replacement data, commits the replacement
     metadata, and returns only after both steps succeed.
  ✔︎ R5 single writer: a run holds an exclusive <out>.lock lease from compaction to its last append
     [if] another run holds the lease [then ⛔️ exit non-zero naming the lock, cache not replaced]
     [if] a run ends [then ⛔️ its lock is removed so a later run can proceed]
     [if] compaction rewrites the cache [then ⛔️ through a uniquely named temporary file]
  ✔︎ R4 --paths for ingest (explicit files, scheduled once in first-occurrence order) or --db for
     backfill (one path per distinct audio_hash, preferring a copy on disk; duplicates share one
     verdict, matching the deduped clean list)
     [if] --db cannot read tracks(audio_hash, file_path, deleted_at) [then ⛔️ exit naming
     the live detector database contract before touching the output cache]

Usage
  uv run scripts/live_detect.py --paths a.mp3 b.flac --out live.jsonl
  uv run scripts/live_detect.py --db <state.db> --out live.jsonl
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import numpy as np


class CFG:
    MODEL_URL = "https://tfhub.dev/google/yamnet/1"
    SR = 16000
    EDGE_S = 20.0
    MID_S = 10.0
    CROWD_CLASSES = ("Applause", "Cheering", "Crowd", "Clapping", "Hubbub, speech noise, speech babble")
    FRAME_THRESHOLD = 0.15  # per-frame max crowd prob above this counts as a crowd frame
    LIVE_EDGE = 0.30  # share of edge frames with crowd -> live
    LIKELY_EDGE = 0.12
    LIKELY_MID = 0.10


@dataclass
class Result:
    path: str
    status: str  # ok | decode_error | missing
    verdict: str | None = None
    edge_share: float | None = None
    mid_share: float | None = None
    peak: float | None = None
    duration_s: float | None = None
    error: str | None = None


_RESULT_FIELD_NAMES = frozenset(f.name for f in fields(Result))


def _unknown_row_keys(row: dict) -> frozenset[str]:
    return frozenset(row) - _RESULT_FIELD_NAMES


# ----------------------------------------------------------------------------- audio
def _resolve_bin(name: str, env_vars: tuple[str, ...]) -> str:
    for var in env_vars:
        if os.environ.get(var):
            configured = os.environ[var]
            path = os.path.abspath(configured)
            if not Path(path).is_file() or not os.access(path, os.X_OK):
                raise RuntimeError(f"{var}={configured!r} is not an executable file")
            return path
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} not found: set {' or '.join(env_vars)} or put it on PATH")
    path = os.path.abspath(found)
    if not Path(path).is_file() or not os.access(path, os.X_OK):
        raise RuntimeError(f"{name} resolved to {path!r}, which is not an executable file")
    return path


FFMPEG = _resolve_bin("ffmpeg", ("MDT_FFMPEG", "ODJ_FFMPEG_BIN"))
_sibling_probe = Path(FFMPEG).with_name("ffprobe")
if os.environ.get("MDT_FFPROBE"):
    FFPROBE = _resolve_bin("ffprobe", ("MDT_FFPROBE",))
elif _sibling_probe.is_file() and os.access(_sibling_probe, os.X_OK):
    FFPROBE = os.path.abspath(str(_sibling_probe))
else:
    FFPROBE = _resolve_bin("ffprobe", ("MDT_FFPROBE",))


def _probe_duration(path: str) -> float:
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    duration = float(out)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"ffprobe duration {out!r} is not a positive finite number")
    return duration


def _decode_window(path: str, start: float, length: float) -> np.ndarray:
    raw = subprocess.run(
        [
            FFMPEG,
            "-v",
            "error",
            "-ss",
            f"{max(start, 0):.2f}",
            "-t",
            f"{length:.2f}",
            "-i",
            path,
            "-ac",
            "1",
            "-ar",
            str(CFG.SR),
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def _clamp_window(start: float, length: float, duration: float) -> tuple[float, float]:
    start_clamped = min(max(start, 0.0), duration)
    length_clamped = min(length, max(0.0, duration - start_clamped))
    return start_clamped, length_clamped


def _windows(duration: float) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    seen: set[tuple[float, float]] = set()
    edge: list[tuple[float, float]] = []
    mid: list[tuple[float, float]] = []

    def _keep(bucket: list[tuple[float, float]], start: float, length: float) -> None:
        window = _clamp_window(start, length, duration)
        if window[1] <= 0.0 or window in seen:
            return
        seen.add(window)
        bucket.append(window)

    _keep(edge, 0.0, CFG.EDGE_S)
    _keep(edge, duration - CFG.EDGE_S, CFG.EDGE_S)
    if duration < CFG.EDGE_S:
        # The whole file is one edge window: every middle candidate starts at zero too.
        for _f in (0.3, 0.5, 0.7):
            _keep(mid, 0.0, CFG.MID_S)
        return edge, mid
    for f in (0.3, 0.5, 0.7):
        _keep(mid, duration * f - CFG.MID_S / 2, CFG.MID_S)
    return edge, mid


# ----------------------------------------------------------------------------- model
class Model:
    def __init__(self) -> None:
        import tensorflow_hub as hub

        self.net = hub.load(CFG.MODEL_URL)
        class_map = Path(self.net.class_map_path().numpy().decode()).read_text().splitlines()
        names = [r["display_name"] for r in csv.DictReader(class_map)]
        missing = [c for c in CFG.CROWD_CLASSES if c not in names]
        if missing:
            raise RuntimeError(f"YAMNet class map lacks {missing}")
        self.crowd_idx = [names.index(c) for c in CFG.CROWD_CLASSES]

    def crowd_frames(self, wav: np.ndarray) -> np.ndarray:
        if wav.size < CFG.SR:  # under 1 s: no frames worth scoring
            return np.zeros(0, dtype=np.float32)
        scores, _, _ = self.net(wav)
        return scores.numpy()[:, self.crowd_idx].max(axis=1)


# ----------------------------------------------------------------------------- scoring
NONFINITE_FRAMES_ERROR = "nonfinite crowd frames from model"


def _all_finite(frames: list[np.ndarray]) -> bool:
    return all(bool(np.isfinite(f).all()) for f in frames)


def _share(frames: list[np.ndarray]) -> tuple[float, float]:
    allf = np.concatenate(frames) if frames else np.zeros(0)
    if allf.size == 0:
        return 0.0, 0.0
    return float((allf > CFG.FRAME_THRESHOLD).mean()), float(allf.max())


def _verdict(edge: float, mid: float) -> str:
    if edge >= CFG.LIVE_EDGE:
        return "live"
    if edge >= CFG.LIKELY_EDGE or mid >= CFG.LIKELY_MID:
        return "likely"
    return "studio"


def score_file(model: Model, path: str) -> Result:
    if not Path(path).is_file():
        return Result(path, "missing")
    try:
        duration = _probe_duration(path)
        edge_w, mid_w = _windows(duration)
        edge = [model.crowd_frames(_decode_window(path, s, n)) for s, n in edge_w]
        mid = [model.crowd_frames(_decode_window(path, s, n)) for s, n in mid_w]
    # OSError covers unreadable files and an ffprobe/ffmpeg that cannot be launched (#12914):
    # a per-file operational failure is a retryable decode_error row, never a crashed batch.
    except (subprocess.CalledProcessError, ValueError, OSError) as exc:
        return Result(path, "decode_error", error=str(exc)[:200])
    if sum(f.size for f in edge + mid) == 0:
        return Result(path, "decode_error", error="no scoreable audio frames decoded")
    if not _all_finite(edge + mid):
        return Result(path, "decode_error", error=NONFINITE_FRAMES_ERROR)
    edge_share, edge_peak = _share(edge)
    mid_share, mid_peak = _share(mid)
    return Result(
        path,
        "ok",
        _verdict(edge_share, mid_share),
        round(edge_share, 3),
        round(mid_share, 3),
        round(max(edge_peak, mid_peak), 3),
        round(duration, 1),
    )


# ----------------------------------------------------------------------------- io
def _validate_db_file_path(db: str, rowid: int, file_path: object) -> str:
    if isinstance(file_path, str) and file_path:
        return file_path
    kind = type(file_path).__name__
    raise ValueError(f"{db}: tracks row {rowid} has invalid file_path: expected non-empty text, got {kind}")


def _paths_from_db(db: str) -> list[str]:
    """One path per distinct audio (deduped by audio_hash), preferring a copy present on disk.

    Non-text or empty ``file_path`` values raise ``ValueError`` naming the database and rowid
    before any ``Path`` conversion.

    Blank or whitespace-only text paths are skipped: they name no file and would retry as
    missing.
    """
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
            rows = con.execute(
                "select rowid, coalesce(nullif(audio_hash, ''), file_path), file_path from tracks "
                "where deleted_at is null and file_path is not null and (typeof(file_path) != 'text' "
                "or trim(file_path, ' ' || char(9, 10, 11, 12, 13)) != '') order by 2, 3"
            ).fetchall()
    except sqlite3.DatabaseError:
        raise ValueError(
            f"--db {db}: cannot read the live detector database contract "
            "tracks(audio_hash, file_path, deleted_at); "
            "supply a readable compatible Open DJ state database."
        ) from None
    chosen: dict[str, str] = {}
    for rowid, key, path in rows:
        path_text = _validate_db_file_path(db, rowid, path)
        if key not in chosen or (not Path(chosen[key]).is_file() and Path(path_text).is_file()):
            chosen[key] = path_text
    return list(chosen.values())


_KNOWN_CACHE_STATUSES = frozenset({"ok", "missing", "decode_error"})
_VERDICTS = frozenset({"live", "likely", "studio"})
_OK_METRIC_KEYS = ("edge_share", "mid_share", "peak", "duration_s")
_SHARE_METRIC_KEYS = frozenset({"edge_share", "mid_share"})
_RETRYABLE_STATUSES = frozenset({"missing", "decode_error"})
_COMPLETED_RESULT_KEYS = frozenset({"verdict", "edge_share", "mid_share", "peak", "duration_s"})
_MISSING_ALLOWED_KEYS = frozenset({"path", "status"})
_DECODE_ERROR_ALLOWED_KEYS = frozenset({"path", "status", "error"})


def _retryable_allowed_keys(status: str) -> frozenset[str]:
    if status == "missing":
        return _MISSING_ALLOWED_KEYS
    if status == "decode_error":
        return _DECODE_ERROR_ALLOWED_KEYS
    raise ValueError(f"unsupported retryable status {status!r}")


def _retryable_row_without_null_results(row: dict) -> dict:
    return {k: v for k, v in row.items() if not (k in _COMPLETED_RESULT_KEYS and v is None)}


def _validate_retryable_row(row: dict, status: str, cache_path: Path, line_num: int) -> None:
    normalized = _retryable_row_without_null_results(row)
    for key in _COMPLETED_RESULT_KEYS:
        if key in normalized:
            raise ValueError(f"{cache_path}:{line_num}: {status} cache row must not include {key}")
    allowed = _retryable_allowed_keys(status)
    extra = set(normalized.keys()) - allowed
    for unexpected in sorted(extra):
        if unexpected in _RESULT_FIELD_NAMES:
            raise ValueError(f"{cache_path}:{line_num}: {status} cache row has unexpected key {unexpected!r}")
        raise ValueError(f"{cache_path}:{line_num}: unknown cache row key {unexpected!r}")
    if status == "decode_error" and "error" in row and not isinstance(row["error"], str):
        raise TypeError(f"{cache_path}:{line_num}: decode_error cache row error must be a string")


def _result_to_cache_dict(r: Result) -> dict:
    if r.status == "ok":
        return asdict(r)
    if r.status == "missing":
        return {"path": r.path, "status": r.status}
    if r.status == "decode_error":
        out: dict[str, object] = {"path": r.path, "status": r.status}
        if r.error is not None:
            out["error"] = r.error
        return out
    raise ValueError(f"unsupported result status {r.status!r}")


def _reject_symlink_cache_target(out: Path) -> None:
    if out.is_symlink():
        raise ValueError(f"{out}: symlink cache targets are not supported")


def _validate_ok_metrics(row: dict, cache_path: Path, line_num: int) -> None:
    # Metrics only: the verdict is checked once, by _validate_cache_row.
    for key in _OK_METRIC_KEYS:
        if key not in row:
            raise ValueError(f"{cache_path}:{line_num}: ok cache row missing metric {key}")
        value = row[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{cache_path}:{line_num}: cache row metric {key} must be a number")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"{cache_path}:{line_num}: cache row nonfinite metric {key}")
        if key in _SHARE_METRIC_KEYS and not 0.0 <= number <= 1.0:
            raise ValueError(f"{cache_path}:{line_num}: cache row out-of-range share metric {key}")
        if key == "peak" and not 0.0 <= number <= 1.0:
            raise ValueError(f"{cache_path}:{line_num}: cache row out-of-range probability metric peak")
        if key == "duration_s" and number <= 0.0:
            raise ValueError(f"{cache_path}:{line_num}: cache row nonpositive metric duration_s")


def _validate_cache_row(row: object, cache_path: Path, line_num: int) -> None:
    if not isinstance(row, dict):
        raise TypeError(f"{cache_path}:{line_num}: cache row must be a JSON object")
    path = row.get("path")
    if not isinstance(path, str):
        raise TypeError(f"{cache_path}:{line_num}: cache row missing string path")
    status = row.get("status")
    if not isinstance(status, str):
        raise TypeError(f"{cache_path}:{line_num}: cache row missing string status")
    if status not in _KNOWN_CACHE_STATUSES:
        raise ValueError(f"{cache_path}:{line_num}: unknown status {status!r}")
    if status in _RETRYABLE_STATUSES:
        _validate_retryable_row(row, status, cache_path, line_num)
        return
    if status == "ok" and not path.strip():
        raise ValueError(f"{cache_path}:{line_num}: ok cache row has blank path")
    unknown = sorted(_unknown_row_keys(row))
    if unknown:
        raise ValueError(f"{cache_path}:{line_num}: unknown cache row key {unknown[0]!r}")
    if status == "ok":
        verdict = row.get("verdict")
        if not isinstance(verdict, str) or verdict not in _VERDICTS:
            raise ValueError(f"{cache_path}:{line_num}: unknown verdict {verdict!r}")
        _validate_ok_metrics(row, cache_path, line_num)


#: The tail a decode error can stop at when a literal or number was cut mid-token.
_CUT_SCALAR = re.compile(r"t(?:r(?:u)?)?|f(?:a(?:l(?:s)?)?)?|n(?:u(?:l)?)?|[-+.0-9eE]+")


def _is_interrupted_append(fragment: str, exc: json.JSONDecodeError) -> bool:
    """True only when ``fragment`` reads as a JSON object cut off mid-write.

    The decode must stop at the end of input, inside a string that runs to the
    end, or inside a literal or number cut short. Anything else is corruption."""
    if not fragment.startswith("{"):
        return False
    if exc.pos >= len(fragment) or exc.msg.startswith("Unterminated string"):
        return True
    return _CUT_SCALAR.fullmatch(fragment, exc.pos) is not None


_MOVEFILE_REPLACE_EXISTING = 0x1
_MOVEFILE_WRITE_THROUGH = 0x8


def _move_file_ex_windows(
    source: Path | str,
    destination: Path | str,
    flags: int,
    *,
    win_dll=None,
    get_last_error=None,
    win_error=None,
) -> None:
    """Replace a cache file through Windows' write-through move primitive."""
    import ctypes
    from ctypes import wintypes

    source = Path(source)
    destination = Path(destination)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if win_dll is None else win_dll
    move_file_ex = kernel32.MoveFileExW
    move_file_ex.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    move_file_ex.restype = wintypes.BOOL
    if not move_file_ex(str(source.absolute()), str(destination.absolute()), flags):
        error_code = (ctypes.get_last_error if get_last_error is None else get_last_error)()
        if error_code:
            raise (ctypes.WinError if win_error is None else win_error)(error_code)
        raise OSError("MoveFileExW failed")


def _fsync_directory(path: Path) -> None:
    """Flush a POSIX directory and always close its descriptor."""
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    fd = os.open(str(path), flags)
    try:
        os.fsync(fd)
    except BaseException:
        with contextlib.suppress(BaseException):
            os.close(fd)
        raise
    os.close(fd)


def _commit_cache_replacement(
    source: Path,
    destination: Path,
    *,
    platform_name: str | None = None,
    windows_move_file=None,
) -> None:
    """Replace a cache and durably commit its containing namespace update.

    ``windows_move_file`` is a narrow seam for exercising the Windows binding on other
    platforms. It receives absolute path strings and the exact MoveFileExW flags.
    """
    target_platform = sys.platform if platform_name is None else platform_name
    if target_platform == "win32":
        move_file = windows_move_file if windows_move_file is not None else _move_file_ex_windows
        move_file(
            str(source.absolute()),
            str(destination.absolute()),
            _MOVEFILE_REPLACE_EXISTING | _MOVEFILE_WRITE_THROUGH,
        )
        return
    if target_platform in {"linux", "darwin"}:
        source.replace(destination)
        _fsync_directory(destination.parent)
        return
    raise OSError(f"durable cache replacement is unsupported on {target_platform!r}")


def _decode_cache_text(raw: bytes, out: Path) -> str:
    """Decode cache bytes, preserving line-aware corruption guidance."""
    try:
        # Same newline handling as read_text (universal newlines on read).
        return raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        line_num = raw.count(b"\n", 0, exc.start) + 1
        raise ValueError(
            f"{out}:{line_num}: cache is not valid UTF-8 (byte offset {exc.start}: {exc.reason}); "
            "cache left unchanged, fix or remove the file and rerun"
        ) from exc


def _compact_cache(out: Path) -> set[str]:
    """Keep only successfully scored rows, rewrite the cache, return their paths.

    Symlink output targets are refused before the cache is read or written. Dropping
    missing/decode_error rows makes them retry on the next run. An unterminated
    final fragment (no trailing newline) that is a JSON object cut off by an interrupted
    append is dropped with a stderr notice. Any other malformed record, including an
    unterminated final fragment that is not a cut-off object, raises before the cache
    file is modified. Invalid UTF-8 raises with the line number of the first bad byte, also
    before the cache file is modified.
    """
    _reject_symlink_cache_target(out)
    if not out.exists():
        return set()
    raw = out.read_bytes()
    text = _decode_cache_text(raw, out)
    ends_with_newline = text.endswith("\n")
    parts = text.split("\n")
    if ends_with_newline and parts and parts[-1] == "":
        parts = parts[:-1]

    kept_lines: dict[str, str] = {}
    kept_rows: dict[str, tuple[int, dict]] = {}
    for index, line in enumerate(parts):
        line_num = index + 1
        is_final = index == len(parts) - 1
        interrupted_tail = is_final and not ends_with_newline
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            if interrupted_tail and _is_interrupted_append(line, exc):
                preview = line if len(line) <= 120 else f"{line[:117]}..."
                print(
                    f"{out}:{line_num}: discarding incomplete cache fragment (will rescore): {preview!r}",
                    file=sys.stderr,
                )
                continue
            raise ValueError(f"{out}:{line_num}: malformed cache JSON: {exc}") from exc
        _validate_cache_row(row, out, line_num)
        if row["status"] == "ok":
            # One path, one score: a repeated ok row is kept once if equal, refused if it conflicts.
            first = kept_rows.get(row["path"])
            if first is not None:
                if first[1] != row:
                    raise ValueError(
                        f"{out}:{line_num}: ok row for {row['path']!r} conflicts with the ok row at line {first[0]}"
                    )
                continue
            kept_rows[row["path"]] = (line_num, row)
            kept_lines[row["path"]] = json.dumps(row, separators=(",", ":"))
    _rewrite_cache(out, kept_lines.values())
    return set(kept_lines)


def _rewrite_cache(out: Path, lines: Iterable[str]) -> None:
    """Durably replace ``out`` through a temporary file unique to this compaction."""
    mode = stat.S_IMODE(out.stat().st_mode)
    fd, tmp_name = tempfile.mkstemp(dir=out.parent, prefix=f"{out.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("".join(f"{line}\n" for line in lines))
            fh.flush()
            os.fsync(fh.fileno())
        tmp.chmod(mode)
        _commit_cache_replacement(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class CacheLocked(RuntimeError):
    """Another run holds the cache's update lease."""


@contextlib.contextmanager
def _cache_lock(out: Path) -> Iterator[None]:
    """Hold ``<out>.lock`` exclusively for one run's compaction and appends; remove it when the run ends."""
    lock = out.with_suffix(out.suffix + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise CacheLocked(
            f"{out} is being updated by another live_detect run ({lock} exists); "
            "wait for it, or delete the lock if no run is alive"
        ) from None
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(f"{os.getpid()}\n")
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--paths", nargs="+")
    src.add_argument("--db")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    output_parent = args.out.parent
    if not output_parent.exists():
        ap.error(f"--out parent {output_parent} does not exist")
    if not output_parent.is_dir():
        ap.error(f"--out parent {output_parent} is not a directory")

    if args.paths:
        paths = list(dict.fromkeys(args.paths))
    else:
        try:
            paths = _paths_from_db(args.db)
        except ValueError as exc:
            if "live detector database contract" in str(exc):
                ap.error(str(exc))
            raise
    try:
        with _cache_lock(args.out):
            _score_uncached(paths, args.out, every_line=bool(args.paths))
    except CacheLocked as exc:
        sys.exit(f"[live_detect] {exc}")
    sys.exit(0)


def _score_uncached(paths: list[str], out: Path, *, every_line: bool) -> None:
    """Compact the cache, then score and append every path it does not hold as ok."""
    done = _compact_cache(out)
    todo = [p for p in paths if p not in done]
    print(f"[live_detect] {len(paths)} paths, {len(todo)} to score -> {out}", flush=True)
    if not todo:
        return
    model = Model()
    t0 = time.time()
    _reject_symlink_cache_target(out)
    with out.open("a", encoding="utf-8", newline="\n") as fh:
        for i, p in enumerate(todo, 1):
            r = score_file(model, p)
            fh.write(json.dumps(_result_to_cache_dict(r), separators=(",", ":")) + "\n")
            fh.flush()
            if every_line or i % 100 == 0:
                print(
                    f"[live_detect] {i}/{len(todo)} {time.time() - t0:.0f}s {r.status} {r.verdict} "
                    f"edge={r.edge_share} mid={r.mid_share} {Path(p).name}",
                    flush=True,
                )


if __name__ == "__main__":
    main()
