"""B2BBOOTH-40..49: the web UI wiring of the shared booth transfer (``apps.b2b_session.booth_transfer``).

``apps.b2b_booth`` (the booth core) may not import ``apps.b2b_session`` (import-linter keeps the
B2B siblings independent), so this module joins them. It owns one ``BoothTransfers`` per app
and gives it this engine's peer (the paired door URL and token), own-library lookup and the
partner's virtual USB lender id.

The hook into the engine's booth (S1b, ``apps.b2b_booth.booth.Booth``), documented in
private-path-redacted "Hook":

- ``attach(app, booth)``: called once by ``b2b_booth.booth_for`` when the engine creates its booth.
  It registers a commit watcher (``Booth.watch_commits``) that wakes one ``booth-transfer-sync``
  thread; the thread reads the committed log since the last op it handed over (``log_since``) and
  hands new ops to ``BoothTransfers.observe``. The booth lock is never held while the transfer
  works (``observe`` queues; a wipe waits for the worker).
- ``close(request, reason)``: the booth closed on this laptop (``DELETE /booth``) or the pairing was
  forgotten; deletes every booth-received file synchronously. A partner's ``end`` and an epoch
  change reach ``observe`` through the log.
- ``detach(app)``: engine shutdown stops the sync thread.

``GET /booth`` shows each deck's ``transfer`` (``annotate_decks``).

B2BBOOTH-110: the transfer's media path is the LAN door only (``media_peer``): audio bytes go
laptop to laptop, and the internet relay carries door messages, not media. It asks
``b2b_peer.lan_host_for_media`` like partner audio does, so an internet-only pairing reads
``failed: needs_lan_path`` on the deck instead of a hostless-URL 500 or ``no_peer_url``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast

from fastapi import FastAPI, HTTPException, Request

from apps.b2b_session import booth_transfer
from apps.b2b_session.booth_transfer import BoothLog, BoothTransfers
from apps.b2b_session.peer_usb import PeerUsbError
from apps.b2b_transport.contract import ChannelIdentity

from .. import rb_vendor
from ..shell_output_health import data_dir_from_state_db
from . import analysis as analysis_routes
from . import b2b_peer, b2b_usb_peer


def library_data_dir_for_app(app: FastAPI) -> Path:
    """This app's library data root, from ``state_db_path`` (the layout rule deps.get_library_data_dir uses)."""
    return data_dir_from_state_db(Path(getattr(app.state, "state_db_path", "private-path-redacted")))


log = logging.getLogger(__name__)

_KEY = "b2b_booth_transfers"
_SYNC_KEY = "b2b_booth_transfer_sync"
_LOCK = threading.Lock()
#: Lazily filled sha256 cache for library rows with no stored content hash (path, size, mtime).
HASH_CACHE_RELPATH = Path("state") / "booth-hash-cache.db"


class BoothWatched(BoothLog, Protocol):
    """What ``attach`` needs: the log, ``watch_commits`` and ``resolve_decks_with``."""

    def watch_commits(self, watcher: Callable[[], None]) -> None: ...

    def resolve_decks_with(self, resolver: Callable[[], dict[int, dict[str, Any] | None]] | None) -> None: ...


class _AppScope:
    """The one thing the peer and library helpers read from a request is ``request.app``; the
    transfer worker runs outside any request, so it hands them this instead."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app


def _scope(app: FastAPI) -> Request:
    return cast(Request, _AppScope(app))


def media_peer(channel: ChannelIdentity | None) -> tuple[str, dict[str, str]]:
    """B2BBOOTH-110: the LAN door the transfer fetches audio from, with the pairing's token. Over the
    internet relay there is none: ``lan_host_for_media``'s 409 ``needs_lan_path`` becomes the job's
    reason (its message says why), and the relay is never asked for media."""
    if channel is None:
        raise PeerUsbError("no_peer_url", b2b_peer.NO_PEER_MESSAGE)
    try:
        b2b_peer.lan_host_for_media(channel.label)
    except HTTPException as exc:
        detail = cast(dict[str, str], exc.detail)
        raise PeerUsbError(detail["code"], detail["message"]) from exc
    return channel.label, ({"Authorization": f"Bearer {channel.token}"} if channel.token else {})


def _peer(app: FastAPI) -> tuple[str, dict[str, str]]:
    channel, _source = b2b_peer.peer_channel(app)
    return media_peer(channel)


def _peer_lender_id(app: FastAPI) -> str:
    lender_id, _head = b2b_usb_peer._peer_head(_scope(app), _peer(app))
    return lender_id


def _find_owned(app: FastAPI, sha256: str, size: int) -> str | None:
    """This laptop's own PLAYABLE audio copy of the file (``resolve_playable_audio``'s pick),
    or None. A row whose file is offline or not audio here is not a copy."""
    scope = _scope(app)
    data_dir = library_data_dir_for_app(app)
    owners = booth_transfer.library_owners(
        analysis_routes._analysis_db_path(scope), sha256, size, data_dir / HASH_CACHE_RELPATH
    )
    for sid in owners:
        try:
            picked = rb_vendor.resolve_playable_audio(sid)
        except HTTPException as exc:
            log.info("booth transfer: own copy %s is not playable here (%s); fetching the partner's", sid, exc.detail)
            continue
        if picked.media_type.split(";")[0].strip().lower().startswith("audio/"):
            return sid
    return None


def transfers_for(app: FastAPI) -> BoothTransfers:
    with _LOCK:
        value = getattr(app.state, _KEY, None)
        if not isinstance(value, BoothTransfers):
            value = BoothTransfers(
                library_data_dir_for_app(app),
                peer=lambda: _peer(app),
                find_owned=lambda sha, size: _find_owned(app, sha, size),
                peer_lender_id=lambda: _peer_lender_id(app),
            )
            setattr(app.state, _KEY, value)
        return value


def sync(app: FastAPI, booth: BoothLog) -> BoothTransfers:
    """Hand the booth's newly committed ops to the transfer (what the sync thread runs)."""
    transfers = transfers_for(app)
    transfers.sync_from(booth)
    return transfers


class _Syncer:
    """One thread per engine: woken by the booth's commit watcher, runs ``sync`` outside the booth lock."""

    def __init__(self, app: FastAPI, booth: BoothLog) -> None:
        self.app, self.booth = app, booth
        self.wake, self.stop = threading.Event(), threading.Event()
        self.syncs = 0
        self.last_error: str | None = None
        self.thread = threading.Thread(target=self._run, daemon=True, name="booth-transfer-sync")
        self.thread.start()

    def poke(self) -> None:
        self.wake.set()

    def _run(self) -> None:
        while not self.stop.is_set():
            self.wake.wait()
            self.wake.clear()
            if self.stop.is_set():
                return
            try:
                sync(self.app, self.booth)
                self.syncs += 1
            except Exception as exc:  # shown in GET /booth/transfer and logged with its traceback, never swallowed
                self.last_error = f"{type(exc).__name__}: {str(exc)[:300]}"
                log.exception("booth transfer: sync with the booth log failed")

    def status(self) -> dict[str, Any]:
        return {"syncs": self.syncs, "last_error": self.last_error, "alive": self.thread.is_alive()}


def attach(app: FastAPI, booth: BoothWatched) -> None:
    """Wire the transfer to the engine's booth (once, when ``booth_for`` creates it)."""
    syncer = _Syncer(app, booth)
    setattr(app.state, _SYNC_KEY, syncer)
    booth.watch_commits(syncer.poke)
    booth.resolve_decks_with(lambda: deck_resolutions(app))  # B2BBOOTH-99: the page snapshot and decks events


def deck_resolutions(app: FastAPI) -> dict[int, dict[str, Any] | None]:
    """Every deck's resolution on this laptop (the booth reads it outside its own lock)."""
    transfers = getattr(app.state, _KEY, None)
    if not isinstance(transfers, BoothTransfers):
        return {}
    return {deck: transfers.deck_resolution(deck) for deck in (1, 2, 3, 4)}


def detach(app: FastAPI) -> None:
    syncer = getattr(app.state, _SYNC_KEY, None)
    if isinstance(syncer, _Syncer):
        syncer.stop.set()
        syncer.wake.set()


def status(app: FastAPI) -> dict[str, Any]:
    """``GET /booth/transfer``: the transfer's status plus the hook's (a sync that raised shows here)."""
    syncer = getattr(app.state, _SYNC_KEY, None)
    hook = syncer.status() if isinstance(syncer, _Syncer) else {"syncs": 0, "last_error": None, "alive": False}
    return transfers_for(app).status() | {"hook": hook}


def close(request: Request, reason: str) -> dict[str, Any] | None:
    """The booth closed or the pairing was forgotten: delete every booth-received file."""
    transfers = getattr(request.app.state, _KEY, None)
    return transfers.close(reason) if isinstance(transfers, BoothTransfers) else None


def lends(request: Request, stable_id: str) -> bool:
    """This laptop loaded ``stable_id`` onto a booth deck this epoch (the export scope)."""
    transfers = getattr(request.app.state, _KEY, None)
    return isinstance(transfers, BoothTransfers) and transfers.lends(stable_id)


def deck_resolution(request: Request, deck: int) -> dict[str, Any] | None:
    transfers = getattr(request.app.state, _KEY, None)
    return transfers.deck_resolution(deck) if isinstance(transfers, BoothTransfers) else None


def annotate_decks(request: Request, view: dict[str, Any]) -> dict[str, Any]:
    """Fill each deck's ``transfer`` in a booth view with how this laptop resolved its track."""
    for deck in view["decks"]:
        deck["transfer"] = deck_resolution(request, deck["deck"])
    return view
