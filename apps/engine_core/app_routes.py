"""Chassis route surgery: health wrapper and SPA mount."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.routing import APIRoute

from apps.engine_core.app_paths import HEALTH_PATH
from apps.engine_core.config import ENGINE_VERSION, EngineBootError
from apps.webui.server.app import _SpaStaticFiles
from apps.webui.server.backend import StateBackend
from apps.webui.server.deps import get_read_state
from apps.webui.server.frontend_build import frontend_build_dir
from apps.webui.server.models import HealthOut
from apps.webui.server.routes.health import health as legacy_health


class EngineHealthOut(HealthOut):
    """Legacy health plus the handshake fields. Extension, not a rewrite."""

    contract_rev: str
    engine_version: str
    boot_id: str


def _drop_api_routes(app: FastAPI, prefix: str) -> int:
    # PLATFORM-12937: exact path, not startswith, so replacing the legacy
    # /api/v1/health keeps its sibling /api/v1/health/live liveness route.
    kept = [route for route in app.router.routes if not (isinstance(route, APIRoute) and route.path == prefix)]
    dropped = len(app.router.routes) - len(kept)
    app.router.routes[:] = kept
    return dropped


def _drop_root_placeholder(app: FastAPI) -> None:
    """Drop the legacy "/" JSON placeholder so the SPA mount can own "/".

    The legacy composition registers it even with ``mount_frontend=False``,
    and Starlette matches routes before mounts, so it would shadow the SPA
    at exactly "/". Drop-if-present, not drop-or-raise: whether legacy
    registers it depends on its own flags.
    """
    app.router.routes[:] = [
        route for route in app.router.routes if not (isinstance(route, APIRoute) and route.path == "/")
    ]


def _drop_or_raise(app: FastAPI, prefix: str, what: str) -> None:
    if _drop_api_routes(app, prefix) == 0:
        raise EngineBootError(
            f"expected to find the {what} at {prefix} but there are no routes "
            "there; the legacy composition changed shape"
        )


def _add_health_route(app: FastAPI) -> None:
    """Wrap the legacy handler rather than editing apps/webui.

    ``legacy_health`` is called unchanged and its response model is
    subclassed, so a legacy health fix lands here for free.
    """

    @app.get(
        HEALTH_PATH,
        response_model=EngineHealthOut,
        tags=["health"],
        name="engine_health",
    )
    async def engine_health(
        request: Request,
        backend: Annotated[StateBackend, Depends(get_read_state)],
    ) -> EngineHealthOut:
        base = await legacy_health(request, backend)
        return EngineHealthOut(
            **base.model_dump(),
            contract_rev=request.app.state.contract_rev,
            engine_version=ENGINE_VERSION,
            boot_id=request.app.state.engine_boot_id,
        )


def _mount_spa(app: FastAPI) -> None:
    """Mount the SPA build dir exactly as apps/webui/server/app.py does."""
    build_dir = frontend_build_dir()
    if build_dir.exists() and any(build_dir.iterdir()):
        app.mount(
            "/",
            _SpaStaticFiles(directory=str(build_dir), html=True),
            name="spa",
        )
        app.state.spa_mounted = True
        return

    @app.get("/", include_in_schema=False)
    def index_placeholder() -> dict[str, str]:
        return {
            "status": "ok",
            "message": (
                "opendj engine running without an SPA build. Build the "
                "frontend (cd apps/webui/frontend && pnpm install && "
                "pnpm build) to serve the UI here."
            ),
            "api_docs": "/docs",
            "openapi": "/openapi.json",
        }
