"""Composed FastAPI facade for the recorded-sets API.

The route implementations live in focused sibling routers: ``api_recorder``
(REC lifecycle and master PCM), ``api_stream`` (encoder and RTMP),
``api_ingest`` (control events and deck observations), ``api_sessions``
(session import/export and timeline), ``api_tracklist`` (tracklist/export),
and ``api_sharing`` (sharing, labels and audio).  This module owns the two
mount prefixes, router composition and compatibility exports.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter

from .api_controls import router as controls_router
from .api_ingest import (
    _CONTROL_EVENT_SOURCES,
    _CONTROL_EVENT_SOURCES_LOCK,
    ControlEventsRequest,
    DeckObservationsRequest,
)
from .api_ingest import (
    router as ingest_router,
)
from .api_recorder import (
    RECORDING_DISABLED,
    RECORDING_FLAG_ID,
    ContinuePending,
    RecorderAutoRequest,
    RecorderAutoStart,
    RecorderContinueRequest,
    RecorderDevicesResponse,
    RecorderInputDevice,
    RecorderRecoveryRequest,
    RecorderRememberedInput,
    RecorderRememberedInputResponse,
    RecorderStartRequest,
    RecorderStatus,
    RecordingQualityChoice,
    RecordingQualityRequest,
    RecordingQualityResponse,
    RecordSource,
    SourceName,
    _recorder_service,
    _validated_recorder_session_id,
    recording_refusal,
)
from .api_recorder import (
    router as recorder_router,
)
from .api_sessions import (
    SetImportResponse,
    _hidden_stable_ids_for_request,
    _session_or_not_found,
    _sets_root,
    _share_visible_session,
    api_list_sessions,
)
from .api_sessions import (
    router as sessions_router,
)
from .api_sharing import (
    LabelRequest,
    MetadataShareRequest,
    MetadataShareResponse,
)
from .api_sharing import (
    router as sharing_router,
)
from .api_stream import (
    StreamEncoderStartRequest,
    StreamRtmpConfigRequest,
    StreamStartRequest,
)
from .api_stream import (
    router as stream_router,
)
from .api_tracklist import (
    SoundcloudExportAckRequest,
    SoundcloudExportResponse,
    SoundcloudTracklistRowModel,
    SplitRequest,
    SplitResponse,
    TrackFileResponse,
    TracklistResponse,
    TracklistRowModel,
)
from .api_tracklist import (
    router as tracklist_router,
)
from .recorder_service import RecorderService


@asynccontextmanager
async def _router_lifespan(app: Any) -> AsyncIterator[None]:
    if getattr(app.state, "sets_recorder_service", None) is None:
        app.state.sets_recorder_service = RecorderService()
    yield
    service = getattr(app.state, "sets_recorder_service", None)
    if isinstance(service, RecorderService):
        service.stop_owned_on_shutdown()


SETS_API_PREFIX = "/api/sets"
SETS_V1_API_PREFIX = "/api/v1/sets"

router = APIRouter(tags=["sets"], lifespan=_router_lifespan)
router.include_router(controls_router)
router.include_router(recorder_router)
router.include_router(stream_router)
router.include_router(ingest_router)
router.add_api_route("", api_list_sessions, methods=["GET"])
router.include_router(sessions_router)
router.include_router(tracklist_router)
router.include_router(sharing_router)


__all__ = [
    "RECORDING_DISABLED",
    "RECORDING_FLAG_ID",
    "_CONTROL_EVENT_SOURCES",
    "_CONTROL_EVENT_SOURCES_LOCK",
    "ContinuePending",
    "ControlEventsRequest",
    "DeckObservationsRequest",
    "LabelRequest",
    "MetadataShareRequest",
    "MetadataShareResponse",
    "RecordSource",
    "RecorderAutoRequest",
    "RecorderAutoStart",
    "RecorderContinueRequest",
    "RecorderDevicesResponse",
    "RecorderInputDevice",
    "RecorderRecoveryRequest",
    "RecorderRememberedInput",
    "RecorderRememberedInputResponse",
    "RecorderStartRequest",
    "RecorderStatus",
    "RecordingQualityChoice",
    "RecordingQualityRequest",
    "RecordingQualityResponse",
    "SetImportResponse",
    "SoundcloudExportAckRequest",
    "SoundcloudExportResponse",
    "SoundcloudTracklistRowModel",
    "SourceName",
    "SplitRequest",
    "SplitResponse",
    "StreamEncoderStartRequest",
    "StreamRtmpConfigRequest",
    "StreamStartRequest",
    "TrackFileResponse",
    "TracklistResponse",
    "TracklistRowModel",
    "_hidden_stable_ids_for_request",
    "_recorder_service",
    "_session_or_not_found",
    "_sets_root",
    "_share_visible_session",
    "_validated_recorder_session_id",
    "recording_refusal",
    "router",
]
