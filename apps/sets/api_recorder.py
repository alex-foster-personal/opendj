"""Recorder routes for the composed recorded-sets API."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from . import recorder_auto
from .api_deps import _recorder_service, _validated_recorder_session_id
from .capture import CaptureUnavailable, default_input_device
from .master_mix import MasterMixChunkRefused, MasterMixRecordingStopped
from .master_tap import MasterTapUnavailable, master_tap_channel
from .recorder_service import (
    ContinueAnswer,
    RecorderConflict,
    RecorderRequestInvalid,
    RecorderService,
    RecorderStartFailed,
    RecordSource,
    RememberedInputUnreadable,
)
from .recording_quality import RecordingQualityInvalid

router = APIRouter()
SourceName = Literal["djay_monitor", "rb_history", "opendj_decks"]


def _default_sources() -> list[SourceName]:
    return ["djay_monitor"]


class RecorderStartRequest(BaseModel):
    """Explicit capture configuration for the REC button (SET-10, SET-12).

    ``source`` is required, never defaulted: ``master`` records the app's own
    master bus (streamed in by the page, see ``/master-pcm``); ``loopback``
    and ``external`` record exactly one input, ``device_name`` (what the REC
    picker sends, resolved to an index at start) or a raw
    ``ffmpeg_device_idx``; ``none`` records the tracklist only.
    """

    session_id: str | None = Field(
        default=None,
        pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}(?:_\d+)?$",
    )
    source: RecordSource = Field(
        description=(
            "master: Open DJ's own master mix (post master fader, never the cue); "
            "loopback: a loopback input such as BlackHole; external: another input, "
            "e.g. an audio interface carrying a hardware mixer; none: tracklist only."
        )
    )
    ffmpeg_device_idx: int | None = Field(default=None, ge=0)
    device_name: str | None = Field(default=None, min_length=1, max_length=256)
    sources: list[SourceName] = Field(default_factory=_default_sources)

    @model_validator(mode="after")
    def _input_matches_source(self) -> RecorderStartRequest:
        named = (self.ffmpeg_device_idx is not None) + (self.device_name is not None)
        if self.source in ("loopback", "external") and named != 1:
            raise ValueError(f"source {self.source} names exactly one of ffmpeg_device_idx or device_name")
        if self.source in ("master", "none") and named != 0:
            raise ValueError(f"source {self.source} records no input, so names none")
        return self


class RecorderInputDevice(BaseModel):
    index: int
    name: str
    loopback: bool


class RecorderDevicesResponse(BaseModel):
    """The audio inputs REC can record from, and the one it preselects."""

    devices: list[RecorderInputDevice]
    default_name: str | None


class RecorderRememberedInput(BaseModel):
    """The source REC last started on: the master mix, a named input, or none
    (tracklist only)."""

    kind: Literal["master", "device", "none"]
    name: str | None = None


class RecorderRememberedInputResponse(BaseModel):
    """Wraps the choice so "nothing remembered yet" is a body, not a null one."""

    remembered: RecorderRememberedInput | None


class ContinuePending(BaseModel):
    session_id: str
    interrupted_at: str = Field(description="When the daemon closed the recording, ISO 8601 UTC.")


class RecorderContinueRequest(BaseModel):
    answer: ContinueAnswer = Field(
        description="continue appends to the same set and marks the gap; stop leaves the set closed."
    )


class RecorderAutoStart(BaseModel):
    enabled: bool = Field(description="Whether the first deck play starts REC (SETREC-11802b).")


class RecorderStatus(BaseModel):
    active: bool
    session_id: str | None
    pid: int | None
    owned: bool
    recoverable: bool
    capture: Literal["none", "unknown", "starting", "waiting_permission", "recording", "stopped", "failed"] = Field(
        description=(
            "The audio capture of the recording: none (not recording, or tracklist only), "
            "unknown (owned by another process), waiting_permission (macOS's microphone "
            "prompt is up and nothing is written yet), recording, or failed (SET-11)."
        )
    )
    capture_error: str | None = Field(
        description=(
            "Always present: why the capture failed in the engine's words (for example "
            "microphone access turned off at the macOS prompt) when capture is failed "
            "and the engine said why; null for idle, external, and every non-failed "
            "capture state (SET-11)."
        ),
    )
    capture_source: RecordSource | None = Field(
        default=None,
        description=(
            "What the owned recording records (master, loopback, external, none); null "
            "when idle or owned by another process. A master recording is fed by the "
            "/performance page, which attaches its master tap when it reads this (SET-12)."
        ),
    )
    recordings_dir: str | None = Field(
        default=None,
        description="The directory every session folder is written under.",
    )
    continue_pending: ContinuePending | None = Field(
        default=None,
        description=(
            "The recording that was running when Open DJ closed and waits on "
            "'Continue recording from where you were?' (SETREC-15677); no REC starts "
            "until it is answered. Null when nothing waits."
        ),
    )
    peak_dbfs: float | None = Field(
        default=None,
        description=(
            "Session peak of the master mix in dBFS, 20 log10(|peak| / 32768) over accepted "
            "int16 chunks (issue #10371); null when this process records no master-mix audio."
        ),
    )
    peak_dbfs_recent: float | None = Field(
        default=None,
        description="Peak dBFS over the last 3 s of accepted master-mix audio; null as peak_dbfs.",
    )
    clipped_samples: int | None = Field(
        default=None,
        description="Master-mix samples at full scale (+32767 or -32768); null as peak_dbfs.",
    )
    clip_events: int | None = Field(
        default=None,
        description=("Runs of 3 or more consecutive master-mix frames with a full-scale sample; null as peak_dbfs."),
    )
    elapsed_s: float | None = Field(
        default=None,
        description="Seconds since the owned recording started; null when idle or not owned.",
    )
    audio_bytes: int | None = Field(
        default=None,
        description="Master-mix PCM bytes accepted so far; null when no master-mix audio is recorded here.",
    )
    recorded_bytes: int | None = Field(
        default=None,
        description=(
            "Running size on disk of the current recording's audio segments, in bytes "
            "(the encoded file size, AAC, FLAC or WAV), for the master mix and device sources; "
            "null when idle, not owned, or recording the tracklist only."
        ),
    )
    write_rate_bytes_s: float | None = Field(
        default=None,
        description=(
            "How fast the recording's segments grow on disk, bytes per second over about the last 30 s "
            "(issue #10366); null when idle, not owned, or before two reads have measured it."
        ),
    )
    disk_free_bytes: int | None = Field(
        default=None,
        description="Free bytes on the sets root's filesystem, read at most every 10 s; null when idle or not owned.",
    )
    disk_minutes_left: float | None = Field(
        default=None,
        description="Minutes of recording left: disk_free_bytes / write_rate_bytes_s / 60; null while the rate is unknown or zero.",
    )


class RecordingQualityChoice(BaseModel):
    id: str
    label: str
    segment_format: Literal["aac", "flac", "wav"]
    bitrate_kbps: int | None = Field(default=None, description="Nominal bitrate of a lossy choice; null when lossless.")
    lossless: bool
    compressed: bool
    bytes_per_hour: int = Field(description="Predicted bytes per hour, worked out from the format.")
    size_is_estimate: bool = Field(description="True when bytes_per_hour uses a typical compression ratio.")
    size_basis: str


class RecordingQualityResponse(BaseModel):
    quality: str = Field(description="The quality the next recording is written in.")
    default: str
    choices: list[RecordingQualityChoice]


class RecordingQualityRequest(BaseModel):
    quality: str


class RecorderRecoveryRequest(BaseModel):
    expected_pid: int = Field(gt=0)


class RecorderAutoRequest(BaseModel):
    silence_stop_min: int | None = Field(
        default=None,
        ge=recorder_auto.SILENCE_STOP_MIN_RANGE[0],
        le=recorder_auto.SILENCE_STOP_MIN_RANGE[1],
    )


@router.get("/recorder", response_model=RecorderStatus)
def api_recorder_status(request: Request) -> dict[str, Any]:
    # Sync: status() can wait on the recorder lock while a start spawns
    # ffmpeg, and that wait must not stall the event loop.
    return _recorder_service(request).status()


@router.get("/recorder/devices", response_model=RecorderDevicesResponse)
def api_recorder_devices(request: Request) -> dict[str, Any]:
    """List audio inputs by name for the REC picker; 503 when unmeasurable.

    Sync on purpose: listing spawns ffmpeg, so it runs in the threadpool
    instead of stalling the event loop.
    """
    try:
        devices = _recorder_service(request).list_devices()
    except CaptureUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    default = default_input_device(devices)
    return {
        "devices": [asdict(device) for device in devices],
        "default_name": default.name if default is not None else None,
    }


@router.get(
    "/recorder/remembered-input",
    response_model=RecorderRememberedInputResponse,
)
def api_recorder_remembered_input(request: Request) -> dict[str, Any]:
    """The input REC last started on, kept by the daemon (null when unknown).

    Server-side because the desktop shell serves the UI from a per-launch
    loopback port, and browser storage forgets across ports (SET-10).
    """
    try:
        return {"remembered": _recorder_service(request).remembered_input()}
    except RememberedInputUnreadable as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/recorder/quality", response_model=RecordingQualityResponse)
def api_recorder_quality(request: Request) -> dict[str, Any]:
    """The recording quality setting and every choice with its predicted size per hour."""
    try:
        return _recorder_service(request).recording_quality()
    except RecordingQualityInvalid as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.put("/recorder/quality", response_model=RecordingQualityResponse)
def api_recorder_set_quality(request: Request, body: RecordingQualityRequest) -> dict[str, Any]:
    """Store the quality the NEXT recording uses; a running recording keeps its format."""
    try:
        return _recorder_service(request).set_recording_quality(body.quality)
    except RecordingQualityInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


#: The kill switch for the whole REC feature (SET-12 v1 fallback).
RECORDING_FLAG_ID = "sets.recording"
RECORDING_DISABLED = (
    "set recording is disabled in this build (feature flag sets.recording is off; see GET /api/v1/flags)"
)


def recording_refusal(request: Request) -> str | None:
    """Why REC cannot start in this build, or None.

    Both production apps mount ``app.state.feature_flags``; an app without a
    store (a bare test app) resolves every flag to its declared default, ON.
    """
    store = getattr(request.app.state, "feature_flags", None)
    if store is None or store.enabled(RECORDING_FLAG_ID):
        return None
    return RECORDING_DISABLED


async def _finalize_master_attach_failure(
    service: Any,
    session_id: str,
    reason: str,
) -> None:
    """Note attach failure and stop so the session dir holds an inspectable reason (SETREC-23)."""
    service.note_master_attach_failure(session_id, reason)
    await run_in_threadpool(service.stop, session_id)


@router.post(
    "/recorder/start",
    response_model=RecorderStatus,
    status_code=201,
)
async def api_recorder_start(
    request: Request,
    body: RecorderStartRequest,
) -> dict[str, Any]:
    """Start REC. A ``master`` start pushes the attach to the open page and
    answers only once its tap is connected, so the WAV begins within one
    order round trip of this request (SET-12); with no page to ask, nothing
    starts and the answer is 503 with the reason."""
    refusal = recording_refusal(request)
    if refusal is not None:
        raise HTTPException(status_code=403, detail=refusal)
    service = _recorder_service(request)
    channel = _master_channel_or_503(request) if body.source == "master" else None
    try:
        # In the threadpool: a device start resolves the input with ffmpeg and
        # waits out the capture startup check, both blocking.
        status = await run_in_threadpool(
            service.start,
            session_id=body.session_id,
            source=body.source,
            ffmpeg_device_idx=body.ffmpeg_device_idx,
            device_name=body.device_name,
            sources=tuple(body.sources),
        )
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecorderRequestInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except CaptureUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RecorderStartFailed as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if channel is None:
        return status
    return await _attach_master_tap(request, service, channel, status["session_id"])


async def _attach_master_tap(
    request: Request, service: RecorderService, channel: Any, session_id: str
) -> dict[str, Any]:
    """Connect the page's master tap to a live master recording, or settle it."""
    try:
        await channel.attach(request, session_id)
        service.mark_master_tap_attached(session_id)
    except MasterTapUnavailable as exc:
        reason = str(exc)
        await _finalize_master_attach_failure(service, session_id, reason)
        raise HTTPException(status_code=503, detail=f"the master mix could not be tapped: {exc}") from exc
    except BaseException as exc:
        if isinstance(exc, asyncio.CancelledError):
            reason = "master tap attach was cancelled before it connected"
        else:
            reason = f"master tap attach failed: {type(exc).__name__}: {exc}"
        await _finalize_master_attach_failure(service, session_id, reason)
        raise
    return await run_in_threadpool(service.status)


def _master_channel_or_503(request: Request) -> Any:
    try:
        channel = master_tap_channel(request)
    except MasterTapUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    reason = channel.unavailable_reason(request)
    if reason is not None:
        raise HTTPException(status_code=503, detail=reason)
    return channel


@router.post("/recorder/continue", response_model=RecorderStatus)
async def api_recorder_continue(request: Request, body: RecorderContinueRequest) -> dict[str, Any]:
    """Answer "Continue recording from where you were?" (SETREC-15677)."""
    service = _recorder_service(request)
    channel = None
    if body.answer == "continue" and service.continue_pending_source() == "master":
        channel = _master_channel_or_503(request)
    try:
        status = await run_in_threadpool(service.answer_continue, body.answer)
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (CaptureUnavailable, RecorderRequestInvalid) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if channel is None:
        return status
    return await _attach_master_tap(request, service, channel, status["session_id"])


@router.get("/recorder/auto-start", response_model=RecorderAutoStart)
def api_recorder_auto_start(request: Request) -> dict[str, Any]:
    return {"enabled": _recorder_service(request).auto_start_enabled()}


@router.put("/recorder/auto-start", response_model=RecorderAutoStart)
def api_recorder_set_auto_start(request: Request, body: RecorderAutoStart) -> dict[str, Any]:
    return {"enabled": _recorder_service(request).set_auto_start(body.enabled)}


@router.post(
    "/recorder/{session_id}/master-pcm",
    status_code=204,
    response_class=Response,
    responses={200: {"description": "dropped: the recording was cleanly stopped while this chunk was in flight"}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def api_recorder_master_pcm(
    request: Request,
    session_id: str,
    stream: str = Query(min_length=1, max_length=64),
    seq: int = Query(ge=0),
    sample_rate: int = Query(ge=8_000, le=192_000),
) -> Response:
    """One chunk of the page's master mix for a ``source: master`` recording (SET-12).

    The body is interleaved little-endian int16 stereo frames. 204 written;
    200 ``{"dropped": "recording_stopped"}`` when its recording was cleanly
    stopped while the chunk was in flight (the page ends quietly); 415 when
    ``Content-Type`` is not ``application/octet-stream``; 409 when no owned master
    recording has this id, or the chunk would leave a hole (a lost or
    out-of-order chunk); the page stops its tap and says so.
    """
    service = _recorder_service(request)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/octet-stream":
        raise HTTPException(
            status_code=415,
            detail="master PCM chunks must use application/octet-stream",
        )
    _validated_recorder_session_id(service, session_id)
    pcm = await request.body()
    try:
        await run_in_threadpool(
            service.write_master_pcm,
            session_id,
            stream=stream,
            seq=seq,
            sample_rate=sample_rate,
            pcm=pcm,
        )
    except MasterMixRecordingStopped:
        # The page's last chunk was in flight at a clean stop: expected, so it
        # is dropped and answered 200 with a reason the page ends on quietly.
        # Not a 4xx: a browser logs every 4xx as a console error (SET-12).
        return JSONResponse(status_code=200, content={"dropped": "recording_stopped", "session_id": session_id})
    except (RecorderConflict, MasterMixChunkRefused) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(status_code=204)


@router.get("/recorder/auto")
def api_recorder_auto_get(request: Request) -> dict[str, Any]:
    """The auto-REC settings: silence_stop_min minutes, null when auto-stop is off (#10375)."""
    try:
        config = recorder_auto.load(_recorder_service(request).sets_root)
    except recorder_auto.RecorderAutoConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return asdict(config)


@router.put("/recorder/auto")
def api_recorder_auto_put(request: Request, body: RecorderAutoRequest) -> dict[str, Any]:
    """Store the auto-REC settings under the sets root and return them (#10375)."""
    config = recorder_auto.RecorderAutoConfig(silence_stop_min=body.silence_stop_min)
    return asdict(recorder_auto.save(_recorder_service(request).sets_root, config))


@router.post("/recorder/{session_id}/stop", response_model=RecorderStatus)
async def api_recorder_stop(request: Request, session_id: str) -> dict[str, Any]:
    service = _recorder_service(request)
    _validated_recorder_session_id(service, session_id)
    try:
        status = service.stop(session_id)
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if status["capture"] == "failed":
        raise HTTPException(status_code=409, detail=status)
    return status


@router.post("/recorder/{session_id}/recover", response_model=RecorderStatus)
async def api_recorder_recover(
    request: Request,
    session_id: str,
    body: RecorderRecoveryRequest,
) -> dict[str, Any]:
    service = _recorder_service(request)
    _validated_recorder_session_id(service, session_id)
    try:
        return service.recover_stale(
            session_id,
            body.expected_pid,
        )
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


__all__ = [
    "RECORDING_DISABLED",
    "RECORDING_FLAG_ID",
    "ContinuePending",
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
    "SourceName",
    "recording_refusal",
    "router",
]
