"""Age retention for Spotify backups, diagnostics JSONL and daily webui logs (issue #14919).

Real files in a temp data dir, real SQLite backups, real renames into a real
FreeDesktop trash under tmp_path. The only substitution is WHICH trash: no
test ever reaches the user's own Trash.

[if] retention runs [then] only aged files of the three patterns move, to a Trash, [else stop].
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path

import pytest

from apps.shared import age_retention
from apps.shared.file_trash import TrashBin
from apps.shared.state import paths as state_paths
from apps.spotify.state_writer import backup_state_db, emit_reversal_script
from apps.webui.server.client_logs import append_json_record, daily_log_path
from scripts.diagnostics import opendj_performance_probe as probe

pytestmark = pytest.mark.requirement("PLATFORM-14956")

DAY = 86400
LOGGER = "opendj.age_retention"


@pytest.fixture(autouse=True)
def _retention_apply_off_unless_test_sets_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI can export MDT_AGE_RETENTION=apply; dry-run tests must start from off."""

    monkeypatch.delenv(age_retention.ENV_APPLY, raising=False)


def _age(path: Path, days: float) -> Path:
    stamp = time.time() - days * DAY
    os.utime(path, (stamp, stamp))
    return path


def _write(path: Path, size: int, days: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return _age(path, days)


@pytest.fixture
def trash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TrashBin:
    bin_ = TrashBin(files_dir=tmp_path / "Trash" / "files", info_dir=tmp_path / "Trash" / "info")
    monkeypatch.setattr(age_retention, "local_trash_bin", lambda: bin_)
    return bin_


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    (root / "state").mkdir(parents=True)
    with sqlite3.connect(root / "state" / "state.db") as conn:
        conn.execute("CREATE TABLE t (x)")
    monkeypatch.setattr(state_paths, "DATA_DIR", root)
    monkeypatch.setattr(state_paths, "STATE_DB", root / "state" / "state.db")
    return root


def _old_backup(backups: Path, name: str, days: float) -> tuple[Path, Path]:
    db = _write(backups / name, 4096, days)
    script = emit_reversal_script(db, out_dir=backups)
    renamed = script.with_name(f"reverse-{name}.py")
    script.rename(renamed)
    return db, _age(renamed, days)


def test_the_next_import_trashes_backups_older_than_14_days_and_logs_the_bytes(
    data_dir: Path, trash: TrashBin, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] three backups, two over 14 days, and apply is on [then] the next import trashes those two, [else stop]."""

    backups = data_dir / "spotify" / "backups"
    old_a, script_a = _old_backup(backups, "state-20261001T000000Z.db", 40)
    old_b, script_b = _old_backup(backups, "state-20261020T000000Z.db", 20)
    recent, script_recent = _old_backup(backups, "state-20261110T000000Z.db", 3)
    expected = sum(p.stat().st_size for p in (old_a, old_b, script_a, script_b))
    monkeypatch.setenv(age_retention.ENV_APPLY, "apply")
    caplog.set_level(logging.INFO, logger=LOGGER)

    newest = backup_state_db()

    assert sorted(p.name for p in backups.glob("state-*.db")) == sorted([recent.name, newest.name])
    assert not old_a.exists() and not old_b.exists()
    assert not script_a.exists() and not script_b.exists() and script_recent.exists()
    assert sorted(p.name for p in trash.files_dir.iterdir()) == sorted(
        [old_a.name, old_b.name, script_a.name, script_b.name]
    )
    lines = [r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelno == logging.INFO]
    assert len(lines) == 1, lines
    assert f"freed {expected / (1024 * 1024):.1f} MiB ({expected} bytes)" in lines[0], lines[0]


def test_the_only_backup_is_kept_however_old(data_dir: Path, trash: TrashBin) -> None:
    """[if] only one backup exists and it is 30 days old [then] it is kept, [else stop]."""

    backups = data_dir / "spotify" / "backups"
    only = _write(backups / "state-20261014T000000Z.db", 4096, 30)

    report = age_retention.prune_spotify_backups(backups, apply=True)

    assert only.exists()
    assert report.expired == [] and report.moved == []
    assert not trash.files_dir.exists()


def test_the_default_is_a_dry_run_that_names_files_and_bytes(
    data_dir: Path, trash: TrashBin, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] apply is not set [then] nothing moves and one INFO line names files and MiB, [else stop]."""

    backups = data_dir / "spotify" / "backups"
    old = _write(backups / "state-20261001T000000Z.db", 2 * 1024 * 1024, 40)
    _write(backups / "state-20261112T000000Z.db", 10, 1)
    caplog.set_level(logging.INFO, logger=LOGGER)

    report = age_retention.prune_spotify_backups(backups)

    assert old.exists() and report.applied is False and report.moved == []
    assert report.bytes_planned == 2 * 1024 * 1024
    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert "dry run" in line and old.name in line and "2.0 MiB" in line


def test_retention_over_a_data_dir_never_touches_stems_state_db_or_analysis(data_dir: Path, trash: TrashBin) -> None:
    """[if] retention runs over a fixture data dir [then] stems, state.db* and analysis stay, [else stop]."""

    keep = [
        _write(data_dir / "state" / "stems" / "abc" / "vocals.flac", 100, 90),
        _write(data_dir / "state" / "stems" / "opendj-performance-2026-01-01.jsonl", 100, 90),
        _write(data_dir / "state" / "state.db-wal", 100, 90),
        _write(data_dir / "analysis" / "webui-x-2026-01-01.log", 100, 90),
        _write(data_dir / "spotify" / "backups" / "state.db", 100, 90),
    ]
    _age(data_dir / "state" / "state.db", 90)
    keep.append(data_dir / "state" / "state.db")
    gone = [
        _write(data_dir / "spotify" / "backups" / "state-20260801T000000Z.db", 100, 90),
        _write(data_dir / "logs" / "webui-client-errors-2026-08-01.log", 100, 90),
    ]
    newest = _write(data_dir / "spotify" / "backups" / "state-20261112T000000Z.db", 100, 1)

    reports = [
        age_retention.prune_spotify_backups(data_dir / "spotify" / "backups", apply=True),
        age_retention.prune_daily_logs(data_dir / "logs", apply=True),
        age_retention.prune_daily_logs(data_dir / "analysis", apply=True),
        age_retention.prune(data_dir / "state", "*", kind="guard check", apply=True),
        age_retention.prune(data_dir / "state" / "stems", "*", kind="guard check", apply=True),
    ]

    assert not any(r.refused for r in reports)
    assert all(p.exists() for p in keep), [p for p in keep if not p.exists()]
    assert newest.exists()
    assert not any(p.exists() for p in gone)


@pytest.mark.requirement("PLATFORM-17287")
def test_a_new_daily_webui_log_deletes_the_old_days_by_default(tmp_path: Path, trash: TrashBin) -> None:
    """[if] the first record of a new day is logged, env unset [then] logs over 14 days are deleted, [else stop]."""

    logs = tmp_path / "logs"
    old = _write(logs / "webui-visitors-2026-10-01.log", 50, 40)
    day13 = _write(logs / "webui-visitors-2026-11-01.log", 50, 13)
    recent = _write(logs / "webui-visitors-2026-11-10.log", 50, 3)
    other = _write(logs / "engine.log", 50, 40)

    assert append_json_record(daily_log_path(logs, "webui-visitors", time.gmtime()), {"a": 1})

    assert not old.exists() and day13.exists() and recent.exists() and other.exists()
    assert not trash.files_dir.exists(), "logs are unlinked, never moved to the Trash"


@pytest.mark.requirement("PLATFORM-17287")
@pytest.mark.parametrize("value", ["dry-run", "off"])
def test_the_env_opt_out_makes_log_retention_a_dry_run(
    tmp_path: Path, trash: TrashBin, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """[if] MDT_AGE_RETENTION opts out [then] old daily logs and telemetry stay, [else stop]."""

    logs = tmp_path / "logs"
    old = _write(logs / "webui-visitors-2026-10-01.log", 50, 40)
    metrics = _write(logs / "telemetry-metrics-2026-10-01.jsonl", 50, 40)
    monkeypatch.setenv(age_retention.ENV_APPLY, value)

    reports = [age_retention.prune_daily_logs(logs), age_retention.prune_telemetry_metrics(logs)]

    assert old.exists() and metrics.exists()
    assert all(r.applied is False and len(r.expired) == 1 for r in reports)


@pytest.mark.requirement("PLATFORM-17287")
def test_telemetry_metrics_older_than_14_days_are_deleted_at_the_first_write(tmp_path: Path) -> None:
    """[if] the metrics aggregator writes its first local row [then] days over 14 are deleted, [else stop]."""

    from apps.shared.telemetry.metrics import MetricsAggregator

    logs = tmp_path / "logs"
    old = _write(logs / "telemetry-metrics-2026-10-01.jsonl", 50, 40)
    recent = _write(logs / "telemetry-metrics-2026-11-10.jsonl", 50, 3)
    agg = MetricsAggregator()
    agg.log_dir = logs

    agg._write_local([{"name": "x"}], time.time())

    assert not old.exists() and recent.exists()


@pytest.mark.requirement("PLATFORM-17287")
def test_spotify_backups_stay_a_dry_run_when_logs_act_by_default(data_dir: Path, trash: TrashBin) -> None:
    """[if] env is unset [then] old backups stay put while old logs go, [else stop]."""

    backups = data_dir / "spotify" / "backups"
    old = _write(backups / "state-20261001T000000Z.db", 100, 40)
    _write(backups / "state-20261112T000000Z.db", 100, 1)
    log_ = _write(data_dir / "logs" / "webui-visitors-2026-10-01.log", 50, 40)

    backup_report = age_retention.prune_spotify_backups(backups)
    age_retention.prune_daily_logs(data_dir / "logs")

    assert old.exists() and backup_report.applied is False
    assert not log_.exists()


@pytest.mark.requirement("PLATFORM-14957")
@pytest.mark.requirement("PLATFORM-17287")
def test_the_probe_deletes_old_daily_jsonl_at_its_next_rotation_by_default(tmp_path: Path) -> None:
    """[if] a diagnostics JSONL file is older than 14 days [then] the probe's next rotation deletes it, [else stop]."""

    out = tmp_path / "OpenDJ Diagnostics" / "performance"
    old = _write(out / "opendj-performance-2026-10-01.jsonl", 1000, 40)
    recent = _write(out / "opendj-performance-2026-11-10.jsonl", 1000, 3)
    args = probe._parse_args(["--output-dir", str(out), "--max-samples", "1", "--deep-every", "0"])

    # object() has no sample(): the loop records the real probe-error record, as in production.
    assert probe._run_sampling_loop(object(), args) == 0

    assert not old.exists() and recent.exists()


@pytest.mark.requirement("PLATFORM-17287")
def test_the_probe_only_reports_when_opted_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] MDT_AGE_RETENTION=dry-run [then] the probe names old files and deletes none, [else stop]."""

    out = tmp_path / "performance"
    old = _write(out / "opendj-performance-2026-10-01.jsonl", 1000, 40)
    monkeypatch.setenv(age_retention.ENV_APPLY, "dry-run")
    args = probe._parse_args(["--output-dir", str(out), "--max-samples", "1", "--deep-every", "0"])

    assert probe._run_sampling_loop(object(), args) == 0

    assert old.exists()
    assert "age retention dry run" in capsys.readouterr().out


@pytest.mark.requirement("PLATFORM-14957")
def test_the_cli_over_a_data_dir_moves_only_the_three_patterns(
    data_dir: Path, trash: TrashBin, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the CLI runs with --apply over a data dir [then] only aged files of the 3 patterns move, [else stop]."""

    stems = _write(data_dir / "state" / "stems" / "opendj-performance-2026-01-01.jsonl", 100, 90)
    analysis = _write(data_dir / "analysis" / "webui-x-2026-01-01.log", 100, 90)
    gone = [
        _write(data_dir / "spotify" / "backups" / "state-20260801T000000Z.db", 100, 90),
        _write(data_dir / "logs" / "webui-client-errors-2026-08-01.log", 100, 90),
        _write(data_dir / "diag" / "opendj-performance-2026-08-01.jsonl", 100, 90),
    ]
    newest = _write(data_dir / "spotify" / "backups" / "state-20261112T000000Z.db", 100, 1)
    argv = ["--data-dir", str(data_dir), "--diagnostics-dir", str(data_dir / "diag")]
    argv += ["--diagnostics-dir", str(data_dir / "state" / "stems")]
    argv += ["--webui-log-dir", str(data_dir / "logs"), "--webui-log-dir", str(data_dir / "analysis")]

    assert age_retention.main(argv) == 0
    assert "dry run: would remove 3 file(s)" in capsys.readouterr().out
    assert all(p.exists() for p in gone)

    assert age_retention.main([*argv, "--apply"]) == 0

    assert not any(p.exists() for p in gone)
    assert stems.exists() and analysis.exists() and newest.exists()
    assert (data_dir / "state" / "state.db").exists()
