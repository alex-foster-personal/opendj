"""NOWPLAY-16836: public /now-playing/api/* routes on the LAN listener (issue #15749).

Read-only, no token, no cookie. Every request reads the engine display settings first
(``GET /api/v1/performance/remote-control/display``, the #15742 contract); ``enabled:
false`` answers 423 ``display_off`` and the ui-mirror is never read. Otherwise the engine
ui-mirror goes through ``display_state``: the state route returns it with the artwork URL
filled, the artwork route proxies the playing deck's artwork. Every answer, error or not,
carries ``Cache-Control: no-store`` so a venue screen never shows a stale track.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

from apps.webui.server.now_playing_display import DisplaySettings, display_state
from apps.webui.server.remote_control_request_support import _client, _code, _json_body

STATE_PATH = "/now-playing/api/state"
ARTWORK_PATH = "/now-playing/api/artwork"
SETTINGS_PATH = "/api/v1/performance/remote-control/display"
MIRROR_PATH = "/api/v1/state/ui-mirror"
#: The engine artwork route takes ``s``, ``m`` or ``orig``; the poster wants the full source.
ARTWORK_SIZE = "orig"
_SETTINGS_FIELDS = tuple(field.name for field in fields(DisplaySettings))


class DisplayRoutes:
    """HTTP handlers for /now-playing/api/*, reading the loopback engine."""

    def __init__(self, engine_url: str) -> None:
        self.base = engine_url.rstrip("/")

    async def get_state(self) -> Response:
        async with _client() as client:
            state = await _load_display(client, self.base)
        if isinstance(state, JSONResponse):
            return _no_store(state)
        playing = state["playing"]
        if playing is not None:
            playing["artwork"] = f"{ARTWORK_PATH}?t={quote(playing['stable_id'], safe='')}"
        return _no_store(JSONResponse(content=state))

    async def get_artwork(self) -> Response:
        async with _client() as client:
            state = await _load_display(client, self.base)
            if isinstance(state, JSONResponse):
                return _no_store(state)
            playing = state["playing"]
            if playing is None:
                return _no_store(_code(404, "nothing_playing"))
            try:
                art = await client.get(
                    f"{self.base}/api/v1/tracks/{quote(playing['stable_id'], safe='')}/artwork",
                    params={"size": ARTWORK_SIZE},
                )
            except httpx.HTTPError:
                return _no_store(_code(503, "engine_unavailable"))
        if art.status_code != 200:
            return _no_store(_code(404, "artwork_unavailable"))
        media = art.headers.get("content-type") or "application/octet-stream"
        return _no_store(Response(content=art.content, media_type=media))


# ----- engine reads


async def _fetch_settings(client: httpx.AsyncClient, base: str) -> DisplaySettings | JSONResponse:
    try:
        response = await client.get(f"{base}{SETTINGS_PATH}")
    except httpx.HTTPError:
        return _code(503, "engine_unavailable")
    if response.status_code != 200:
        return _code(503, "display_settings_unavailable")
    body = _json_body(response)
    try:
        return DisplaySettings(**{name: body[name] for name in _SETTINGS_FIELDS})
    except (KeyError, TypeError, ValueError):
        return _code(502, "display_settings_invalid")


async def _fetch_mirror(client: httpx.AsyncClient, base: str) -> dict[str, Any] | JSONResponse | None:
    """The page's ui-mirror; 409 (no page open) is read as no mirror, the idle state."""
    try:
        response = await client.get(f"{base}{MIRROR_PATH}")
    except httpx.HTTPError:
        return _code(503, "engine_unavailable")
    if response.status_code == 409:
        return None
    if response.status_code != 200:
        return _code(503, "mirror_unavailable")
    body = _json_body(response)
    if not isinstance(body, dict):
        return _code(503, "mirror_unavailable")
    return body


async def _load_display(client: httpx.AsyncClient, base: str) -> dict[str, Any] | JSONResponse:
    """Settings gate, then the mirror, then the shaped display state."""
    settings = await _fetch_settings(client, base)
    if isinstance(settings, JSONResponse):
        return settings
    if not settings.enabled:
        return _code(423, "display_off")
    mirror = await _fetch_mirror(client, base)
    if isinstance(mirror, JSONResponse):
        return mirror
    return display_state(mirror, settings, datetime.now(UTC).isoformat())


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    return response


def mount_display_routes(app: FastAPI, engine_url: str) -> None:
    """Register /now-playing/api/* on the LAN listener app."""
    api = DisplayRoutes(engine_url)
    app.add_api_route(STATE_PATH, api.get_state, methods=["GET"], response_model=None)
    app.add_api_route(ARTWORK_PATH, api.get_artwork, methods=["GET"], response_model=None)


__all__ = ["mount_display_routes"]
