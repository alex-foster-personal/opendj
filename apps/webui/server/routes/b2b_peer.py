"""LINK-24..LINK-26: PEER decks, "what is the other laptop playing" for a B2B set.

``GET /api/v1/b2b/now-playing`` answers this laptop's loaded decks (title, artist,
key, BPM, duration, position, beat, stable_id/content_hash, and with
``?with_overview=1`` the compact waveform overview the deck strip draws), read
from the performance page's ui-mirror and projected to the moment of the answer.

``GET /api/v1/b2b/peer/now-playing`` is the same answer fetched server-side from
the OTHER laptop (``MDT_B2B_PEER_URL``, or a URL set at runtime with ``PUT
/api/v1/b2b/peer``). The page only ever talks to its own engine, so there is no
CORS door and the default 127.0.0.1 bind is untouched. The peer URL is either an
SSH tunnel (``ssh -L 17711:127.0.0.1:<their engine port> them``, URL
``http://127.0.0.1:17711``) or the other laptop's opt-in, token-guarded read-only
listener (``python -m apps.b2b_pairing.peer_listener``, URL ``http://<their-ip>:17710``
plus ``MDT_B2B_PEER_TOKEN``). Docs: private-path-redacted.

Every route answers 403 while ``link.tempo_sync`` is off. The peer proxy fails
closed with a named ``code``: ``no_peer_url`` (409), ``peer_unreachable`` (502),
``peer_refused`` (502, the peer answered 401/403, e.g. its flag is off or the token
is wrong), ``peer_no_page`` (502, no performance page open there), ``peer_error``
(502, any other peer status or a non-JSON body).

B2BDECKS-02: ``GET /api/v1/b2b/now-playing/artwork/{deck}`` is the cover of whatever is
loaded on this laptop's deck (the path names a deck, never a track id, so the partner can
only see covers of what is on the decks), and ``GET /api/v1/b2b/peer/artwork/{deck}`` is
the same image fetched from the other laptop. Extra codes: ``no_track`` (404, nothing loaded
on that deck), ``no_artwork`` (404, loaded but no cover anywhere), ``peer_no_artwork`` (404,
the peer answered one of those two).

LINKROLE-01/02: the ``link`` claim on the local answer is the ENGINE's role authority, never the
page's mirror. Each engine sends its own claim on its read of the other (``link_claim``), so a
claim crosses even when only one direction works; the peer answer gains ``liveness`` (the one
live verdict, with its age and limit), and so does every refusal's ``detail``.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
from collections import OrderedDict
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from pydantic import BaseModel

from apps.b2b_pairing.b2b_readdress import idle_status
from apps.b2b_session import b2b_name
from apps.b2b_session.on_air import OnAirContext
from apps.b2b_session.peer_build import build_stamp, compare_builds
from apps.b2b_session.peer_now_playing import (
    OVERVIEW_MAX_POINTS,
    listing_preview_bands,
    shape_now_playing,
    shape_overview,
)
from apps.b2b_sync.http import CLAIM_PARAM_RE, claim_param, parse_claim, parse_claim_param
from apps.b2b_transport.contract import INTERNET_LABEL
from apps.b2b_transport.http import HttpPairedChannel, InternetService, LanChannel

from ..backend import StateBackend
from . import analysis as analysis_routes
from .link_tempo import _client as _link_client
from .link_tempo import _refuse_when_off, role_authority

#: The ``app.state`` attribute apps/engine_core/build_info.py mounts the BuildIdentity on; not
#: imported because webui must not import the engine chassis (as routes/feedback.py does).
BUILD_IDENTITY_STATE_ATTR = "build_identity"

if TYPE_CHECKING:
    # Annotation only: apps.webui may not import apps.engine_core at runtime (.importlinter).
    from apps.engine_core.build_info import BuildIdentity

router = APIRouter(prefix="/b2b", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

PEER_URL_ENV = "MDT_B2B_PEER_URL"
PEER_TOKEN_ENV = "MDT_B2B_PEER_TOKEN"
MACHINE_LABEL_ENV = b2b_name.MACHINE_LABEL_ENV
#: The page publishes the mirror about once a second; older than this is stale.
MAX_MIRROR_AGE_S = 3.0
PEER_TIMEOUT_S = 1.5
_OVERVIEW_CACHE_MAX = 8
_PEER_KEY = "b2b_peer_config"
#: Where the engine's pairing service lives on ``app.state`` (``routes/b2b_pairing.service_for``).
PAIRING_SERVICE_KEY = "b2b_pairing_service"
#: ``app.state`` key of the engine's ``InternetService`` (routes/b2b_internet.py creates it).
INTERNET_SERVICE_KEY = "b2b_internet_service"
_CACHE_LOCK = threading.Lock()
_overview_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
_content_hash_cache: dict[str, str | None] = {}


class PeerConfigIn(BaseModel):
    #: ``http(s)://host:port`` of the other engine (tunnel or listener); null clears it.
    url: str | None
    token: str | None = None


class PeerConfigOut(BaseModel):
    url: str | None
    token_set: bool
    source: str


# ---------------------------------------------------------------- local answer


def _name_path(state: Any) -> Path | None:
    """LINK-90: the stored DJ name lives next to state.db; None when this app has no state dir."""
    db = getattr(state, "state_db_path", None)
    return None if db is None else Path(db).parent / b2b_name.NAME_FILENAME


def _machine_label(state: Any) -> str:
    """The name the other laptop sees: MDT_B2B_MACHINE_LABEL, else the stored DJ name, else the hostname."""
    return b2b_name.resolve_label(_name_path(state)).name


def _content_hash(request: Request, stable_id: str) -> str | None:
    with _CACHE_LOCK:
        if stable_id in _content_hash_cache:
            return _content_hash_cache[stable_id]
    path = analysis_routes._analysis_db_path(request)
    value: str | None = None
    if path.exists():
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT content_hash FROM tracks WHERE stable_id = ? AND deleted_at IS NULL", (stable_id,)
            ).fetchone()
            value = row[0] if row and isinstance(row[0], str) else None
        except sqlite3.OperationalError:
            value = None
        finally:
            conn.close()
    with _CACHE_LOCK:
        _content_hash_cache[stable_id] = value
    return value


def _state_backend(request: Request) -> StateBackend:
    """The engine's state backend (what ``get_backend`` serves), for a handler this module calls
    directly; a 503 naming it when the app has none, never a ``None`` passed on."""
    backend: StateBackend | None = getattr(request.app.state, "backend", None)
    if backend is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "no_state_backend", "message": "This engine has no state backend configured"},
        )
    return backend


def _load_overview(request: Request, stable_id: str, backend: StateBackend) -> dict[str, Any]:
    """The deck strip's overview for ``stable_id`` via the real ``/anlz`` handler, cached.
    ``backend`` must be the real state backend: ``/anlz`` reads the stored grid scale from it
    (GRIDSCALE-01), and the ``None`` passed here before raised AttributeError and 500'd every
    overview of a servable track (a paired laptop's PEER row, the demo start)."""
    with _CACHE_LOCK:
        cached = _overview_cache.get(stable_id)
        if cached is not None:
            _overview_cache.move_to_end(stable_id)
            return cached
    from . import rb_assets  # deferred: rb_assets pulls the whole rekordbox vendor stack

    response = rb_assets.get_track_anlz(request, stable_id, points=OVERVIEW_MAX_POINTS, _backend=backend)
    payload = json.loads(bytes(response.body))
    waveform = payload.get("waveform") or {}
    preview = waveform.get("preview") or {}
    kind = str(waveform.get("kind") or "mono")
    local = payload.get("local_waveform") or {}
    if not preview.get("low") and isinstance(local.get("preview_b64"), str):
        # The deck strip's own fallback (deck-strip-preview.ts): the listing preview bytes.
        preview, kind = listing_preview_bands(local["preview_b64"], local.get("preview_max")), "tri"
    overview = shape_overview(preview, kind)
    with _CACHE_LOCK:
        _overview_cache[stable_id] = overview
        while len(_overview_cache) > _OVERVIEW_CACHE_MAX:
            _overview_cache.popitem(last=False)
    return overview


def _cached_overview_hash(stable_id: str) -> str | None:
    with _CACHE_LOCK:
        cached = _overview_cache.get(stable_id)
    return None if cached is None else str(cached["hash"])


def build_now_playing(request: Request, with_overview: bool) -> dict[str, Any]:
    mirror = getattr(request.app.state, "ui_mirror", None)
    if not isinstance(mirror, dict):
        raise HTTPException(
            status_code=503,
            detail={
                "code": "no_ui_mirror",
                "message": "No Open DJ performance page is open on this machine, so there are no decks to report",
            },
        )
    age_s = monotonic() - float(getattr(request.app.state, "ui_mirror_received_monotonic", float("-inf")))
    try:
        context = OnAirContext.from_mirror(mirror, link_joined=_link_client(request) is not None)
        answer = shape_now_playing(mirror, age_s, _machine_label(request.app.state), MAX_MIRROR_AGE_S, context)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail={"code": "bad_ui_mirror", "message": str(exc)}) from exc
    for deck in answer["decks"]:
        deck["content_hash"] = deck["content_hash"] or _content_hash(request, deck["stable_id"])
        deck["overview"] = None
        deck["overview_error"] = None
        if with_overview:
            try:
                deck["overview"] = _load_overview(request, deck["stable_id"], _state_backend(request))
            except HTTPException as exc:
                deck["overview_error"] = f"no overview: {exc.detail}"
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                deck["overview_error"] = f"no overview: {exc}"
        deck["overview_hash"] = _cached_overview_hash(deck["stable_id"])
    return answer


#: Peer artwork answers may be cached briefly: the URL carries the track, so a new load misses.
_PEER_ARTWORK_CACHE = "private, max-age=60"


@router.get("/now-playing/artwork/{deck}", response_model=None)
def api_b2b_now_playing_artwork(request: Request, deck: int = PathParam(ge=1, le=4)) -> Response:
    """B2BDECKS-02: the cover of the track loaded on ``deck`` (from the page's ui-mirror), for the partner."""
    _refuse_when_off(request)
    mirror = getattr(request.app.state, "ui_mirror", None)
    if not isinstance(mirror, dict):
        raise _fail(
            503, "no_ui_mirror", "No Open DJ performance page is open on this machine, so there are no decks to report"
        )
    decks = mirror.get("decks") if isinstance(mirror.get("decks"), dict) else {}
    loaded = decks.get(str(deck))
    stable_id = loaded.get("stable_id") if isinstance(loaded, dict) else None
    if not isinstance(stable_id, str) or not stable_id:
        raise _fail(404, "no_track", f"Deck {deck} has no track loaded")
    from . import rb_assets  # deferred: rb_assets pulls the whole rekordbox vendor stack

    try:
        # The real backend, never None: a handler that starts reading it must not 500 (see _load_overview).
        return rb_assets.get_track_artwork(request, stable_id, size="m", online=False, _backend=_state_backend(request))
    except HTTPException as exc:
        if exc.status_code == 404:
            raise _fail(404, "no_artwork", f"Deck {deck}'s track has no artwork on this laptop") from exc
        raise


@router.get("/now-playing")
def api_b2b_now_playing(
    request: Request,
    with_overview: int = Query(0, ge=0, le=1),
    link_claim: str | None = Query(None, pattern=f"^{CLAIM_PARAM_RE}$"),
) -> dict[str, Any]:
    """This laptop's loaded decks for the B2B peer. Overview only with ``with_overview=1``;
    ``overview_hash`` names the one the server holds so a poller refetches only on change.
    LINKROLE-01: ``link_claim`` is the reading engine's own claim; it is noted before anything
    else (so it lands even with no page open here) and can only make this engine follow."""
    _refuse_when_off(request)
    authority = role_authority(request.app)
    if link_claim is not None:
        authority.observe_peer(parse_claim_param(link_claim))
    answer = build_now_playing(request, bool(with_overview))
    mine = authority.claim()
    answer["link"] = {"role": mine.role, "took_seq": mine.took_seq, "peer_id": mine.peer_id}
    answer["link_claim_received"] = link_claim is not None
    answer["build"] = _own_build_stamp(request)
    return answer


def build_stamp_of(identity: BuildIdentity | None) -> dict[str, Any]:
    """LINKBUILD-01: this engine's build and Link rules version, for the partner to compare."""
    if identity is None:
        return build_stamp(
            git_sha=None, app_version=None, identity_error="this engine's build identity was not resolved"
        )
    if identity.info is None:
        return build_stamp(git_sha=None, app_version=None, identity_error=identity.failure)
    return build_stamp(git_sha=identity.info.git_sha, app_version=identity.info.app_version, identity_error=None)


def _own_build_stamp(request: Request) -> dict[str, Any]:
    return build_stamp_of(getattr(request.app.state, BUILD_IDENTITY_STATE_ATTR, None))


@router.get("/on-air")
def api_b2b_on_air(request: Request) -> dict[str, Any]:
    """LINKAIR-01: this engine's ON AIR verdict per loaded deck (``{"decks": {"1": {on_air,
    reason}}}``), the same one the other laptop renders from now-playing. "Is deck 2 on air?" """
    _refuse_when_off(request)
    answer = build_now_playing(request, False)
    return {"decks": {str(d["deck"]): {"on_air": d["on_air"], "reason": d["on_air_reason"]} for d in answer["decks"]}}


# ---------------------------------------------------------------- peer proxy


def _peer_config(request: Request) -> tuple[str | None, str | None, str]:
    return _peer_config_of(request.app)


def _peer_config_of(app: Any) -> tuple[str | None, str | None, str]:
    """The LAN peer: runtime (paired or PUT /api/v1/b2b/peer), else the env, else unset."""
    runtime = getattr(app.state, _PEER_KEY, None)
    if isinstance(runtime, dict):
        return runtime.get("url"), runtime.get("token"), str(runtime.get("source", "runtime"))
    url = os.environ.get(PEER_URL_ENV) or None
    return url, os.environ.get(PEER_TOKEN_ENV) or None, "env" if url else "unset"


def peer_channel(app: Any) -> tuple[HttpPairedChannel | None, str]:
    """B2BNET-14: the channel every peer read uses, and its source. The LAN peer first (lower
    latency, and a manual address is a deliberate choice), else a live internet pairing, else
    none (``source`` then says why: ``unset``)."""
    url, token, source = _peer_config_of(app)
    if url is not None:
        return LanChannel(url, token, _kept_client()), source
    service = getattr(app.state, INTERNET_SERVICE_KEY, None)
    channel = service.paired_channel() if isinstance(service, InternetService) else None
    if channel is not None:
        return channel, "internet"
    return None, source


def _config_out(request: Request) -> dict[str, Any]:
    url, token, source = _peer_config(request)
    return {"url": url, "token_set": token is not None, "source": source}


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _readdress(request: Request) -> dict[str, Any]:
    """B2BREADDR-05: is the paired partner answering where the record says, being searched for,
    or found at a new address (``peer_state`` and its fields); all null with no LAN pairing."""
    watch = getattr(getattr(request.app.state, PAIRING_SERVICE_KEY, None), "watch", None)
    return dict(watch.status()) if watch is not None else idle_status()


@router.get("/peer", response_model=PeerConfigOut)
def api_b2b_peer_config(request: Request) -> dict[str, Any]:
    _refuse_when_off(request)
    return _config_out(request)


@router.put("/peer", response_model=PeerConfigOut)
def api_b2b_peer_set(request: Request, body: PeerConfigIn) -> dict[str, Any]:
    """Point this engine at the other laptop (wins over the env until restart); url null clears."""
    _refuse_when_off(request)
    url = body.url.strip().rstrip("/") if body.url else None
    # A manual SET wins over a stored pairing until restart; the pairing itself is untouched.
    if url is not None and not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="peer url must start with http:// or https://")
    setattr(request.app.state, _PEER_KEY, {"url": url, "token": body.token or None})
    role_authority(request.app).forget_peer_link()  # LINKROLE-02: a new address proves nothing yet
    return _config_out(request)


# ---------------------------------------------------------------- DJ name (LINK-90)


class NameIn(BaseModel):
    name: str
    #: "typed" from the panel's name box, "account" when the page saved the signed-in name.
    source: b2b_name.NameSource


def _name_out(request: Request) -> dict[str, Any]:
    resolved = b2b_name.resolve_label(_name_path(request.app.state))
    # The outbox stamps `from` on every shout: keep it on the current name.
    outbox = getattr(request.app.state, "b2b_shout_outbox", None)
    if outbox is not None:
        outbox.machine = resolved.name
    return {
        "name": resolved.name,
        "stored": resolved.stored,
        "source": resolved.source,
        "needs_name": resolved.source == "hostname",
        "overridden_by_env": resolved.overridden_by_env,
    }


def _name_store(request: Request) -> Path:
    path = _name_path(request.app.state)
    if path is None:
        raise _fail(503, "no_state_dir", "This engine has no state directory, so a DJ name cannot be stored")
    return path


@router.get("/name")
def api_b2b_name(request: Request) -> dict[str, Any]:
    """The DJ name the other laptop sees, where it comes from, and whether the page should ask for one."""
    return _name_out(request)


@router.put("/name")
def api_b2b_name_set(request: Request, body: NameIn) -> dict[str, Any]:
    """Save this laptop's DJ name (1-32 characters, no '.'). MDT_B2B_MACHINE_LABEL still wins when set."""
    try:
        b2b_name.write_stored(_name_store(request), body.name, body.source)
    except ValueError as exc:
        raise _fail(422, "bad_name", str(exc)) from exc
    return _name_out(request)


@router.delete("/name")
def api_b2b_name_clear(request: Request) -> dict[str, Any]:
    """Forget the stored DJ name; the next LINK press asks again."""
    b2b_name.clear_stored(_name_store(request))
    return _name_out(request)


_PEER_CLIENT_LOCK = threading.Lock()
#: The kept-alive client for reads of the peer's door: empty until the first read, then one.
_peer_client: list[httpx.Client] = []


def _kept_client() -> httpx.Client:
    """The one kept-alive client for reads of the peer's door (B2BAUDIO-18).

    Every read used to open a new TCP connection. On a fresh connection the retransmit timer
    starts at 1 s (there is no round trip measured yet), so ONE lost packet of the handshake or
    the request on Wi-Fi costs a second, most of ``PEER_TIMEOUT_S``: the page saw
    ``peer_unreachable ... ReadTimeout`` while its audio stream, on its own connection, was fine.
    The in-engine door speaks HTTP/1.1 and keeps a connection for 30 s, and the pages poll it about
    once a second, so one warm connection carries every read with a retransmit timer measured in
    tens of ms. A peer that speaks HTTP/1.0 (the standalone ``peer_listener``) just closes each
    time, as before. A connection the peer has since closed is seen as closed and replaced."""
    with _PEER_CLIENT_LOCK:
        if not _peer_client:
            limits = httpx.Limits(max_keepalive_connections=4, keepalive_expiry=25.0)
            _peer_client.append(httpx.Client(timeout=PEER_TIMEOUT_S, limits=limits))
        return _peer_client[0]


def close_peer_client() -> None:
    """Drop the kept connections to the peer (tests)."""
    with _PEER_CLIENT_LOCK:
        for client in _peer_client:
            client.close()
        _peer_client.clear()


def channel_kind(where: str | None) -> str | None:
    """Which path a peer answer came by, from ``_peer_get``'s ``where``; None with no peer."""
    if where is None:
        return None
    return "internet" if where == INTERNET_LABEL else "lan"


def lan_host_for_media(where: str) -> str:
    """The partner's LAN host for a feature whose media goes laptop to laptop (WebRTC host
    candidates: partner audio, the booth). Over the internet relay there is no such host, so
    say that by name instead of aiming the media at the relay (409 ``needs_lan_path``)."""
    if where == INTERNET_LABEL:
        raise _fail(
            409,
            "needs_lan_path",
            "Paired over the internet only: audio between the laptops needs a LAN "
            "path (the relay carries door messages, not media)",
        )
    host = urlsplit(where).hostname
    if host is None:
        raise _fail(500, "bad_peer_url", f"peer url {where} has no host")
    return host


NO_PEER_MESSAGE = f"No peer configured: pair (over LAN or the internet), set {PEER_URL_ENV} or PUT /api/v1/b2b/peer"


def _peer_get(request: Request, path: str, timeout_s: float = PEER_TIMEOUT_S) -> tuple[str, httpx.Response, float]:
    """GET ``path`` on the partner over its paired channel (LAN door or internet relay):
    ``(where, response, rtt ms)``. Fails closed with a named code for no peer, unreachable,
    refused and no page; other statuses are the caller's."""
    channel, _source = peer_channel(request.app)
    if channel is None:
        raise _fail(409, "no_peer_url", NO_PEER_MESSAGE)
    url = channel.label
    sent_at = monotonic()
    try:
        response = channel.get(path, timeout_s)
    except httpx.HTTPError as exc:
        raise _fail(502, "peer_unreachable", f"Peer {url} is unreachable: {type(exc).__name__}: {exc}") from exc
    rtt_ms = round((monotonic() - sent_at) * 1000.0, 1)
    if response.status_code in (401, 403):
        raise _fail(502, "peer_refused", f"Peer {url} refused ({response.status_code}): {response.text[:300]}")
    if response.status_code == 503 and "no_ui_mirror" in response.text:
        raise _fail(502, "peer_no_page", f"Peer {url} has no Open DJ performance page open")
    return url, response, rtt_ms


@router.get("/peer/artwork/{deck}", response_model=None)
def api_b2b_peer_artwork(request: Request, deck: int = PathParam(ge=1, le=4)) -> Response:
    """B2BDECKS-02: the cover on the other laptop's ``deck``, fetched server-side. The page adds
    ``?track=<stable_id>`` only so a new load is a new URL; the peer resolves the deck itself."""
    _refuse_when_off(request)
    url, response, _rtt = _peer_get(request, f"/api/v1/b2b/now-playing/artwork/{deck}")
    if response.status_code == 404 and any(code in response.text for code in ("no_track", "no_artwork")):
        raise _fail(404, "peer_no_artwork", f"Peer {url} has no artwork for deck {deck}")
    if response.status_code != 200:
        raise _fail(
            502,
            "peer_error",
            f"Peer {url} answered {response.status_code} for deck {deck} artwork: {response.text[:300]}",
        )
    media_type = response.headers.get("content-type", "")
    if not media_type.startswith("image/"):
        raise _fail(
            502,
            "peer_error",
            f"Peer {url} sent {media_type or 'no content type'} for deck {deck} artwork, not an image",
        )
    return Response(content=response.content, media_type=media_type, headers={"Cache-Control": _PEER_ARTWORK_CACHE})


@router.get("/peer/now-playing")
def api_b2b_peer_now_playing(request: Request, with_overview: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    """The other laptop's now-playing, fetched server-side. Fails closed with a named code.

    B2BREADDR-05: the answer, and every refusal's ``detail``, carry ``peer_state`` (``searching``
    while the paired partner is being looked for, ``readdressed`` once found elsewhere) with the
    old and the new address, so the PEER row says what is happening instead of only "no answer"."""
    _refuse_when_off(request)
    try:
        return {**_peer_now_playing(request, with_overview), **_readdress(request)}
    except HTTPException as exc:
        if isinstance(exc.detail, dict):
            exc.detail.update(_readdress(request))
            # LINKROLE-02: a refusal still says how old the last good answer is now.
            exc.detail["liveness"] = role_authority(request.app).liveness(now_s=monotonic()).as_dict()
        raise


def _peer_read_with_claim(request: Request, path: str) -> tuple[str, httpx.Response, float]:
    """LINKROLE-01: read ``path`` with this engine's claim attached. An older listener refuses the
    unknown parameter (422): read again without it and record that the peer takes no claims."""
    authority = role_authority(request.app)
    if authority.peer_takes_claims is False:
        return _peer_get(request, path)
    url, response, rtt_ms = _peer_get(request, f"{path}&link_claim={claim_param(authority.claim())}")
    if response.status_code == 422:
        authority.peer_takes_claims = False
        return _peer_get(request, path)
    return url, response, rtt_ms


def _peer_now_playing(request: Request, with_overview: int) -> dict[str, Any]:
    authority = role_authority(request.app)
    url, response, rtt_ms = _peer_read_with_claim(request, f"/api/v1/b2b/now-playing?with_overview={with_overview}")
    if response.status_code != 200:
        raise _fail(502, "peer_error", f"Peer {url} answered {response.status_code}: {response.text[:300]}")
    try:
        payload = response.json()
    except json.JSONDecodeError as exc:
        raise _fail(502, "peer_error", f"Peer {url} sent a non-JSON body") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("decks"), list):
        raise _fail(502, "peer_error", f"Peer {url} sent no decks list")
    mirror_age_ms = payload.get("mirror_age_ms")
    if (
        isinstance(mirror_age_ms, bool)
        or not isinstance(mirror_age_ms, (int, float))
        or not math.isfinite(mirror_age_ms)
        or mirror_age_ms < 0
    ):
        raise _fail(
            502,
            "peer_error",
            f"Peer {url} sent no usable mirror_age_ms ({mirror_age_ms!r}), so its liveness cannot be judged",
        )
    received_at = monotonic()
    machine = payload.get("machine") if isinstance(payload.get("machine"), str) else None
    authority.note_peer_answer(mirror_age_ms=float(mirror_age_ms), received_at_s=received_at, peer_name=machine)
    if authority.peer_takes_claims is not False:
        # A new engine says it received the claim; an older one (a tunnel straight to it) ignores it.
        authority.peer_takes_claims = payload.get("link_claim_received") is True
    authority.observe_peer(parse_claim(payload.get("link")), machine)
    return {
        "peer_url": url,
        "rtt_ms": rtt_ms,
        "peer": payload,
        "channel": channel_kind(url),
        "liveness": authority.liveness(now_s=received_at).as_dict(),
        "peer_build": compare_builds(_own_build_stamp(request), payload.get("build")),
    }
