"""NOWP now-playing routes for streamers and overlays.

``GET /api/v1/now-playing`` (issue #10336) answers the one track the room hears.

``GET /api/v1/now-playing/tracklist`` (issue #10341) lists tonight's plays from the
play log, oldest first, where tonight starts at the most recent local rollover
(``play_log.night_start``, the same boundary History uses). Hidden tracks read
``ID - ID``; a play whose track left the library keeps its row with null
metadata. The optional ``tz`` query is an IANA zone name; when omitted the
server's local zone is used.

``GET``/``PUT /api/v1/now-playing/config`` (issue #15401) read and edit the
now-playing file path and the OBS WebSocket fields for Settings > Streaming.
PUT applies only the keys it receives; the OBS password is write-only and the
answer carries ``password_set`` instead.
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from apps.b2b_session.peer_now_playing import MAX_MIRROR_AGE_S
from apps.now_playing.http import (
    NowPlayingState,
    StreamingConfig,
    StreamingConfigError,
    answer,
    apply_update,
    build_rows,
    config_path,
    fold,
    load_config,
    observe_decks,
    save_config,
)
from apps.sets.paths import resolve_sets_root
from apps.shared.state import db as state_db
from apps.shared.state import play_log
from apps.shared.state.tracklist_redaction import hidden_stable_ids
from apps.shared.telemetry import MIRROR_RECEIVED_MONOTONIC_KEY, mirror_age_s

from ..backend import StateBackend
from ..deps import get_read_state
from .track_plays import _state_db_path

MOUNT_UNDER_API_PREFIX = True
router = APIRouter(tags=["now-playing"])

_now_monotonic = time.monotonic
NOW_PLAYING_EVENTS_PING_INTERVAL_S = 15.0
_NOW_PLAYING_EVENTS_QUEUE_CAPACITY = 64
_SUBSCRIPTION_CLOSED = object()


@dataclass
class _Subscription:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[object] = field(
        default_factory=lambda: asyncio.Queue(maxsize=_NOW_PLAYING_EVENTS_QUEUE_CAPACITY)
    )
    active: bool = True


@dataclass
class _Feed:
    lock: threading.Lock
    state: NowPlayingState
    subscribers: dict[int, _Subscription] = field(default_factory=dict)


def now_playing_feed(app: FastAPI) -> _Feed:
    feed = getattr(app.state, "now_playing_feed", None)
    if feed is None:
        feed = _Feed(lock=threading.Lock(), state=NowPlayingState())
        app.state.now_playing_feed = feed
    return feed


def observe_now_playing(app: FastAPI, mirror: Mapping[str, Any] | None) -> None:
    """Fold one stored ui-mirror document. No-op when stale, duplicate, or missing monotonic stamp."""
    if mirror is None:
        return
    raw_mono = mirror.get(MIRROR_RECEIVED_MONOTONIC_KEY)
    if not isinstance(raw_mono, (int, float)) or isinstance(raw_mono, bool) or not math.isfinite(float(raw_mono)):
        return
    observed_mono = float(raw_mono)
    observed_wall = mirror.get("received_at") if isinstance(mirror.get("received_at"), str) else None
    decks = observe_decks(mirror)
    feed = now_playing_feed(app)
    with feed.lock:
        previous_generation = feed.state.generation
        feed.state = fold(
            feed.state,
            decks,
            observed_mono=observed_mono,
            observed_wall=observed_wall,
        )
        if feed.state.generation != previous_generation:
            _notify_subscribers(
                feed,
                answer(feed.state, stale=_mirror_is_stale(mirror)),
            )


def _mirror_is_stale(mirror: Mapping[str, Any] | None) -> bool:
    if mirror is None:
        return True
    age = mirror_age_s(mirror, now_monotonic_s=_now_monotonic())
    return age is None or age > MAX_MIRROR_AGE_S


def _observe_fresh_mirror(app: FastAPI) -> None:
    mirror = getattr(app.state, "ui_mirror", None)
    if mirror is not None and not _mirror_is_stale(mirror):
        observe_now_playing(app, mirror)


def _close_subscription(feed: _Feed, subscription: _Subscription) -> None:
    if not subscription.active:
        return
    subscription.active = False
    while True:
        try:
            subscription.queue.get_nowait()
        except asyncio.QueueEmpty:
            break
    try:
        subscription.queue.put_nowait(_SUBSCRIPTION_CLOSED)
    except asyncio.QueueFull:
        return
    feed.subscribers.pop(id(subscription), None)


def _enqueue_subscription(feed: _Feed, subscription: _Subscription, snapshot: dict[str, Any]) -> None:
    with feed.lock:
        if not subscription.active:
            return
        try:
            subscription.queue.put_nowait(snapshot)
        except asyncio.QueueFull:
            _close_subscription(feed, subscription)


def _notify_subscribers(feed: _Feed, snapshot: dict[str, Any]) -> None:
    for subscription in tuple(feed.subscribers.values()):
        if not subscription.active:
            continue
        try:
            subscription.loop.call_soon_threadsafe(_enqueue_subscription, feed, subscription, snapshot)
        except RuntimeError:
            subscription.active = False
            feed.subscribers.pop(id(subscription), None)


def _sse_frame(event: str, payload: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


async def _now_playing_events(app: FastAPI) -> AsyncIterator[bytes]:
    _observe_fresh_mirror(app)
    feed = now_playing_feed(app)
    subscription = _Subscription(loop=asyncio.get_running_loop())
    subscription_id = id(subscription)
    with feed.lock:
        mirror = getattr(app.state, "ui_mirror", None)
        initial = answer(feed.state, stale=_mirror_is_stale(mirror))
        feed.subscribers[subscription_id] = subscription
    try:
        yield _sse_frame("change", initial)
        next_ping = subscription.loop.time() + NOW_PLAYING_EVENTS_PING_INTERVAL_S
        while subscription.active:
            timeout = max(0.0, next_ping - subscription.loop.time())
            try:
                item = await asyncio.wait_for(subscription.queue.get(), timeout)
            except TimeoutError:
                if not subscription.active:
                    break
                yield _sse_frame("ping", {})
                now = subscription.loop.time()
                while next_ping <= now:
                    next_ping += NOW_PLAYING_EVENTS_PING_INTERVAL_S
                continue
            if item is _SUBSCRIPTION_CLOSED:
                break
            if not isinstance(item, dict):
                break
            yield _sse_frame("change", item)
    finally:
        subscription.active = False
        with feed.lock:
            if feed.subscribers.get(subscription_id) is subscription:
                del feed.subscribers[subscription_id]


@router.get(
    "/now-playing/events",
    response_class=StreamingResponse,
    response_model=None,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def now_playing_events(request: Request) -> StreamingResponse:
    """Stream now-playing changes and periodic keepalive pings."""
    return StreamingResponse(
        _now_playing_events(request.app),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/now-playing")
def get_now_playing(request: Request) -> dict[str, Any]:
    """The one track the room hears (3 s settle), previous five, stale flag and generation."""
    mirror = getattr(request.app.state, "ui_mirror", None)
    stale = _mirror_is_stale(mirror)
    if not stale:
        observe_now_playing(request.app, mirror)
    feed = now_playing_feed(request.app)
    with feed.lock:
        return answer(feed.state, stale=stale)


def _now() -> datetime:
    return datetime.now(UTC)


class TracklistRowOut(BaseModel):
    stable_id: str
    played_at: str = Field(description="Canonical UTC play time")
    artist: str | None
    title: str | None
    key: str | None
    bpm: float | None
    hidden: bool
    in_library: bool
    deck: int | None
    source: str


class TracklistOut(BaseModel):
    night_start: str = Field(description="Canonical UTC start of tonight (inclusive)")
    night_date: str = Field(description="YYYY-MM-DD of the history day")
    tz: str | None
    count: int
    rows: list[TracklistRowOut]


@router.get("/now-playing/tracklist", response_model=TracklistOut)
def get_tracklist(
    request: Request,
    tz: str | None = Query(
        default=None,
        description="IANA timezone for the night boundary; default is server local.",
    ),
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    zone = None
    if tz is not None:
        try:
            zone = ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise HTTPException(
                status_code=422,
                detail={"code": "BAD_TZ", "message": f"unknown timezone {tz!r}"},
            ) from error
    now = _now()
    night = play_log.night_of(now, zone)
    start = play_log.night_start(now, zone)
    conn = state_db.open_ro(_state_db_path(request))
    try:
        plays = play_log.plays_since(conn, start)
        ids = [play.stable_id for play in plays]
        hidden = hidden_stable_ids(conn, ids)
    finally:
        conn.close()
    tracks = backend.get_tracks_bulk(ids, live_only=True)
    rows = build_rows(plays, tracks, hidden)
    return {
        "night_start": start,
        "night_date": night.isoformat(),
        "tz": tz,
        "count": len(rows),
        "rows": rows,
    }


class NowPlayingConfigOut(BaseModel):
    file_path: str | None = Field(description="Absolute path of the now-playing text file")
    obs_url: str | None = Field(description="OBS WebSocket URL (ws:// or wss://)")
    obs_input_name: str | None = Field(description="OBS text input the now-playing line is written to")
    password_set: bool = Field(description="True when an OBS WebSocket password is stored (never returned)")


class NowPlayingConfigIn(BaseModel):
    """Only the keys sent are applied; an explicit null clears the field."""

    model_config = ConfigDict(extra="forbid")

    file_path: str | None = None
    obs_url: str | None = None
    obs_input_name: str | None = None
    password: str | None = None


def _config_out(cfg: StreamingConfig) -> NowPlayingConfigOut:
    return NowPlayingConfigOut(
        file_path=cfg.file_path,
        obs_url=cfg.obs_url,
        obs_input_name=cfg.obs_input_name,
        password_set=cfg.obs_password is not None,
    )


def _streaming_root(request: Request) -> Path:
    root = getattr(request.app.state, "sets_root", None)
    if root is not None and not isinstance(root, Path):
        raise TypeError("app.state.sets_root must be pathlib.Path or None")
    return resolve_sets_root(root)


def _load_streaming_config(root: Path) -> StreamingConfig:
    try:
        return load_config(root)
    except ValueError as error:
        raise HTTPException(
            status_code=500,
            detail=f"{config_path(root)} is unreadable: {error}",
        ) from error


@router.get("/now-playing/config", response_model=NowPlayingConfigOut)
def get_now_playing_config(request: Request) -> NowPlayingConfigOut:
    """The streaming config Settings > Streaming shows; the password is reported only as password_set."""
    return _config_out(_load_streaming_config(_streaming_root(request)))


@router.put("/now-playing/config", response_model=NowPlayingConfigOut)
def put_now_playing_config(request: Request, body: NowPlayingConfigIn) -> NowPlayingConfigOut:
    """Apply only the fields sent, save atomically and answer the new public view."""
    root = _streaming_root(request)
    current = _load_streaming_config(root)
    changes = {key: getattr(body, key) for key in body.model_fields_set}
    try:
        updated = apply_update(current, changes)
    except StreamingConfigError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    save_config(root, updated)
    return _config_out(updated)
