"""SoundCloud wire calls: OAuth 2.1 (authorization code + PKCE), track upload, own track list.

Facts from SoundCloud's own docs (checked Mon 23 Nov 2026, see the spec):

- authorize ``https://secure.soundcloud.com/authorize``, token
  ``https://secure.soundcloud.com/oauth/token``; PKCE S256 is required.
- Access tokens last about an hour; a refresh token is single use, so every
  refresh stores the new pair before anything else runs.
- Requests carry ``Authorization: OAuth <token>``.
- ``POST https://api.soundcloud.com/tracks`` multipart: ``track[title]`` and
  ``track[asset_data]`` required; ``track[description]``, ``track[tag_list]``
  (space separated, multiword tags in double quotes), ``track[genre]``,
  ``track[sharing]`` (public|private), ``track[artwork_data]`` (Pro) optional.
  Up to 4 GB and 24 h of audio per file.
- ``GET /me/tracks?linked_partitioning=true&limit<=200`` pages by ``next_href``.
- A 429 carries ``Retry-After``; it fails here with that number, never a silent retry.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlencode

import httpx

from apps.soundcloud.contract import SoundcloudTrackRow

# ----- configuration ------------------------------------------------------
AUTH_BASE = "https://secure.soundcloud.com"
API_BASE = "https://api.soundcloud.com"
PENDING_TTL_S = 600.0
REQUEST_TIMEOUT_S = 30.0
#: An upload of a long set is a gigabyte or more; reads may stall while SoundCloud ingests.
UPLOAD_TIMEOUT = httpx.Timeout(connect=30.0, read=600.0, write=600.0, pool=30.0)
TRACKS_PAGE_LIMIT = 200
#: Seconds before expiry at which a token counts as stale.
EXPIRY_SKEW_S = 60.0


class SoundcloudError(RuntimeError):
    """A SoundCloud call failed; ``status`` is the HTTP status when there was one."""

    def __init__(self, message: str, *, status: int | None = None, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after_s = retry_after_s


@dataclass(frozen=True)
class Endpoints:
    auth_base: str = AUTH_BASE
    api_base: str = API_BASE


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: float

    def stale(self, now: float) -> bool:
        return now >= self.expires_at - EXPIRY_SKEW_S


# ----- PKCE pending sign-ins ---------------------------------------------------
@dataclass
class PendingSignIn:
    state: str
    code_verifier: str
    created: float


@dataclass
class PendingStore:
    """``state`` -> PKCE verifier, single use, :data:`PENDING_TTL_S` old at most."""

    entries: dict[str, PendingSignIn] = field(default_factory=dict)

    def create(self, now: float) -> PendingSignIn:
        self._expire(now)
        pending = PendingSignIn(secrets.token_urlsafe(32), secrets.token_urlsafe(64), now)
        self.entries[pending.state] = pending
        return pending

    def consume(self, state: str, now: float) -> PendingSignIn:
        self._expire(now)
        pending = self.entries.pop(state, None)
        if pending is None:
            raise SoundcloudError("unknown or expired SoundCloud sign-in state; start the sign-in again", status=400)
        return pending

    def _expire(self, now: float) -> None:
        for state, pending in list(self.entries.items()):
            if now - pending.created > PENDING_TTL_S:
                del self.entries[state]


def code_challenge_for(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorize_url(endpoints: Endpoints, client_id: str, redirect_uri: str, pending: PendingSignIn) -> str:
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "code_challenge": code_challenge_for(pending.code_verifier),
        "code_challenge_method": "S256",
        "state": pending.state,
    }
    return f"{endpoints.auth_base}/authorize?{urlencode(query)}"


# ----- helpers ------------------------------------------------------------
def _raise_for(response: httpx.Response, what: str) -> None:
    if response.is_success:
        return
    retry_after = response.headers.get("Retry-After")
    retry_after_s = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else None
    body = response.text[:300]
    hint = f" (retry after {retry_after_s:g} s)" if retry_after_s is not None else ""
    raise SoundcloudError(
        f"{what} -> {response.status_code}{hint}: {body}", status=response.status_code, retry_after_s=retry_after_s
    )


def _token_set(payload: dict[str, Any], now: float) -> TokenSet:
    access = payload.get("access_token")
    if not isinstance(access, str) or not access:
        raise SoundcloudError("token endpoint answered without an access_token")
    refresh = payload.get("refresh_token")
    expires_in = payload.get("expires_in")
    if not isinstance(expires_in, (int, float)):
        raise SoundcloudError(f"token endpoint answered without a numeric expires_in: {expires_in!r}")
    return TokenSet(access, refresh if isinstance(refresh, str) and refresh else None, now + float(expires_in))


def auth_header(access_token: str) -> dict[str, str]:
    return {"Authorization": f"OAuth {access_token}", "Accept": "application/json; charset=utf-8"}


# ----- token endpoint -------------------------------------------------------
def exchange_code(
    http: httpx.Client,
    endpoints: Endpoints,
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code: str,
    code_verifier: str,
    now: float | None = None,
) -> TokenSet:
    response = http.post(
        f"{endpoints.auth_base}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "code": code,
            "code_verifier": code_verifier,
        },
        headers={"Accept": "application/json; charset=utf-8"},
    )
    _raise_for(response, "POST /oauth/token (authorization_code)")
    return _token_set(response.json(), time.time() if now is None else now)


def refresh_tokens(
    http: httpx.Client, endpoints: Endpoints, *, client_id: str, client_secret: str, refresh_token: str
) -> TokenSet:
    response = http.post(
        f"{endpoints.auth_base}/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        },
        headers={"Accept": "application/json; charset=utf-8"},
    )
    _raise_for(response, "POST /oauth/token (refresh_token)")
    return _token_set(response.json(), time.time())


# ----- API calls ------------------------------------------------------------
def me(http: httpx.Client, endpoints: Endpoints, access_token: str) -> dict[str, Any]:
    response = http.get(f"{endpoints.api_base}/me", headers=auth_header(access_token))
    _raise_for(response, "GET /me")
    return dict(response.json())


def track_row(raw: dict[str, Any]) -> SoundcloudTrackRow:
    """One API track object as a tab row; ``urn`` wins over the numeric id (API id change, Apr 2025)."""
    ident = raw.get("urn") or raw.get("id")
    if ident is None or not raw.get("permalink_url"):
        raise SoundcloudError(f"track without id or permalink_url: {sorted(raw)}")
    return SoundcloudTrackRow(
        id=str(ident),
        title=str(raw.get("title") or ""),
        permalink_url=str(raw["permalink_url"]),
        playback_count=raw.get("playback_count"),
        favoritings_count=raw.get("favoritings_count", raw.get("likes_count")),
        comment_count=raw.get("comment_count"),
        duration_ms=raw.get("duration"),
        created_at=raw.get("created_at"),
        artwork_url=raw.get("artwork_url"),
        sharing=raw.get("sharing"),
    )


def my_tracks(
    http: httpx.Client, endpoints: Endpoints, access_token: str, *, limit: int, next_href: str | None = None
) -> tuple[list[SoundcloudTrackRow], str | None]:
    """One page of the user's own tracks, newest first, and the next page's href."""
    if not 1 <= limit <= TRACKS_PAGE_LIMIT:
        raise SoundcloudError(f"limit must be 1..{TRACKS_PAGE_LIMIT}, got {limit}")
    if next_href is not None:
        if not next_href.startswith(f"{endpoints.api_base}/"):
            raise SoundcloudError(f"next_href is not a SoundCloud API URL: {next_href}")
        url, params = next_href, None
    else:
        url, params = f"{endpoints.api_base}/me/tracks", {"linked_partitioning": "true", "limit": str(limit)}
    response = http.get(url, params=params, headers=auth_header(access_token))
    _raise_for(response, "GET /me/tracks")
    payload = response.json()
    rows = payload.get("collection")
    if not isinstance(rows, list):
        raise SoundcloudError("GET /me/tracks answered without a collection list")
    nxt = payload.get("next_href")
    return [track_row(row) for row in rows], nxt if isinstance(nxt, str) and nxt else None


# ----- upload -----------------------------------------------------------------
def tag_list(tags: Iterable[str]) -> str:
    """SoundCloud's ``tag_list``: space separated, a multiword tag in double quotes."""
    out: list[str] = []
    for tag in tags:
        clean = tag.replace('"', "").strip()
        if clean:
            out.append(f'"{clean}"' if " " in clean else clean)
    return " ".join(out)


class _CountingReader:
    """A file object that reports bytes read, so the upload can show progress."""

    def __init__(self, handle: IO[bytes], on_progress: Callable[[int], None]) -> None:
        self._handle = handle
        self._on_progress = on_progress
        self._sent = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        self._sent += len(chunk)
        self._on_progress(self._sent)
        return chunk

    # httpx sizes the part from fileno() and rewinds with seek(), so the request
    # carries a Content-Length instead of a chunked body.
    def fileno(self) -> int:
        return self._handle.fileno()

    def seek(self, offset: int, whence: int = 0) -> int:
        position = self._handle.seek(offset, whence)
        self._sent = position
        return position

    def tell(self) -> int:
        return self._handle.tell()

    def __iter__(self) -> Iterator[bytes]:
        while chunk := self.read(1 << 20):
            yield chunk


@dataclass(frozen=True)
class UploadFields:
    title: str
    description: str
    tags: tuple[str, ...]
    genre: str | None
    sharing: str
    artist: str | None = None

    def form(self) -> dict[str, str]:
        data = {
            "track[title]": self.title,
            "track[description]": self.description,
            "track[sharing]": self.sharing,
            "track[downloadable]": "false",
        }
        if self.tags:
            data["track[tag_list]"] = tag_list(self.tags)
        if self.genre:
            data["track[genre]"] = self.genre
        if self.artist:
            data["track[artist]"] = self.artist
        return data


AUDIO_TYPES: dict[str, str] = {".wav": "audio/wav", ".flac": "audio/flac", ".mp3": "audio/mpeg", ".aac": "audio/aac"}
ARTWORK_TYPES: dict[str, str] = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}


def upload_track(
    http: httpx.Client,
    endpoints: Endpoints,
    access_token: str,
    *,
    audio: Path,
    fields: UploadFields,
    artwork: Path | None,
    on_progress: Callable[[int], None],
) -> dict[str, Any]:
    """POST one track; answers SoundCloud's created track object."""
    audio_type = AUDIO_TYPES.get(audio.suffix.lower())
    if audio_type is None:
        raise SoundcloudError(f"unsupported audio type {audio.suffix!r}; SoundCloud takes {sorted(AUDIO_TYPES)}")
    with audio.open("rb") as audio_fh:
        files: dict[str, Any] = {"track[asset_data]": (audio.name, _CountingReader(audio_fh, on_progress), audio_type)}
        artwork_fh = None
        try:
            if artwork is not None:
                art_type = ARTWORK_TYPES.get(artwork.suffix.lower())
                if art_type is None:
                    raise SoundcloudError(f"unsupported artwork type {artwork.suffix!r}; use {sorted(ARTWORK_TYPES)}")
                artwork_fh = artwork.open("rb")
                files["track[artwork_data]"] = (artwork.name, artwork_fh, art_type)
            response = http.post(
                f"{endpoints.api_base}/tracks",
                data=fields.form(),
                files=files,
                headers=auth_header(access_token),
                timeout=UPLOAD_TIMEOUT,
            )
        finally:
            if artwork_fh is not None:
                artwork_fh.close()
    _raise_for(response, "POST /tracks")
    return dict(response.json())


__all__ = [
    "API_BASE",
    "AUTH_BASE",
    "Endpoints",
    "PendingStore",
    "SoundcloudError",
    "TokenSet",
    "UploadFields",
    "auth_header",
    "authorize_url",
    "code_challenge_for",
    "exchange_code",
    "me",
    "my_tracks",
    "refresh_tokens",
    "tag_list",
    "track_row",
    "upload_track",
]
