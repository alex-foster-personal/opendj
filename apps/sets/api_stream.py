"""Stream encoder and RTMP routes for the composed recorded-sets API."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from apps.stream.config import DEFAULT_AUDIO_KBPS, DEFAULT_VIDEO_SIZE, RtmpConfigRefused
from apps.stream.encoder import (
    DEFAULT_BITRATE_KBPS,
    MAX_BITRATE_KBPS,
    MIN_BITRATE_KBPS,
    EncoderRequestRefused,
    EncoderUnavailable,
    StreamSourceNotMaster,
)
from apps.stream.service import StreamConflict, StreamSinkUnknown

from .api_deps import _recorder_service, _validated_recorder_session_id
from .recorder_service import RecorderConflict

router = APIRouter()


class StreamEncoderStartRequest(BaseModel):
    format: Literal["mp3", "aac", "opus"]
    bitrate_kbps: int = Field(DEFAULT_BITRATE_KBPS, ge=MIN_BITRATE_KBPS, le=MAX_BITRATE_KBPS)


@router.get("/recorder/stream-encoder")
def api_stream_encoder_status(request: Request) -> dict[str, Any]:
    """The master-mix stream encoder's status, or null when none was started."""
    return {"encoder": _recorder_service(request).stream_encoder_status()}


@router.post("/recorder/{session_id}/stream-encoder", status_code=201)
async def api_stream_encoder_start(
    request: Request, session_id: str, body: StreamEncoderStartRequest
) -> dict[str, Any]:
    """Tee a ``source: master`` recording into an encoder (STREAM-11486)."""
    service = _recorder_service(request)
    _validated_recorder_session_id(service, session_id)
    try:
        return await run_in_threadpool(
            service.start_stream_encoder, session_id, fmt=body.format, bitrate_kbps=body.bitrate_kbps
        )
    except StreamSourceNotMaster as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except EncoderUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": str(exc)}) from exc
    except EncoderRequestRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/recorder/{session_id}/stream-encoder/stop")
async def api_stream_encoder_stop(request: Request, session_id: str) -> dict[str, Any]:
    service = _recorder_service(request)
    _validated_recorder_session_id(service, session_id)
    try:
        return await run_in_threadpool(service.stop_stream_encoder)
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class StreamRtmpConfigRequest(BaseModel):
    url: str
    key: str
    image: str | None = None
    video_size: str = DEFAULT_VIDEO_SIZE
    audio_kbps: int = DEFAULT_AUDIO_KBPS


@router.put("/recorder/stream/rtmp")
async def api_stream_rtmp_configure(request: Request, body: StreamRtmpConfigRequest) -> dict[str, Any]:
    """Store RTMP URL, key and optional still image for the next push (STREAM-11743)."""
    service = _recorder_service(request)
    try:
        return await run_in_threadpool(
            service.stream.configure_rtmp,
            url=body.url,
            key=body.key,
            image=body.image,
            video_size=body.video_size,
            audio_kbps=body.audio_kbps,
        )
    except RtmpConfigRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except StreamConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/recorder/stream/rtmp")
def api_stream_rtmp_config(request: Request) -> dict[str, Any]:
    return {"config": _recorder_service(request).stream.rtmp_config()}


class StreamStartRequest(BaseModel):
    sink: Literal["rtmp"]


@router.get("/recorder/stream")
def api_stream_status(request: Request) -> dict[str, Any]:
    return {"stream": _recorder_service(request).stream_status()}


@router.post("/recorder/{session_id}/stream", status_code=201)
async def api_stream_start(request: Request, session_id: str, body: StreamStartRequest) -> dict[str, Any]:
    """Tee a ``source: master`` recording into an RTMP push (STREAM-11743)."""
    service = _recorder_service(request)
    _validated_recorder_session_id(service, session_id)
    try:
        return await run_in_threadpool(service.start_stream, session_id, sink=body.sink)
    except StreamSourceNotMaster as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except EncoderUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": str(exc)}) from exc
    except (RtmpConfigRefused, StreamSinkUnknown) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (RecorderConflict, StreamConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/recorder/{session_id}/stream/stop")
async def api_stream_stop(request: Request, session_id: str) -> dict[str, Any]:
    service = _recorder_service(request)
    _validated_recorder_session_id(service, session_id)
    try:
        return await run_in_threadpool(service.stop_stream)
    except (RecorderConflict, StreamConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


__all__ = ["StreamEncoderStartRequest", "StreamRtmpConfigRequest", "StreamStartRequest", "router"]
