"""A loopback stand-in for SoundCloud's auth and API hosts, built from its published wire.

Not a mock of our code: a real HTTP server our real client talks to, which checks
what SoundCloud documents (PKCE S256 on the code exchange, single-use refresh
tokens, ``Authorization: OAuth``, the ``track[...]`` multipart names) and refuses
anything else. Live SoundCloud is not exercised here (no app is registered yet).
"""

from __future__ import annotations

import base64
import hashlib
import itertools
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from starlette.datastructures import UploadFile

from apps.soundcloud.client import Endpoints
from tests.waits import start_uvicorn_in_thread

CLIENT_ID = "stub-client"
CLIENT_SECRET = "stub-secret"


@dataclass
class StubState:
    #: code -> PKCE challenge it was issued for (tests issue codes, as SoundCloud's consent page would).
    codes: dict[str, str] = field(default_factory=dict)
    access_tokens: set[str] = field(default_factory=set)
    refresh_tokens: set[str] = field(default_factory=set)
    uploads: list[dict[str, Any]] = field(default_factory=list)
    tracks: list[dict[str, Any]] = field(default_factory=list)
    counter: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    expires_in: int = 3600
    rate_limited: bool = False

    def issue(self) -> tuple[str, str]:
        n = next(self.counter)
        access, refresh = f"access-{n}", f"refresh-{n}"
        self.access_tokens.add(access)
        self.refresh_tokens.add(refresh)
        return access, refresh


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _grant(state: StubState, form: Any) -> dict[str, Any]:
    if form.get("client_id") != CLIENT_ID or form.get("client_secret") != CLIENT_SECRET:
        raise HTTPException(status_code=401, detail="bad client")
    grant = form.get("grant_type")
    if grant == "authorization_code":
        challenge = state.codes.pop(str(form.get("code")), None)
        if challenge is None or _challenge(str(form.get("code_verifier"))) != challenge:
            raise HTTPException(status_code=400, detail="invalid_grant")
    elif grant == "refresh_token":
        refresh = str(form.get("refresh_token"))
        if refresh not in state.refresh_tokens:
            raise HTTPException(status_code=400, detail="invalid_grant (refresh tokens are single use)")
        state.refresh_tokens.discard(refresh)
    else:
        raise HTTPException(status_code=400, detail="unsupported_grant_type")
    access, refresh = state.issue()
    return {"access_token": access, "refresh_token": refresh, "expires_in": state.expires_in, "token_type": "bearer"}


def build_stub(state: StubState) -> FastAPI:
    app = FastAPI()

    def _auth(request: Request) -> None:
        header = request.headers.get("authorization", "")
        if not header.startswith("OAuth ") or header.removeprefix("OAuth ") not in state.access_tokens:
            raise HTTPException(status_code=401, detail="bad token")
        if state.rate_limited:
            raise HTTPException(status_code=429, detail="slow down", headers={"Retry-After": "30"})

    @app.post("/oauth/token")
    async def token(request: Request) -> dict[str, Any]:
        return _grant(state, await request.form())

    @app.get("/me")
    def me(request: Request) -> dict[str, Any]:
        _auth(request)
        return {"username": "alexfdj", "permalink_url": "https://soundcloud.com/alexfdj"}

    @app.get("/me/tracks")
    def me_tracks(request: Request, limit: int = 50, linked_partitioning: str = "", offset: int = 0) -> dict[str, Any]:
        _auth(request)
        if linked_partitioning != "true":
            raise HTTPException(status_code=400, detail="unpaginated form is deprecated")
        page = state.tracks[offset : offset + limit]
        more = offset + limit < len(state.tracks)
        base = str(request.base_url).rstrip("/")
        nxt = f"{base}/me/tracks?linked_partitioning=true&limit={limit}&offset={offset + limit}" if more else None
        return {"collection": page, "next_href": nxt}

    @app.post("/tracks", status_code=201)
    async def upload(request: Request) -> dict[str, Any]:
        _auth(request)
        return await _record_upload(state, request)

    return app


async def _record_upload(state: StubState, request: Request) -> dict[str, Any]:
    form = await request.form()
    title, asset = form.get("track[title]"), form.get("track[asset_data]")
    if not isinstance(title, str) or not isinstance(asset, UploadFile):
        raise HTTPException(status_code=422, detail="track[title] and track[asset_data] are required")
    sharing = str(form.get("track[sharing]") or "public")
    if sharing not in ("public", "private"):
        raise HTTPException(status_code=422, detail="sharing")
    artwork = form.get("track[artwork_data]")
    state.uploads.append(
        {
            "title": title,
            "description": form.get("track[description]"),
            "tag_list": form.get("track[tag_list]"),
            "genre": form.get("track[genre]"),
            "sharing": sharing,
            "asset_name": asset.filename,
            "asset_type": asset.content_type,
            "asset_bytes": len(await asset.read()),
            "artwork_bytes": len(await artwork.read()) if isinstance(artwork, UploadFile) else None,
            "content_length": request.headers.get("content-length"),
        }
    )
    n = len(state.uploads)
    track = {
        "id": 1000 + n,
        "urn": f"soundcloud:tracks:{1000 + n}",
        "title": title,
        "permalink_url": f"https://soundcloud.com/alexfdj/set-{n}",
        "playback_count": 0,
        "sharing": sharing,
    }
    state.tracks.insert(0, track)
    return track


@contextmanager
def soundcloud_stub(state: StubState | None = None) -> Iterator[tuple[Endpoints, StubState]]:
    stub_state = state or StubState()
    config = uvicorn.Config(build_stub(stub_state), host="127.0.0.1", port=0, log_level="warning")
    server, thread = start_uvicorn_in_thread(config, what="the SoundCloud stub")
    port = server.servers[0].sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    try:
        yield Endpoints(auth_base=base, api_base=base), stub_state
    finally:
        server.should_exit = True
        thread.join(timeout=15.0)


class MemoryStore:
    """An in-process SecretStore for tests (the Keychain is the production one)."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)
