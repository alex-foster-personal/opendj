"""Domain job-kind registration for the engine chassis."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from apps.analysis import anlz_cache_job
from apps.cloud import job as cloud_job
from apps.engine_core.jobs.runner import (
    register_finish_observer,
    register_progress_observer,
    register_reconcile,
    register_worker,
)
from apps.engine_core.setup.jobs import SETUP_IMPORT_KIND
from apps.engine_core.setup.library_events import on_setup_import_progress
from apps.stems import job as stems_job
from apps.webui.server import coverage_stems_jobs


def _register_job_kinds(app: FastAPI | None = None) -> None:
    """Wire every domain's job kind into the chassis registry.

    THE COMPOSITION ROOT, and the only place that knows both halves. The
    chassis ships zero kinds and a domain package must not import the chassis
    (that is a package cycle the architecture gate fails on), so the wiring
    lands here, where the engine already depends on both by definition.

    Idempotent: the registries are plain dicts keyed by kind, so a second
    create_app in the same process (every test module that builds an app)
    rebinds the same functions rather than accumulating them.
    """
    register_worker(stems_job.JOB_KIND, stems_job.build_argv)
    register_progress_observer(stems_job.JOB_KIND, stems_job.on_progress)
    register_reconcile(stems_job.JOB_KIND, stems_job.reconcile_from_disk)
    # ENRICH-04: a failed run reaches coverage.failed.stems, not only the jobs store.
    register_finish_observer(stems_job.JOB_KIND, coverage_stems_jobs.record_stems_job_failure)

    def _on_setup_import_progress(job: dict[str, Any], line: dict[str, Any]) -> None:
        def _drop_reconcile_summary_cache() -> None:
            cache = getattr(app.state, "reconcile_summary_cache", None) if app is not None else None
            if cache is not None:
                cache.invalidate()

        on_setup_import_progress(
            job,
            line,
            on_tracks_replaced=_drop_reconcile_summary_cache if app is not None else None,
        )

    register_progress_observer(SETUP_IMPORT_KIND, _on_setup_import_progress)
    register_worker(cloud_job.JOB_KIND, cloud_job.build_argv)
    register_reconcile(cloud_job.JOB_KIND, cloud_job.reconcile_from_disk)
    from apps.webui.server.rb_vendor_pkg import anlz_cache_rebuild

    register_worker(anlz_cache_job.JOB_KIND, anlz_cache_job.build_argv)
    register_reconcile(anlz_cache_job.JOB_KIND, anlz_cache_rebuild.reconcile_from_disk)
