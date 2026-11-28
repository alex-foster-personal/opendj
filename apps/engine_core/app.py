"""``create_app(cfg)`` -- the engine chassis around the legacy routers.

The legacy FastAPI composition is REUSED, not reimplemented: this module
calls ``apps.webui.server.app.create_app`` and then applies three
chassis-level edits.

1. The legacy progress router stays mounted. Read and write for the fan-out
   ledger share ``apps/webui/server/routes/progress.py``.
2. ``/api/v1/health`` is replaced by a wrapper that calls the legacy handler
   and adds contract_rev / engine_version / boot_id. The legacy route
   function is untouched -- only the response is extended.
3. Jobs endpoints and the ``/api/v1/events`` socket are added, then the SPA
   is mounted LAST, because a Mount at "/" matches every path and would
   shadow anything registered after it.

IMPORTANT: importing this module imports ``apps.webui.server.app``, which
resolves its paths (and builds a default app) at import time. ``MDT_DATA_DIR``
must therefore already be set -- see ``config.apply_env_contract``, which
``serve`` calls before it imports this module.

Implementation lives in ``app_legacy``, ``app_wiring``, ``app_jobs``,
``app_lifespan``, and ``app_routes``; this module is the public facade.
"""

from __future__ import annotations

import uuid

from fastapi import FastAPI

from apps.engine_core.app_jobs import _register_job_kinds
from apps.engine_core.app_legacy import compose_legacy
from apps.engine_core.app_lifespan import _wrap_lifespan
from apps.engine_core.app_paths import EVENTS_PATH, HEALTH_PATH, PROGRESS_PREFIX
from apps.engine_core.app_routes import (
    EngineHealthOut,
    _add_health_route,
    _drop_or_raise,
    _drop_root_placeholder,
)
from apps.engine_core.app_wiring import wire_engine_chassis
from apps.engine_core.config import ENGINE_VERSION, EngineConfig, prepare_layout
from apps.engine_core.lock import EngineLock
from apps.shared.sync_bind_guard import assert_sync_bind_allowed
from apps.webui.server import boot_grace
from apps.webui.server.request_guard import assert_request_guard_bind_allowed


def create_daemon_app(cfg: EngineConfig, *, lock: EngineLock | None = None) -> FastAPI:
    """The engine the desktop shell runs: :func:`create_app` plus the daemon-only boot grace.

    PERF-BOOT-01: the background scanners (coverage drain, coverage re-measure, path availability
    refresher) hold their first pass until the launch's ``GET /tracks/index`` is served, or
    ``BOOT_GRACE_S``. Only a daemon entry point arms it, so tests that build ``create_app`` alone
    keep their scanners starting at once. The webui daemon armed it (``app_boot``); this engine
    entry never did, so the packaged app booted with every scanner competing with its library
    index (PERF-MON16 round 6).
    """
    app = create_app(cfg, lock=lock)
    boot_grace.arm(app)
    return app


def create_app(cfg: EngineConfig, *, lock: EngineLock | None = None) -> FastAPI:
    """Build the engine app. No import-time construction, no globals."""
    assert_sync_bind_allowed(cfg.host)
    assert_request_guard_bind_allowed(cfg.host)
    prepare_layout(cfg)

    boot_id = lock.boot_id if lock is not None else str(uuid.uuid4())
    app = compose_legacy(cfg)

    _drop_or_raise(app, HEALTH_PATH, "legacy health route")
    _add_health_route(app)

    store, runner, hub, availability_worker, audio_engine = wire_engine_chassis(app, cfg, boot_id=boot_id)

    _wrap_lifespan(
        app,
        cfg=cfg,
        hub=hub,
        store=store,
        runner=runner,
        lock=lock,
        availability_worker=availability_worker,
        audio_engine=audio_engine,
    )
    return app


__all__ = [
    "ENGINE_VERSION",
    "EVENTS_PATH",
    "HEALTH_PATH",
    "PROGRESS_PREFIX",
    "EngineHealthOut",
    "_drop_or_raise",
    "_drop_root_placeholder",
    "_register_job_kinds",
    "create_app",
    "create_daemon_app",
]
