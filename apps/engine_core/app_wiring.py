"""Chassis routes, jobs, and state between legacy compose and lifespan."""

from __future__ import annotations

import logging
import os
import time

from fastapi import FastAPI

from apps.engine_core.account.api import (
    account_router,
    entitlements_router,
)
from apps.engine_core.app_jobs import _register_job_kinds
from apps.engine_core.app_paths import API_PREFIX, EVENTS_PATH
from apps.engine_core.app_posture_api import add_app_posture_route
from apps.engine_core.app_routes import _drop_root_placeholder, _mount_spa
from apps.engine_core.assistant.api import router as assistant_router
from apps.engine_core.assistant.conversation_api import router as assistant_conversation_router
from apps.engine_core.assistant.duties_api import router as assistant_duties_router
from apps.engine_core.assistant.plan_api import router as assistant_plan_router
from apps.engine_core.assistant.notebook_api import router as assistant_notebook_router
from apps.engine_core.assistant.skills_api import router as assistant_skills_router
from apps.engine_core.audio_engine import AudioEngineSupervisor, autostart_from_environ
from apps.engine_core.audio_engine_api import add_audio_engine_routes
from apps.engine_core.audio_interference_api import add_audio_interference_route
from apps.engine_core.availability_api import add_availability_routes
from apps.engine_core.bluetooth_headset_mode_api import add_audio_headset_mode_route
from apps.engine_core.build_info import BUILD_IDENTITY_STATE_ATTR, add_build_info_route
from apps.engine_core.config import (
    ENGINE_VERSION,
    EngineBootError,
    EngineConfig,
)
from apps.engine_core.contract_cache import resolve_contract_rev, verify_contract_rev_later
from apps.engine_core.host_info import add_host_info_route
from apps.engine_core.jobs.api import router as jobs_router
from apps.engine_core.jobs.runner import JobRunner
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.library_availability import LibraryAvailabilityWorker
from apps.engine_core.link_clock_ws import LINK_CLOCK_WS_PATH, link_clock_endpoint
from apps.engine_core.local_update import add_app_update_routes
from apps.engine_core.perf_tier_api import add_perf_tier_route
from apps.engine_core.plugins_api import mount_plugins
from apps.engine_core.rescue_api import add_rescue_routes
from apps.engine_core.setup.api import router as setup_router
from apps.engine_core.setup.dj_apps import router as dj_apps_router
from apps.engine_core.setup.starter_pack_api import router as starter_pack_router
from apps.engine_core.sample_helper_stems import enqueue_sample_helper_stems
from apps.engine_core.stems_wiring import wire_stems_truth
from apps.engine_core.update_channel import add_update_apply_route, add_update_check_route
from apps.engine_core.ws import WsHub, events_endpoint
from apps.feature_flags import load_flags
from apps.shared import platform_paths
from apps.stems.api import router as stems_plan_router
from apps.stems.live_capability import assess_install_once
from apps.stems.live_capability_api import router as live_stems_capability_router
from apps.webui.server.routes import label_tasks as label_tasks_routes

log = logging.getLogger(__name__)


def wire_engine_chassis(
    app: FastAPI,
    cfg: EngineConfig,
    *,
    boot_id: str,
) -> tuple[
    JobStore,
    JobRunner,
    WsHub,
    LibraryAvailabilityWorker,
    AudioEngineSupervisor,
]:
    store = JobStore(cfg.jobs_db, boot_id=boot_id, owner_pid=os.getpid())
    recovered = store.recover()
    if recovered:
        log.warning(
            "engine boot %s recovered %d job(s) left by a previous engine: %s",
            boot_id,
            len(recovered),
            [job["id"] for job in recovered],
        )
    runner = JobRunner(store)
    # The chassis ships zero kinds; each kind opts in here. Registration is
    # process-global and idempotent, and it must happen before the jobs router
    # can be reached, or an enqueue for a real kind would 400 as unknown.
    _register_job_kinds(app)
    # Sample-helper stem picks use the same job store, worker validation and
    # duplicate adoption as every other stems.separate caller.
    app.state.sample_helper_stems_enqueue = enqueue_sample_helper_stems
    # STEM-59: a stems job ends succeeded only on measured bundles, in the
    # roots this app's coverage reads. Bound to this runner so a second
    # engine in-process cannot retarget the measurement.
    wire_stems_truth(app, runner)
    # Issue #11193: stem A/B/C label tasks mount on the legacy app; keep the
    # router import beside stems wiring so agent-native boots load the module.
    _ = label_tasks_routes.router
    app.include_router(jobs_router, prefix=API_PREFIX)
    # Engine-only: the plan describes a run only an engine can start.
    app.include_router(stems_plan_router, prefix=API_PREFIX)
    app.include_router(live_stems_capability_router, prefix=API_PREFIX)
    # Importing the setup router is also what REGISTERS its job kind, so the
    # order matters: the jobs surface must be able to build a worker for
    # setup.import-rekordbox before anything can enqueue one.
    app.include_router(setup_router, prefix=API_PREFIX)
    app.include_router(dj_apps_router, prefix=API_PREFIX)
    app.include_router(starter_pack_router, prefix=API_PREFIX)
    # The sidebar assistant that keeps the user company while that import
    # runs. Stateless and dependency-free -- it reads its key and model off
    # the environment, so it needs nothing from app.state.
    app.include_router(assistant_router, prefix=API_PREFIX)
    app.include_router(assistant_conversation_router, prefix=API_PREFIX)
    app.include_router(assistant_duties_router, prefix=API_PREFIX)
    app.include_router(assistant_plan_router, prefix=API_PREFIX)
    app.include_router(assistant_notebook_router, prefix=API_PREFIX)
    app.include_router(assistant_skills_router, prefix=API_PREFIX)
    # The commercial seam: account management and the entitlement resolver.
    # Both ship inert -- there are no paid features -- but they are registered
    # here so the committed OpenAPI contract carries them and an agent can
    # drive the same surfaces the account panel does. GET /api/v1/flags mounts
    # on the wrapped legacy app instead (issue #5789).
    app.include_router(entitlements_router, prefix=API_PREFIX)
    app.include_router(account_router, prefix=API_PREFIX)
    app.add_api_websocket_route(EVENTS_PATH, events_endpoint, name="events")
    app.add_api_websocket_route(LINK_CLOCK_WS_PATH, link_clock_endpoint, name="link_clock")
    # Identity before the SPA mount, like every other route: a Mount at "/"
    # swallows anything registered after it. platform_paths.PROJECT_ROOT is
    # the checkout root in a dev boot and the payload's app/ dir in a bundled
    # one, which is exactly the distinction the resolver switches on.
    add_build_info_route(app, environ=dict(os.environ), repo_root=platform_paths.PROJECT_ROOT)
    add_host_info_route(app, data_dir=cfg.data_dir)
    add_perf_tier_route(app, data_dir=cfg.data_dir)
    add_app_posture_route(app, data_dir=cfg.data_dir)
    add_audio_interference_route(app)
    add_audio_headset_mode_route(app)
    build_identity = getattr(app.state, BUILD_IDENTITY_STATE_ATTR)
    if build_identity.info is not None and build_identity.info.source == "payload":
        # An installed engine owns the first-run assessment. A checkout has no
        # record because its development host is not the user's installed app.
        app.state.live_stems_capability = assess_install_once(cfg.data_dir)
    # The update channel, mounted AFTER build-info because it reads the
    # identity that route resolves onto app.state. It reports only: applying
    # an update is the desktop shell's Tauri updater, which owns signature
    # verification. Here so an agent and a browser tab can ask the same
    # question the shell's button asks.
    add_update_check_route(app)
    add_update_apply_route(app)
    # Restart to update (INSTALL-39/40): an agent flags a local build ready,
    # the tray shows the nudge, and the shell's updater installs it.
    add_app_update_routes(app, data_dir=cfg.data_dir)
    availability_worker = LibraryAvailabilityWorker(cfg.data_dir)
    add_availability_routes(app, availability_worker)
    # Plan 20-02: this engine supervises odj-audio (the shell only bundles it
    # and sets ODJ_AUDIO_BIN). ODJ_AUDIO_ENGINE is read here so a bad value
    # stops the boot rather than surfacing on the first request.
    try:
        autostart_from_environ(os.environ)
    except ValueError as exc:
        raise EngineBootError(str(exc)) from exc
    audio_engine = AudioEngineSupervisor(environ=dict(os.environ), repo_root=platform_paths.PROJECT_ROOT)
    add_audio_engine_routes(app, audio_engine)
    app.state.engine_cfg = cfg
    add_rescue_routes(app)
    # The legacy app mounted the played-set routes (issue #13522); pin their store here.
    app.state.session_played_data_dir = cfg.data_dir
    # The plugin store, and every module the user enabled (PLUG-6522e). Last
    # among the API routes so a module's routes can be checked against every
    # core route, and before the SPA mount, which would shadow them. Changes
    # made in the store apply here, at the next start, never mid-session.
    mount_plugins(app, cfg.data_dir)

    _drop_root_placeholder(app)
    _mount_spa(app)

    # PERF16 round 11: an installed build reads its rev from the cache; a hit is verified after start.
    rev_started = time.perf_counter()
    contract_rev, contract_rev_how, contract_key = resolve_contract_rev(app, cfg.data_dir)
    log.info("contract_rev %s from %s in %.3f s", contract_rev, contract_rev_how, time.perf_counter() - rev_started)
    hub = WsHub(contract_rev=contract_rev, engine_version=ENGINE_VERSION)
    if contract_rev_how == "cache" and contract_key is not None:

        def _correct_rev(true_rev: str) -> None:
            app.state.contract_rev = true_rev
            hub.contract_rev = true_rev

        verify_contract_rev_later(app, cfg.data_dir, contract_key, contract_rev, _correct_rev)
    app.state.engine_boot_id = boot_id
    app.state.contract_rev = contract_rev
    app.state.jobs_store = store
    app.state.jobs_runner = runner
    app.state.event_hub = hub
    # FLAG-03: read at STARTUP, from a local file, with no network. Resolving
    # per request would turn a deploy-time decision into a runtime one and let
    # a half-written file change behaviour mid-request. A malformed file
    # raises here and stops the boot rather than degrading into defaults.
    app.state.feature_flags = load_flags(cfg.data_dir)
    app.state.availability_worker = availability_worker

    return store, runner, hub, availability_worker, audio_engine
