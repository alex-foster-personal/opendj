"""Engine port discovery in private-path-redacted reads only THIS launch (DEVOPS-04).

Issue #1492, Wed 30 Sep 2026: the demon-llama cadence run probed a previous
run's dead port (50602) from the shared engine.log while the freshly launched
engine served on 63900, so preflight "never answered" and tracks/playlists
were posted as 0/0 for a 100-track library.

[if] a port is not this launch's scratch engine [then] run.sh never probes it, [else stop].
[if] /health counts are missing [then] the ledger says "not measured", [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.dmg_smoke_cadence_observe import parse_headed_run
from tests.scripts.dmg_smoke_harness import (
    ok_health_json,
    ok_preflight_json,
    run_smoke,
    setup_layout,
    write_gh_fixtures,
)

pytestmark = pytest.mark.requirement("DEVOPS-04")

STALE_PORT = "50602"
LIVE_PORT = "63900"


def _boot_line(port: str) -> str:
    return f"[OK] opendj engine 0.1.0 boot_id=x data_dir=/d http://127.0.0.1:{port}"


def _engine_log(home: Path) -> Path:
    return home / "Library/Application Support/com.opendj.desktop/logs/engine.log"


def _seed_stale_engine_log(home: Path, filler_lines: int = 3) -> None:
    log = _engine_log(home)
    log.parent.mkdir(parents=True, exist_ok=True)
    lines = [_boot_line(STALE_PORT)] + ["INFO:uvicorn.access: GET /api/v1/health 200"] * filler_lines
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _env(paths: dict[str, Path], **overrides: str) -> dict[str, str]:
    # No DMG_SMOKE_ENGINE_PID/PORT: the pgrep path finds nothing, so only the
    # engine.log candidate can name a port. Its listener runs from this run's
    # scratch bundle unless a test says otherwise.
    env = {
        "DMG_SMOKE_LISTENER_PID": "7777",
        "DMG_SMOKE_LISTENER_FROM_SCRATCH": "1",
        "DMG_SMOKE_PREFLIGHT_JSON": ok_preflight_json(),
        "DMG_SMOKE_HEALTH_JSON": ok_health_json(tracks=100, playlists=1),
        "DMG_SMOKE_LIVE_PORT": LIVE_PORT,
        "DMG_SMOKE_REFUSED_LOG": str(paths["build_root"].parent / "refused.log"),
        "MDT_DMG_SMOKE_PORT_DISCOVERY_TRIES": "3",
        "MDT_DMG_SMOKE_PORT_DISCOVERY_INTERVAL_S": "0",
        "MDT_DMG_SMOKE_PREFLIGHT_DEADLINE_S": "2",
        "MDT_DMG_SMOKE_PREFLIGHT_POLL_INTERVAL_S": "0",
    }
    env.update(overrides)
    return env


def _refused(paths: dict[str, Path]) -> str:
    log = paths["build_root"].parent / "refused.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def test_stale_boot_line_is_skipped_and_this_launchs_port_is_probed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"])
    _seed_stale_engine_log(home)
    proc = run_smoke(
        home,
        paths,
        extra_env=_env(paths, DMG_SMOKE_OPEN_ENGINE_LOG_LINE=_boot_line(LIVE_PORT)),
        force=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert f"[PROBE] engine port={LIVE_PORT} source=engine.log" in proc.stdout
    assert STALE_PORT not in _refused(paths), "run.sh probed the previous run's port"
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: PASS" in body
    assert "- tracks: 100 playlists: 1\n" in body


def test_rotated_log_is_read_whole_even_when_longer_than_the_old_one(tmp_path: Path) -> None:
    """The new boot line sits inside the old file's byte offset, so only the
    inode check (not the size check) can find it after a rotation."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"])
    _seed_stale_engine_log(home, filler_lines=0)
    long_boot_line = _boot_line(LIVE_PORT) + " " + "x" * 2000
    proc = run_smoke(
        home,
        paths,
        extra_env=_env(
            paths,
            DMG_SMOKE_OPEN_ENGINE_LOG_LINE=long_boot_line,
            DMG_SMOKE_OPEN_ROTATES_ENGINE_LOG="1",
        ),
        force=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert f"[PROBE] engine port={LIVE_PORT}" in proc.stdout


def test_log_port_of_another_instance_is_rejected(tmp_path: Path) -> None:
    """engine.log is shared: a live port another Open DJ instance appended
    after the snapshot must not stand in for this launch (PR #4539, P1)."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"])
    _seed_stale_engine_log(home)
    attempts = paths["preflight_attempts_file"]
    proc = run_smoke(
        home,
        paths,
        extra_env=_env(
            paths,
            DMG_SMOKE_OPEN_ENGINE_LOG_LINE=_boot_line(LIVE_PORT),
            DMG_SMOKE_LISTENER_FROM_SCRATCH="0",
            DMG_SMOKE_PREFLIGHT_ATTEMPTS_FILE=str(attempts),
        ),
        force=True,
    )
    assert proc.returncode == 1
    assert "engine port not discovered after 3 tries" in proc.stderr
    assert not attempts.exists(), "run.sh probed another instance's engine"
    assert "result: FAIL" in paths["comment_file"].read_text(encoding="utf-8")


def test_only_a_stale_port_fails_as_undiscovered_and_is_never_probed(tmp_path: Path) -> None:
    """Negative control: nothing from this launch means NO port, never the old one."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"])
    _seed_stale_engine_log(home)
    proc = run_smoke(home, paths, extra_env=_env(paths), force=True)
    assert proc.returncode == 1
    assert "engine port not discovered after 3 tries" in proc.stderr
    assert _refused(paths) == ""
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "result: FAIL" in body
    assert "- tracks: 0 playlists: 0 (not measured: no valid /health counts)" in body


def test_unmeasured_counts_still_parse_for_the_linux_observer(tmp_path: Path) -> None:
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"])
    _seed_stale_engine_log(home)
    run_smoke(home, paths, extra_env=_env(paths), force=True)
    body = paths["comment_file"].read_text(encoding="utf-8")
    headed = parse_headed_run({"body": body, "created_at": "2026-09-30T07:07:50Z"})
    assert headed is not None
    assert (headed.result, headed.tracks, headed.playlists) == ("FAIL", 0, 0)


def test_scratch_boot_line_is_found_behind_a_later_foreign_one(tmp_path: Path) -> None:
    """Every new candidate is checked newest-first, not only the last line."""
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"])
    _seed_stale_engine_log(home)
    foreign_port = "64000"
    proc = run_smoke(
        home,
        paths,
        extra_env=_env(
            paths,
            DMG_SMOKE_OPEN_ENGINE_LOG_LINE=f"{_boot_line(LIVE_PORT)}\n{_boot_line(foreign_port)}",
            DMG_SMOKE_FOREIGN_PORT=foreign_port,
        ),
        force=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert f"[PROBE] engine port={LIVE_PORT} source=engine.log" in proc.stdout


def test_health_missing_a_counter_is_not_measured_not_zero(tmp_path: Path) -> None:
    home = tmp_path / "home"
    paths = setup_layout(home)
    write_gh_fixtures(paths["fixture_dir"])
    _seed_stale_engine_log(home)
    proc = run_smoke(
        home,
        paths,
        extra_env=_env(
            paths,
            DMG_SMOKE_OPEN_ENGINE_LOG_LINE=_boot_line(LIVE_PORT),
            DMG_SMOKE_HEALTH_JSON='{"status": "ok", "state_db": {"tracks": 100}}',
        ),
        force=True,
    )
    assert proc.returncode == 1
    body = paths["comment_file"].read_text(encoding="utf-8")
    assert "- tracks: 0 playlists: 0 (not measured: no valid /health counts)" in body
