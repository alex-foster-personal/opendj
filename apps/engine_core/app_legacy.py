"""Legacy webui bootstrap mirror for the engine chassis."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from apps.engine_core.config import EngineConfig
from apps.shared import platform_paths
from apps.shared.library_mode import apply_library_env, assert_ready
from apps.shared.state import db as state_db
from apps.webui.library_assets import ensure_stem_storage, stem_storage
from apps.webui.server import (
    ahead_analysis,
    analysis_autostart,
    coverage_drain,
    grid_phase_precompute,
    library_jobs_autostart,
    sampler_prerender_idle,
)
from apps.webui.server.app import create_app as legacy_create_app
from apps.webui.server.cloud_sync import probe_syncthing_status
from apps.webui.server.sqlite_backend import make_backend


def compose_legacy(cfg: EngineConfig) -> FastAPI:
    """Mirror of ``apps.webui.server.app_boot._build_default_app`` with the SPA
    mount deferred, because the chassis has routes to add after it.

    Deliberate difference: the legacy factory swallows a SqliteBackend
    construction failure and warns its way into an InMemoryBackend. That is
    exactly the silent fallback the house rules ban -- a backend that failed
    to open must stop the boot, not quietly serve an empty library.
    ``make_backend`` already returns InMemoryBackend BY DESIGN when state.db
    is simply absent, so failing fast here costs nothing legitimate.
    """
    apply_library_env()
    platform_paths.refresh_share_root()
    assert_ready()
    stems = stem_storage()
    ensure_stem_storage(stems)
    state_db_path = _create_state_store(cfg)

    return legacy_create_app(
        backend=make_backend(state_db_path),
        bind_host=cfg.host,
        hostname=os.environ.get("MUSIC_DJ_HOSTNAME"),
        syncthing_status_fn=probe_syncthing_status,
        state_db_path=str(state_db_path),
        port=cfg.port,
        stem_roots=stems.roots,
        mount_frontend=False,
        # Browser diagnostics belong to THIS engine's data dir. The legacy
        # default is a process-global path under $HOME, which left an engine
        # started with --data-dir writing outside its own sandbox and two
        # parallel lanes appending to one another's log.
        client_error_log_dir=cfg.logs_dir,
        client_event_log_dir=cfg.logs_dir,
        # Analyze-on-import: the engine is the long-lived desktop daemon, so
        # it is the process that reconciles the rekordbox-unmapped backlog.
        # Same MUSIC_DJ_AUTO_ANALYZE contract as the standalone webui daemon,
        # and arm_from_environ rather than enabled_from_environ because the
        # PACKAGED engine ships the --no-dev closure: librosa and scipy stay
        # in the optional analysis extra, so the installed app must decline to
        # arm a loop whose every drain would raise BackendNotAvailable.
        auto_analyze=analysis_autostart.arm_from_environ(os.environ),
        # FBSYNC-01: the desktop engine is where pins must sync with no manual
        # step, so it arms the CloudSync scheduler. Armed is not running: it
        # still waits for MDT_CLOUDSYNC_SCHEDULER=1 and MDT_CLOUDSYNC_HUB_URL.
        cloudsync_scheduler=True,
        # User-ordered stems and lyrics jobs (/api/v1/library-jobs) only run if
        # the daemon drains them. Same MUSIC_DJ_LIBRARY_JOBS contract as the
        # standalone webui daemon; without it the installed app queued jobs
        # that stayed pending forever.
        auto_user_jobs=library_jobs_autostart.arm_from_environ(os.environ),
        # HEALTH-05: run missing vocals/lyrics work until the health lights
        # are green. MUSIC_DJ_COVERAGE_DRAIN (on/off) arms the loop; the user
        # setting in coverage-drain.json (default on) decides whether it runs.
        auto_coverage_drain=coverage_drain.arm_from_environ(os.environ),
        # NATIVE-21: fill Preview strips and own_* lanes ahead of use.
        # MUSIC_DJ_AHEAD_ANALYSIS (on/off, default on).
        auto_ahead_analysis=ahead_analysis.arm_from_environ(os.environ),
        auto_grid_phase_precompute=grid_phase_precompute.arm_from_environ(os.environ),
        auto_sampler_prerender=sampler_prerender_idle.arm_from_environ(os.environ),
        # STEM-31 / ADR-0051: on-demand stem hydration (ADR-0024). Armed is not
        # running: it stays inert in local mode or when hydration cannot arm.
        stem_hydration=True,
    )


def _create_state_store(cfg: EngineConfig) -> Path:
    """Create and migrate ``state.db`` BEFORE a backend is chosen (#3965).

    ``make_backend`` picks by file presence: SqliteBackend when ``state.db``
    exists, InMemoryBackend when it does not. On a first run nothing had
    created it yet, so the engine bound an in-memory library for the life of
    the process. The first folder import then wrote its rows to sqlite,
    readiness (which reads sqlite directly) counted them, and ``/tracks`` and
    ``/health`` served an empty library until the app was relaunched. The
    availability worker created the file a moment after boot anyway, too
    late, and a readiness request racing that creation read a half-migrated
    schema and 500'd.

    The engine is the long-lived store owner, so an in-memory library is
    never its right answer: anything written to one is lost at exit. This
    writes no rows. An empty, fully migrated store is what every later
    reader and the import worker expect to find.
    """
    path = cfg.state_db
    state_db.open_rw(path).close()
    return path
