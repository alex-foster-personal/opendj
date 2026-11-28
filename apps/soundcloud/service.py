"""The SoundCloud API path as one object the routes hold (SC-16793).

Requirements (mini-PRD):

- ✔︎ status says configured (and which names are missing), signed in, and as whom; never a secret.
- ✔︎ sign-in is OAuth 2.1 authorization code + PKCE S256 with a single-use ``state``;
  the code exchange stores both tokens in the Keychain before answering.
- ✔︎ every call refreshes a stale token first and stores the rotated pair at once
  (SoundCloud refresh tokens are single use).
- ✔︎ an upload runs on a worker thread: joining the recording, then the multipart POST
  with byte progress; its state is pollable and a failure keeps SoundCloud's reason.
- → retries on 429: the reason and Retry-After are reported, the caller decides.

Acceptance tests (tests/soundcloud/test_service.py):

- [if] no client id is set [then] status lists OPENDJ_SOUNDCLOUD_CLIENT_ID as missing and sign-in refuses, else ⛔️
- [if] the callback brings a state the store never issued [then] it fails and stores no token, else ⛔️
- [if] the access token is stale [then] the next call refreshes and stores the new refresh token, else ⛔️
- [if] an upload is started [then] the stub receives track[title] and track[asset_data] and the operation ends succeeded with the permalink, else ⛔️
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from apps.soundcloud import client as sc
from apps.soundcloud.contract import SoundcloudStatus, SoundcloudTracksOut, SoundcloudUploadOut, UploadState
from apps.soundcloud.store import (
    ACCESS_TOKEN,
    CLIENT_SECRET_ENV,
    REFRESH_TOKEN,
    AppCredentials,
    SecretStore,
    SettingsFile,
    resolve_app_credentials,
)

HttpFactory = Callable[[], httpx.Client]


def _default_http() -> httpx.Client:
    return httpx.Client(timeout=sc.REQUEST_TIMEOUT_S, follow_redirects=False)


class NotConfigured(sc.SoundcloudError):
    """The API app is not registered on this machine yet."""


class NotSignedIn(sc.SoundcloudError):
    """No SoundCloud token is stored; sign in first."""


@dataclass
class UploadJob:
    """What an upload needs; ``resolve_audio`` may join segments, so it runs on the worker."""

    session_id: str
    resolve_audio: Callable[[], Path]
    fields: sc.UploadFields
    artwork: Path | None


@dataclass
class _Upload:
    out: SoundcloudUploadOut
    lock: threading.Lock = field(default_factory=threading.Lock)

    def set(self, **changes: object) -> None:
        with self.lock:
            self.out = self.out.model_copy(update=changes)


class SoundcloudService:
    def __init__(
        self,
        settings: SettingsFile,
        secrets: SecretStore,
        *,
        endpoints: sc.Endpoints | None = None,
        http_factory: HttpFactory = _default_http,
        environ: dict[str, str] | None = None,
    ) -> None:
        self.settings = settings
        self.secrets = secrets
        self.endpoints = endpoints or sc.Endpoints()
        self.http_factory = http_factory
        self.environ = environ
        self.pending = sc.PendingStore()
        self._uploads: dict[str, _Upload] = {}
        self._token_lock = threading.Lock()

    # ----- configuration ------------------------------------------------------
    def app(self) -> AppCredentials:
        return resolve_app_credentials(self.settings, self.secrets, self.environ)

    def _require_app(self) -> AppCredentials:
        app = self.app()
        if app.missing:
            raise NotConfigured(
                f"SoundCloud API app not set up: missing {', '.join(app.missing)}. Register one at "
                "https://soundcloud.com/you/apps (needs Artist Pro), then PUT /api/v1/soundcloud/app",
                status=503,
            )
        return app

    def set_app(self, *, client_id: str, redirect_uri: str, client_secret: str | None) -> None:
        if not redirect_uri.startswith(("http://127.0.0.1:", "http://localhost:", "https://")):
            raise sc.SoundcloudError(f"redirect_uri must be loopback http or https, got {redirect_uri}", status=422)
        if client_secret is not None:
            self.secrets.set(CLIENT_SECRET_ENV, client_secret)
        self.settings.update(client_id=client_id.strip(), redirect_uri=redirect_uri.strip())

    def status(self) -> SoundcloudStatus:
        app = self.app()
        stored = self.settings.read()
        return SoundcloudStatus(
            configured=not app.missing,
            missing=app.missing,
            signed_in=self.secrets.get(ACCESS_TOKEN) is not None,
            username=stored.get("username"),
            permalink_url=stored.get("permalink_url"),
            redirect_uri=app.redirect_uri,
        )

    # ----- sign-in ------------------------------------------------------------
    def start_sign_in(self) -> str:
        app = self._require_app()
        assert app.client_id is not None and app.redirect_uri is not None
        return sc.authorize_url(self.endpoints, app.client_id, app.redirect_uri, self.pending.create(time.time()))

    def finish_sign_in(self, *, code: str, state: str) -> SoundcloudStatus:
        pending = self.pending.consume(state, time.time())
        app = self._require_app()
        assert app.client_id is not None and app.client_secret is not None and app.redirect_uri is not None
        with self.http_factory() as http:
            tokens = sc.exchange_code(
                http,
                self.endpoints,
                client_id=app.client_id,
                client_secret=app.client_secret,
                redirect_uri=app.redirect_uri,
                code=code,
                code_verifier=pending.code_verifier,
            )
            self._store_tokens(tokens)
            profile = sc.me(http, self.endpoints, tokens.access_token)
        self.settings.update(username=profile.get("username"), permalink_url=profile.get("permalink_url"))
        return self.status()

    def sign_out(self) -> SoundcloudStatus:
        for name in (ACCESS_TOKEN, REFRESH_TOKEN):
            self.secrets.delete(name)
        self.settings.update(expires_at=None, username=None, permalink_url=None)
        return self.status()

    def _store_tokens(self, tokens: sc.TokenSet) -> None:
        self.secrets.set(ACCESS_TOKEN, tokens.access_token)
        if tokens.refresh_token is not None:
            self.secrets.set(REFRESH_TOKEN, tokens.refresh_token)
        self.settings.update(expires_at=tokens.expires_at)

    def access_token(self, http: httpx.Client) -> str:
        """A fresh access token, refreshing (and storing the rotated pair) when stale."""
        with self._token_lock:
            access = self.secrets.get(ACCESS_TOKEN)
            if access is None:
                raise NotSignedIn("not signed in to SoundCloud; POST /api/v1/soundcloud/sign-in first", status=401)
            expires_at = self.settings.read().get("expires_at")
            if isinstance(expires_at, (int, float)) and not sc.TokenSet(access, None, float(expires_at)).stale(
                time.time()
            ):
                return access
            refresh = self.secrets.get(REFRESH_TOKEN)
            if refresh is None:
                raise NotSignedIn(
                    "the SoundCloud token expired and no refresh token is stored; sign in again", status=401
                )
            app = self._require_app()
            assert app.client_id is not None and app.client_secret is not None
            tokens = sc.refresh_tokens(
                http, self.endpoints, client_id=app.client_id, client_secret=app.client_secret, refresh_token=refresh
            )
            self._store_tokens(tokens)
            return tokens.access_token

    # ----- reads ----------------------------------------------------------------
    def list_tracks(self, *, limit: int, next_href: str | None = None) -> SoundcloudTracksOut:
        with self.http_factory() as http:
            rows, nxt = sc.my_tracks(http, self.endpoints, self.access_token(http), limit=limit, next_href=next_href)
        return SoundcloudTracksOut(source="api", tracks=rows, next_href=nxt)

    # ----- uploads --------------------------------------------------------------
    def start_upload(self, job: UploadJob) -> SoundcloudUploadOut:
        self._require_app()
        if self.secrets.get(ACCESS_TOKEN) is None:
            raise NotSignedIn("not signed in to SoundCloud; POST /api/v1/soundcloud/sign-in first", status=401)
        upload_id = uuid.uuid4().hex
        upload = _Upload(
            SoundcloudUploadOut(upload_id=upload_id, session_id=job.session_id, state="queued", title=job.fields.title)
        )
        self._uploads[upload_id] = upload
        threading.Thread(
            target=self._run_upload, args=(upload, job), name=f"sc-upload-{upload_id[:8]}", daemon=True
        ).start()
        return upload.out

    def upload_status(self, upload_id: str) -> SoundcloudUploadOut | None:
        upload = self._uploads.get(upload_id)
        return None if upload is None else upload.out

    def uploads(self) -> list[SoundcloudUploadOut]:
        return [upload.out for upload in self._uploads.values()]

    def _run_upload(self, upload: _Upload, job: UploadJob) -> None:
        def _state(state: UploadState, **changes: object) -> None:
            upload.set(state=state, **changes)

        try:
            _state("joining")
            audio = job.resolve_audio()
            _state("uploading", bytes_total=audio.stat().st_size)
            with self.http_factory() as http:
                created = sc.upload_track(
                    http,
                    self.endpoints,
                    self.access_token(http),
                    audio=audio,
                    fields=job.fields,
                    artwork=job.artwork,
                    on_progress=lambda sent: upload.set(bytes_sent=sent),
                )
            row = sc.track_row(created)
            _state("succeeded", track_id=row.id, permalink_url=row.permalink_url)
        except (RuntimeError, ValueError, OSError, httpx.HTTPError) as exc:  # lands on the operation, the only reporter
            _state("failed", error=f"{type(exc).__name__}: {exc}")


__all__ = ["NotConfigured", "NotSignedIn", "SoundcloudService", "UploadJob"]
