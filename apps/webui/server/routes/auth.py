"""Google sign-in endpoints for the webui daemon.

Full agent-native parity with the user bauble in the UI -- every step the
browser takes has an HTTP equivalent an agent can drive:

  POST /api/v1/auth/login     -> {authorization_url, state, redirect_uri}
  GET  /api/v1/auth/callback  -> Google's loopback redirect target; plants
                                 the session cookie and bounces to the SPA
  GET  /api/v1/auth/me        -> signed-in user or signed-out envelope (HTTP 200)
  POST /api/v1/auth/claim     -> desktop handoff: the app window claims the
                                 session a system-browser consent finished
                                 (``apps.webui.server.auth_handoff``)
  POST /api/v1/auth/logout    -> drops the session and clears the cookie

Cookie model: the browser holds an opaque token in an httpOnly cookie, the
daemon holds its sha256 alongside the Google refresh token. The browser
never sees a Google token, and the session outlives both a daemon restart
and a browser restart because it lives in ``private-path-redacted``.
"""
from __future__ import annotations

import html
import os
from urllib.parse import quote, urlparse

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from apps.webui.server.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL,
    AuthConfigError,
    AuthFlowError,
    GoogleOAuthConfig,
    PendingLogin,
    PendingLoginStore,
    SessionStore,
    SessionUser,
    build_authorization_url,
    callback_url_for_origin,
    exchange_code,
)
from apps.webui.server.auth_handoff import ClaimOutcome, ClaimRefused, HandoffStore
from apps.webui.server.auth_timing import AuthTimer, last_capture
from apps.webui.server.ui_url import NAMED_LOCAL_HOST

router = APIRouter(prefix="/auth", tags=["auth"])
MOUNT_UNDER_API_PREFIX = True

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


# ----- request-scoped singletons -----------------------------------------


def _pending_logins(request: Request) -> PendingLoginStore:
    """The app-wide pending-login store, created on first use."""
    store = getattr(request.app.state, "pending_logins", None)
    if store is None:
        store = PendingLoginStore()
        request.app.state.pending_logins = store
    return store


def _handoffs(request: Request) -> HandoffStore:
    """The app-wide desktop handoff store, created on first use."""
    store = getattr(request.app.state, "auth_handoffs", None)
    if store is None:
        store = HandoffStore()
        request.app.state.auth_handoffs = store
    return store


def _session_store(request: Request) -> SessionStore:
    """The app-wide session store over this app's configured state DB."""
    store = getattr(request.app.state, "session_store", None)
    if store is None:
        store = SessionStore(request.app.state.state_db_path)
        request.app.state.session_store = store
    return store


def session_store(request: Request) -> SessionStore:
    """THE session store for this app, for any router that needs one.

    Public because ``/api/v1/account`` (``apps.engine_core.account.api``) has
    to resolve the same cookie against the same store. A second SessionStore
    built from the same path would work but would be a second answer to
    "which store", and app.state is where the first one is cached.
    """
    return _session_store(request)


def signed_in_user(request: Request) -> SessionUser | None:
    """The user behind this request's cookie, or None when signed out.

    Signed out is a legitimate state everywhere in this app (sign-in is
    identity, never authorisation), so this returns None rather than raising;
    a route that needs a user can use ``require_signed_in_user`` to retain
    its own 401 refusal wording.
    """
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    return _session_store(request).resolve(token)


def require_signed_in_user(request: Request, *, message: str) -> SessionUser:
    """Resolve the signed-in user or refuse with the caller's message."""
    user = signed_in_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_REQUIRED", "message": message},
        )
    return user


def _oauth_config() -> GoogleOAuthConfig:
    """Load Google credentials, or 503 with the provisioning runbook."""
    try:
        return GoogleOAuthConfig.from_env(dict(os.environ))
    except AuthConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "AUTH_NOT_CONFIGURED", "message": str(exc)},
        ) from exc


# ----- origin resolution --------------------------------------------------


def _validate_loopback_origin(origin: str) -> str:
    """Return ``origin`` normalised, or 422 if it is not http loopback.

    Guards two things at once: an open redirect out of the callback, and a
    session cookie being planted on an origin the daemon does not serve.

    UIURL-01: ``opendj.localhost`` is routed through its loopback twin
    ``127.0.0.1`` on the same port. Google's installed-app redirect rule
    accepts loopback IP literals and ``localhost`` only, so the named host
    can never be a redirect target; the sign-in completes on the
    ``127.0.0.1`` address of the same engine instead of failing.
    """
    parsed = urlparse(origin)
    try:
        origin_port = parsed.port
    except ValueError:
        # urlparse raises on a non-numeric or out-of-range port; that is a
        # malformed client origin, so it gets the same 422 as any other.
        origin_port = None
        valid = False
    else:
        valid = parsed.scheme == "http"
    if valid and parsed.hostname == NAMED_LOCAL_HOST and origin_port:
        return f"http://127.0.0.1:{origin_port}"
    if not valid or parsed.hostname not in _LOOPBACK_HOSTS:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "AUTH_ORIGIN_INVALID",
                "message": (
                    f"sign-in origin must be http loopback, got {origin!r}. "
                    "The webui is a local-first daemon; it will not redirect "
                    "a sign-in anywhere else."
                ),
            },
        )
    port = f":{origin_port}" if origin_port else ""
    return f"http://{parsed.hostname}{port}"


def _resolve_origin(request: Request, requested: str | None) -> str:
    """Pick the browser origin this sign-in belongs to.

    Precedence, explicit rather than implied:
      1. the ``origin`` field in the request body (an agent driving the
         flow with curl, which sends no Origin header)
      2. the Origin header (the SPA's own fetch)
      3. this daemon's own loopback origin (the SPA served from the built
         bundle, same port as the API)
    """
    if requested:
        return _validate_loopback_origin(requested)
    header_origin = request.headers.get("origin")
    if header_origin:
        return _validate_loopback_origin(header_origin)
    port = getattr(request.app.state, "port", None)
    if port is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "AUTH_ORIGIN_UNRESOLVED",
                "message": (
                    "cannot determine the browser origin for this sign-in: "
                    "no 'origin' in the body, no Origin header, and the "
                    "daemon has no configured port. Pass "
                    '{"origin": "http://127.0.0.1:<frontend-port>"}.'
                ),
            },
        )
    return f"http://127.0.0.1:{port}"


def _sanitize_return_to(return_to: str | None) -> str:
    """Return a same-origin SPA path, or ``/`` when ``return_to`` is unsafe."""
    if not return_to:
        return "/"
    if not return_to.startswith("/") or return_to.startswith("//"):
        return "/"
    if "\\" in return_to or "://" in return_to:
        return "/"
    if any(ch.isspace() for ch in return_to):
        return "/"
    return return_to


def _spa_origin_from_redirect_uri(redirect_uri: str) -> str:
    return redirect_uri.removesuffix("/api/v1/auth/callback")


def _loopback_spa_origin(request: Request) -> str:
    port = getattr(request.app.state, "port", None)
    if port is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "AUTH_ORIGIN_UNRESOLVED",
                "message": "cannot determine the browser origin for this callback",
            },
        )
    return f"http://127.0.0.1:{port}"


def _redirect_with_auth_error(
    spa_origin: str, return_to: str, message: str
) -> RedirectResponse:
    encoded = quote(message, safe="")
    return RedirectResponse(
        url=f"{spa_origin}{return_to}?opendj_auth_error={encoded}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


# ----- models -------------------------------------------------------------


class LoginIn(BaseModel):
    model_config = ConfigDict(frozen=True)

    origin: str | None = None
    """Loopback origin the browser is on, e.g. http://127.0.0.1:9418.
    Omit when calling from the SPA -- the Origin header covers it."""

    return_to: str | None = None
    """Same-origin SPA path to return to after consent, e.g. /performance."""

    handoff: bool = False
    """True when consent finishes in ANOTHER browser (the desktop shell's
    system browser): the callback then plants no cookie there, and this
    caller claims the session with ``POST /auth/claim``."""


class LoginOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    authorization_url: str
    state: str
    redirect_uri: str
    claim_secret: str | None = None
    """Only for a ``handoff`` login: the second half of the claim, returned
    here and nowhere else (never in a URL). Null otherwise."""


class ClaimIn(BaseModel):
    """A desktop claim. Names the handoff; never carries a session id."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: str = Field(min_length=1, max_length=256)
    claim_secret: str = Field(min_length=1, max_length=256)


class ClaimPendingOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str = "pending"


class MeUserOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    google_sub: str
    email: str
    name: str | None
    avatar_url: str | None
    created_at: str


class MeOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    signed_in: bool
    user: MeUserOut | None

    @classmethod
    def of(cls, user: SessionUser | None) -> MeOut:
        if user is None:
            return cls(signed_in=False, user=None)
        return cls(
            signed_in=True,
            user=MeUserOut(
                google_sub=user.google_sub,
                email=user.email,
                name=user.name,
                avatar_url=user.avatar_url,
                created_at=user.created_at,
            ),
        )


# ----- endpoints ----------------------------------------------------------


@router.post("/login", response_model=LoginOut)
def start_login(body: LoginIn, request: Request) -> JSONResponse:
    """Begin sign-in: mint CSRF state + PKCE and return the consent URL.

    The caller (browser or agent) is responsible for actually visiting
    ``authorization_url``. Nothing is persisted until the callback lands.
    """
    config = _oauth_config()
    with AuthTimer.span("login"):
        origin = _resolve_origin(request, body.origin)
        return_to = _sanitize_return_to(body.return_to)
        pending = _pending_logins(request).create(
            callback_url_for_origin(origin), return_to=return_to
        )
        claim_secret = _handoffs(request).open(pending.state) if body.handoff else None
        payload = LoginOut(
            authorization_url=build_authorization_url(config, pending),
            state=pending.state,
            redirect_uri=pending.redirect_uri,
            claim_secret=claim_secret,
        )
    capture = last_capture()
    headers: dict[str, str] = {}
    if capture is not None and capture.get("op") == "login":
        headers["X-OpenDJ-Auth-Ms"] = str(int(capture["duration_ms"]))
    return JSONResponse(content=payload.model_dump(), headers=headers)


@router.get("/callback", include_in_schema=True)
def finish_login(
    request: Request,
    state: str = "",
    code: str = "",
    error: str = "",
) -> RedirectResponse:
    """Google's loopback redirect target. Plants the cookie, returns to the SPA.

    A ``handoff`` login (the desktop shell) plants nothing here: this is the
    system browser, so the identity is parked for the app's claim and the
    page only says to return to Open DJ.
    """
    handoff = bool(state) and _handoffs(request).is_handoff(state)
    if error:
        if handoff:
            _handoffs(request).drop(state)
            _pending_logins(request).drop(state)
            return _handoff_page("Sign-in was not completed", f"Google refused the sign-in: {error}")
        return_to = "/"
        spa_origin = _loopback_spa_origin(request)
        if state:
            try:
                pending = _pending_logins(request).consume(state)
            except AuthFlowError:
                pending = None
            if pending is not None:
                spa_origin = _spa_origin_from_redirect_uri(pending.redirect_uri)
                return_to = pending.return_to
        message = f"Google refused the sign-in: {error}"
        return _redirect_with_auth_error(spa_origin, return_to, message)
    if not state or not code:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "AUTH_CALLBACK_INCOMPLETE",
                "message": (
                    "callback needs both 'state' and 'code'; this URL is "
                    "Google's redirect target, not a page to open by hand"
                ),
            },
        )
    config = _oauth_config()
    pending: PendingLogin | None = None
    with AuthTimer.span("callback"):
        try:
            pending = _pending_logins(request).consume(state)
            identity = exchange_code(config, pending, code)
        except AuthFlowError as exc:
            if handoff:
                _handoffs(request).drop(state)
                return _handoff_page("Sign-in was not completed", str(exc))
            if pending is not None:
                spa_origin = _spa_origin_from_redirect_uri(pending.redirect_uri)
                return_to = pending.return_to
            else:
                spa_origin = _loopback_spa_origin(request)
                return_to = "/"
            return _redirect_with_auth_error(spa_origin, return_to, str(exc))

        if handoff:
            if _handoffs(request).ready(state, identity):
                return _handoff_page("Signed in", "You can close this tab and return to Open DJ.")
            return _handoff_page("Sign-in expired", "Return to Open DJ and sign in again.")
        token = _session_store(request).sign_in(identity)
        spa_origin = _spa_origin_from_redirect_uri(pending.redirect_uri)
        response = RedirectResponse(
            url=f"{spa_origin}{pending.return_to}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
        _set_session_cookie(response, token)
    return response


_CLAIM_REFUSALS: dict[ClaimOutcome, tuple[int, str, str]] = {
    ClaimOutcome.UNKNOWN: (404, "AUTH_CLAIM_UNKNOWN", "no sign-in to claim for that state; start the sign-in again"),
    ClaimOutcome.CLAIMED: (409, "AUTH_CLAIM_USED", "this sign-in was already claimed; it is single use"),
    ClaimOutcome.EXPIRED: (410, "AUTH_CLAIM_EXPIRED", "this sign-in expired before it was claimed; start again"),
}


@router.post(
    "/claim",
    response_model=MeOut,
    responses={202: {"model": ClaimPendingOut}, 404: {}, 409: {}, 410: {}},
)
def claim_login(body: ClaimIn, request: Request) -> Response:
    """Desktop handoff: set the session cookie on THIS response, exactly once.

    202 while the system-browser consent has not come back (keep polling);
    200 with the cookie once it has; 409 on a replay, 410 when too late, 404
    for an unknown state or a secret that does not match. The session is
    minted here, never accepted from the caller.
    """
    try:
        identity = _handoffs(request).claim(body.state, body.claim_secret)
    except ClaimRefused as refused:
        if refused.outcome is ClaimOutcome.PENDING:
            return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=ClaimPendingOut().model_dump())
        code_status, code, message = _CLAIM_REFUSALS[refused.outcome]
        raise HTTPException(status_code=code_status, detail={"code": code, "message": message}) from None
    store = _session_store(request)
    token = store.sign_in(identity)
    response = JSONResponse(content=MeOut.of(store.resolve(token)).model_dump())
    _set_session_cookie(response, token)
    return response


def _handoff_page(title: str, message: str) -> HTMLResponse:
    """The system browser's whole answer to a handoff callback: words, no cookie, no redirect."""
    body = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        f"<title>Open DJ - {html.escape(title)}</title></head>"
        f"<body><h1>{html.escape(title)}</h1><p>{html.escape(message)}</p></body></html>"
    )
    return HTMLResponse(content=body, headers={"Cache-Control": "no-store"})


@router.get("/me", response_model=MeOut)
def whoami(request: Request) -> MeOut:
    """Who is signed in.

    Always HTTP 200. Signed-out is identity, not a fault: the bauble polls
    this on mount, Chromium logs every 4xx, and the AutoPlay hunt treats
    4xx as a finding. Destructive routes that need a user still 401.
    """
    return MeOut.of(signed_in_user(request))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request) -> Response:
    """Drop the session server-side and clear the cookie.

    Idempotent: signing out when already signed out is a 204, not an error.
    """
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        _session_store(request).sign_out(token)
    out = Response(status_code=status.HTTP_204_NO_CONTENT)
    out.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return out


def _set_session_cookie(response: Response, token: str) -> None:
    """Plant the session cookie.

    ``secure=False`` because the daemon is http on loopback by design (see
    the bind-host warning in app.py); a Secure cookie would simply never be
    stored and sign-in would appear to succeed and then do nothing.
    ``samesite='lax'`` is required, not incidental: the cookie is set during
    a top-level cross-site redirect back from accounts.google.com, which
    'strict' would drop.
    """
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=False,
        path="/",
    )


__all__ = ["require_signed_in_user", "router", "session_store", "signed_in_user"]
