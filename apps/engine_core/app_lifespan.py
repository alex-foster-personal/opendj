"""Engine chassis lifespan wrapper around the legacy webui lifespan."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from apps.engine_core.app_paths import HEARTBEAT_INTERVAL_S
from apps.engine_core.audio_engine import AudioEngineSupervisor
from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.runner import JobRunner
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.library_availability import (
    LibraryAvailabilityWorker,
    attach_library_changed_probe,
)
from apps.engine_core.lock import EngineLock
from apps.engine_core.setup.folder_rescan_scheduler import folder_rescan_lifespan
from apps.engine_core.ws import TOPIC_HEALTH_CHANGED, WsHub
from apps.plugins.host import PluginRuntime
from apps.shared import events
from apps.shared.loop_lag import LoopLagMonitor
from apps.shared.shutdown_bound import (
    STOP_STEPS_DEADLINE_S,
    begin_stop_window,
    quit_reap_deadline,
    remaining_s,
    reset_stop_window,
    run_stop_steps,
)
from apps.sync_hub import first_run as cloudsync_first_run
from apps.sync_hub import policy_bootstrap as cloudsync_policy_bootstrap
from apps.sync_hub.scheduler import scheduler_lifespan
from apps.webui.server.routes import ingest_cli_procs

log = logging.getLogger(__name__)


def _wrap_lifespan(
    app: FastAPI,
    *,
    cfg: EngineConfig,
    hub: WsHub,
    store: JobStore,
    runner: JobRunner,
    lock: EngineLock | None,
    availability_worker: LibraryAvailabilityWorker,
    audio_engine: AudioEngineSupervisor,
) -> None:
    """Wrap, never replace, the legacy lifespan.

    FastAPI ignores ``on_startup``/``on_shutdown`` once a lifespan context
    exists, so registering handlers after the fact would fail silently.
    """
    legacy_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def _lifespan(instance: FastAPI) -> AsyncIterator[None]:
        reset_stop_window(instance.state)
        hub.bind(asyncio.get_running_loop())
        events.set_hub(hub)
        restore_hub_publish = attach_library_changed_probe(availability_worker, hub)
        await runner.start()
        heartbeat = asyncio.create_task(_heartbeat(lock)) if lock is not None else None
        hub.publish(
            TOPIC_HEALTH_CHANGED,
            {
                "status": "ok",
                "contract_rev": hub.contract_rev,
                "engine_version": hub.engine_version,
                "boot_id": instance.state.engine_boot_id,
                "data_dir": str(cfg.data_dir),
            },
        )
        try:
            # The CloudSync scheduler idles until cloudsync-config.json (or
            # its env overrides) turns it on, and never starts on the hub.
            # First run (#3870): a build that names a default hub writes that
            # file once, so a test user's install syncs with no prompt. An
            # existing file always wins; no default means nothing changes.
            cloudsync_dir = Path(str(instance.state.state_db_path)).resolve().parent.parent
            cloudsync_first_run.seed_default_config(cloudsync_dir, env=os.environ)
            # CLOUDSYNC-25 writes the hub file only. Remote playback still
            # needs a sync_policies row; seed portable class defaults once
            # when CloudSync is on and this machine has no cells.
            cloudsync_policy_bootstrap.ensure_enabled_spoke_policy(cloudsync_dir, env=os.environ)
            async with (
                legacy_lifespan(instance),
                scheduler_lifespan(
                    cloudsync_dir,
                    ui_mirror_provider=lambda: getattr(instance.state, "ui_mirror", None),
                ) as sched,
                # cfg.data_dir, not cloudsync_dir: same per-instance value
                # ``LibraryAvailabilityWorker(cfg.data_dir)`` above already
                # uses, rather than the module-level ``STATE_DB`` constant
                # ``cloudsync_dir`` is derived from (out of scope for #3180
                # to also re-key CloudSync onto it).
                folder_rescan_lifespan(cfg.data_dir) as folder_rescan,
            ):
                instance.state.sync_hub_scheduler = sched
                instance.state.folder_rescan_scheduler = folder_rescan
                availability_worker.start()
                audio_engine.autostart()
                plugins: PluginRuntime = instance.state.plugins
                plugins.run_startup()
                # Issue #14918: a stall of the loop logs what blocked it.
                loop_lag = LoopLagMonitor()
                instance.state.loop_lag_monitor = loop_lag
                loop_lag.start()
                try:
                    yield
                finally:
                    # First, so the teardown below is never reported as lag.
                    await loop_lag.stop()
                    # Child processes first (INSTALL-33). Job workers lead
                    # their own sessions, so the shell's SIGKILL at the end
                    # of its grace never reaches them, and a refresh step's
                    # pool workers outlive a killed engine the same way. The
                    # bounded joins after this (the audio engine, the
                    # availability worker, then the legacy lifespan's
                    # CloudSync, drain and watcher threads, up to 30 s each)
                    # may outlast that grace, so they run once nothing would
                    # be orphaned. runner.stop() runs again in the outer
                    # finally: a no-op after this one, and still the stop
                    # for a startup that failed before the yield.
                    #
                    # Both together (W43): the runner's stop is what ends the
                    # supervisor's claiming and forking, so it must not wait
                    # behind a CLI wait of up to STOP_ALL_MAX_S. While it did,
                    # a worker could fork after the quit watchdog's reap.
                    #
                    # Both bounded by the quit watchdog (W43): they must end
                    # early enough for the shared stop window below to still
                    # fit before its reap, or every quit with a CLI or a job
                    # in flight is cut short by os._exit.
                    within_s = _pre_window_budget_s()
                    await asyncio.gather(
                        asyncio.to_thread(ingest_cli_procs.stop_all, within_s),
                        runner.stop(within_s=within_s),
                    )
                    # W43: every service from here on shares ONE stop window,
                    # opened once on the app, so the nested context exits
                    # below and the legacy lifespan's own stops cannot each
                    # take a full window in turn. The schedulers are stopped
                    # here, alongside the engine's threads, rather than
                    # waiting for their context exits; those are then no-ops.
                    # The quit watchdog reaps whatever outlives the window.
                    deadline = begin_stop_window(instance.state)
                    await asyncio.gather(
                        asyncio.to_thread(
                            run_stop_steps,
                            "engine lifespan",
                            [
                                ("audio-engine", audio_engine.stop),
                                ("library-availability", availability_worker.stop),
                                ("plugins", plugins.run_shutdown),
                            ],
                            deadline=deadline,
                        ),
                        folder_rescan.stop(within_s=remaining_s(deadline)),
                        *([] if sched is None else [sched.stop(within_s=remaining_s(deadline))]),
                    )
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
            # Jobs stop while the hub is still live, so a client that is
            # still connected sees the cancellations instead of inferring
            # them from a dropped socket.
            #
            # try/finally, because a stop() that raises must not strand the
            # db handle and the hub binding: the process is going away either
            # way, and a leaked connection on the jobs db is what makes the
            # NEXT boot fight for the lock.
            try:
                await runner.stop(within_s=_pre_window_budget_s())
            finally:
                hub.publish = restore_hub_publish  # type: ignore[method-assign]
                events.set_hub(None)
                hub.unbind()
                store.close()

    app.router.lifespan_context = _lifespan


def _pre_window_budget_s() -> float | None:
    """Seconds the CLI and job stops may take, or None outside a signalled quit.

    During a quit, whatever is left before the watchdog's reap, minus the
    shared stop window that still has to run after them.
    """
    reap_at = quit_reap_deadline()
    if reap_at is None:
        return None
    return max(0.0, remaining_s(reap_at) - STOP_STEPS_DEADLINE_S)


async def _heartbeat(lock: EngineLock, interval_s: float = HEARTBEAT_INTERVAL_S) -> None:
    while True:
        await asyncio.sleep(interval_s)
        lock.heartbeat()
