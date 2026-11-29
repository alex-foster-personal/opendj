"""Starter pack HTTP surface and job kind (ONBOARD-17120).

    GET  /api/v1/setup/starter-pack          what the button would install, licences,
                                             and whether it is installed (offline is a state)
    POST /api/v1/setup/starter-pack/install  queue the one-click install AS A JOB;
                                             watch it at GET /api/v1/jobs/{id}

The CLI twin is ``opendj starter-pack`` and the MCP twins are
``starter_pack_status`` / ``starter_pack_install``.

-Claude
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from apps.engine_core.jobs.api import JobOut
from apps.engine_core.jobs.runner import register_worker
from apps.engine_core.setup.jobs import SetupPayloadError
from apps.onboarding.http import load_starter_pack_config, starter_pack_status
from apps.shared.engine_app_state import data_dir_from_engine_request, jobs_store_from_engine_request

STARTER_PACK_KIND = "setup.starter-pack"

router = APIRouter(prefix="/setup/starter-pack", tags=["setup"])


def build_starter_pack_argv(payload: dict[str, Any]) -> list[str]:
    data_dir = payload.get("data_dir")
    url = payload.get("manifest_url")
    if not isinstance(data_dir, str) or not Path(data_dir).is_absolute():
        raise SetupPayloadError(f"{STARTER_PACK_KIND} data_dir must be an absolute path, got {data_dir!r}")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise SetupPayloadError(f"{STARTER_PACK_KIND} manifest_url must be an http(s) URL, got {url!r}")
    return [sys.executable, "-m", "apps.onboarding.starter_pack.worker", "--data-dir", data_dir, "--manifest-url", url]


register_worker(STARTER_PACK_KIND, build_starter_pack_argv)


class StarterPackTrackOut(BaseModel):
    id: str
    title: str
    artist: str
    licence: str
    licence_url: str
    source_url: str
    attribution: str


class StarterPackOut(BaseModel):
    id: str
    name: str
    version: str
    description: str
    total_bytes: int
    tracks: list[StarterPackTrackOut]


class StarterPackInstalledOut(BaseModel):
    playlist_id: str
    playlist_name: str
    tracks: int


class StarterPackStatusOut(BaseModel):
    manifest_url: str
    manifest_url_source: str
    state: str  # available | installed | offline | not_published | unavailable
    error: str | None
    message: str | None
    pack: StarterPackOut | None
    installed: StarterPackInstalledOut | None


@router.get("", response_model=StarterPackStatusOut)
def starter_pack(request: Request) -> dict[str, Any]:
    url = load_starter_pack_config().manifest_url
    return starter_pack_status(data_dir=data_dir_from_engine_request(request), manifest_url=url)


@router.post("/install", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def install_starter_pack(request: Request) -> dict[str, Any]:
    """Idempotent: while an install is active, answer that job instead of starting a second."""
    store = jobs_store_from_engine_request(request)
    payload = {
        "data_dir": str(data_dir_from_engine_request(request)),
        "manifest_url": load_starter_pack_config().manifest_url,
    }
    try:
        build_starter_pack_argv(payload)
    except SetupPayloadError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, {"code": "setup_payload_invalid", "message": str(exc)}
        ) from exc
    row, _created = store.enqueue_unless_active(
        STARTER_PACK_KIND, payload, conflicts=lambda active: active[0].id if active else None
    )
    return row


__all__ = ["STARTER_PACK_KIND", "build_starter_pack_argv", "router"]
