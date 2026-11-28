"""Age retention for Open DJ's own leftovers (issue #14919).

Writers that never pruned by age: the Spotify importer's pre-import copies of
``state.db`` (``spotify/backups/state-*.db``, as big as the live DB) and the
daily webui logs (``webui-*-YYYY-MM-DD.log``). Each now runs :func:`prune` when
it writes, keeping 14 days and, for backups, always the newest one.

It is a DRY RUN by default: it logs one INFO line with what it would move and
how many bytes, and moves nothing. Only ``MDT_AGE_RETENTION=apply`` acts, and
acting moves each file to the system Trash (:mod:`apps.shared.file_trash`), so
every removal can be put back. Where this platform has no Trash, nothing is
removed.

It never touches anything outside its name patterns, and refuses outright any
path under ``state/stems`` or ``analysis/`` or named ``state.db*``.

The diagnostics probe keeps its own stdlib copy
(``scripts/diagnostics/probe_retention.py``). To see, or act on, all three at
once for one data dir:

    python -m apps.shared.age_retention --data-dir <dir> [--diagnostics-dir D] [--apply]
"""

from __future__ import annotations

import argparse
import ast
import itertools
import logging
import os
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from apps.shared.file_trash import Trash, local_trash_bin, move_to_trash

log = logging.getLogger("opendj.age_retention")

RETENTION_DAYS = 14
ENV_APPLY = "MDT_AGE_RETENTION"
SPOTIFY_BACKUP_GLOB = "state-*.db"
DAILY_LOG_GLOB = "webui-*-????-??-??.log"
DIAGNOSTICS_GLOB = "opendj-performance-*.jsonl"


@dataclass(frozen=True)
class AgedFile:
    """One candidate file: where it is, when it was last written, how big it is."""

    path: Path
    mtime: float
    size: int


@dataclass
class RetentionReport:
    """What one prune found and did; ``applied`` False means a dry run."""

    kind: str
    directory: Path
    applied: bool
    expired: list[AgedFile] = field(default_factory=list)
    moved: list[Path] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)

    @property
    def bytes_planned(self) -> int:
        return sum(f.size for f in self.expired)


def select_expired(
    files: Iterable[AgedFile], *, now: float, max_age_days: float, keep_newest: int = 0
) -> list[AgedFile]:
    """Which files to remove: older than ``max_age_days``, never one of the ``keep_newest`` newest."""

    ordered = sorted(files, key=lambda f: f.mtime, reverse=True)
    cutoff = now - max_age_days * 86400
    return [f for f in ordered[keep_newest:] if f.mtime < cutoff]


def is_protected(path: Path) -> bool:
    """True for library data retention must never move: state/stems, analysis/, state.db*."""

    parts = path.parts
    if "analysis" in parts or path.name.startswith("state.db"):
        return True
    return any(a == "state" and b == "stems" for a, b in itertools.pairwise(parts))


def apply_from_env() -> bool:
    """True only when ``MDT_AGE_RETENTION=apply``: acting is opt-in, the default is a dry run."""

    return os.environ.get(ENV_APPLY, "").strip().lower() == "apply"


def _listing(directory: Path, pattern: str) -> list[AgedFile]:
    found: list[AgedFile] = []
    for path in directory.glob(pattern):
        if path.is_symlink() or not path.is_file() or is_protected(path.absolute()):
            continue
        st = path.stat()
        found.append(AgedFile(path, st.st_mtime, st.st_size))
    return found


def _mib(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MiB"


def prune(
    directory: Path,
    pattern: str,
    *,
    kind: str,
    max_age_days: float = RETENTION_DAYS,
    keep_newest: int = 0,
    companions: Callable[[Sequence[AgedFile]], list[AgedFile]] | None = None,
    apply: bool | None = None,
    trash: Callable[[], Trash] | None = None,
) -> RetentionReport:
    """Dry-run or trash the files in ``directory`` matching ``pattern`` that aged out; never raises."""

    act = apply_from_env() if apply is None else apply
    report = RetentionReport(kind=kind, directory=directory, applied=act)
    try:
        expired = select_expired(
            _listing(directory, pattern),
            now=time.time(),
            max_age_days=max_age_days,
            keep_newest=keep_newest,
        )
        if companions is not None:
            expired += companions(expired)
        report.expired = expired
        if not expired:
            return report
        if not act:
            log.info(
                "age retention dry run (%s=apply to act): %s in %s would move %d file(s), %s, to the Trash: %s",
                ENV_APPLY,
                kind,
                directory,
                len(expired),
                _mib(report.bytes_planned),
                ", ".join(f.path.name for f in expired),
            )
            return report
        bin_ = (trash or local_trash_bin)()
        freed = 0
        for f in expired:
            try:
                move_to_trash(f.path, bin_)
            except (OSError, NotImplementedError) as exc:
                report.refused.append(f"{f.path.name}: {exc}")
                continue
            report.moved.append(f.path)
            freed += f.size
        log.info(
            "age retention: %s in %s moved %d file(s) older than %g days to the Trash, "
            "freed %s (%d bytes) once the Trash is emptied%s",
            kind,
            directory,
            len(report.moved),
            max_age_days,
            _mib(freed),
            freed,
            f"; kept {len(report.refused)} the Trash refused" if report.refused else "",
        )
    except (OSError, NotImplementedError) as exc:
        report.refused.append(str(exc))
        log.warning("age retention: %s in %s skipped: %s", kind, directory, exc)
    return report


_BACKUP_LINE = re.compile(r"^BACKUP = Path\((.+)\)$", re.MULTILINE)


def reversal_scripts_for(backups: Sequence[AgedFile]) -> list[AgedFile]:
    """The ``reverse-*.py`` scripts beside these backups that restore exactly one of them."""

    if not backups:
        return []
    targets = {str(f.path.absolute()) for f in backups}
    found: list[AgedFile] = []
    for script in backups[0].path.parent.glob("reverse-*.py"):
        match = _BACKUP_LINE.search(script.read_text(encoding="utf-8", errors="replace"))
        if match is None:
            continue
        try:
            restores = str(Path(ast.literal_eval(match.group(1))).absolute())
        except (ValueError, SyntaxError):
            continue
        if restores in targets:
            st = script.stat()
            found.append(AgedFile(script, st.st_mtime, st.st_size))
    return found


def prune_spotify_backups(backup_dir: Path, *, apply: bool | None = None) -> RetentionReport:
    """Spotify pre-import DB copies: keep the newest always, the rest for 14 days, scripts with them."""

    return prune(
        backup_dir,
        SPOTIFY_BACKUP_GLOB,
        kind="spotify backups",
        keep_newest=1,
        companions=reversal_scripts_for,
        apply=apply,
    )


def prune_daily_logs(log_dir: Path, *, apply: bool | None = None) -> RetentionReport:
    """The daily webui client-errors, performance and visitors logs: 14 days."""

    return prune(log_dir, DAILY_LOG_GLOB, kind="webui daily logs", apply=apply)


def prune_diagnostics(output_dir: Path, *, apply: bool | None = None) -> RetentionReport:
    """The diagnostics probe's daily JSONL: 14 days (the CLI's view; the probe has its own copy)."""

    return prune(output_dir, DIAGNOSTICS_GLOB, kind="diagnostics", apply=apply)


def main(argv: list[str] | None = None) -> int:
    """Print what retention would move (or, with --apply, move it to the Trash) for one data dir."""

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--diagnostics-dir", type=Path, action="append", default=[])
    parser.add_argument("--webui-log-dir", type=Path, action="append", default=[])
    parser.add_argument("--apply", action="store_true", help="move to the Trash; default is a dry run")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    reports = [prune_spotify_backups(args.data_dir / "spotify" / "backups", apply=args.apply)]
    reports += [prune_diagnostics(d, apply=args.apply) for d in args.diagnostics_dir]
    log_dirs = args.webui_log_dir or [args.data_dir / "logs"]
    reports += [prune_daily_logs(d, apply=args.apply) for d in log_dirs]
    if args.apply:
        count = sum(len(r.moved) for r in reports)
        print(f"age retention moved {count} file(s) to the Trash")
    else:
        count = sum(len(r.expired) for r in reports)
        total = _mib(sum(r.bytes_planned for r in reports))
        print(f"age retention dry run: would move {count} file(s), {total}; --apply to act")
    return 1 if any(r.refused for r in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main())
