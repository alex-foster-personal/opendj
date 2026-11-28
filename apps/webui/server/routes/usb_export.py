"""Standalone HTTP parity for safe Pioneer USB export workflow.

The feature orchestrator intentionally does not register this router in the
shared ``app.py`` hotspot. Integration must include it under ``/api/v1``.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from apps.feature_flags import FlagRefusal
from apps.shared.rekordbox_writeback import require_writeback_enabled
from apps.sync.usb.health import export_job_begin, export_job_fail, export_job_succeed
from apps.webui.server.routes.usb_gate import usb_export_gate
from apps.webui.server.routes.usb_volume_lock import VolumeBusy, fix_allowed, volume_operation

router = APIRouter(prefix="/usb-export", tags=["usb-export"])
MOUNT_UNDER_API_PREFIX = True
USB_VOLUME_BUSY_MESSAGE = "this stick is being ejected or written by another request; try again once it finishes"
USB_EXPORT_UNEXPECTED_FAILURE_MESSAGE = "USB export failed unexpectedly; see server logs"


class PlaylistModel(BaseModel):
    name: str
    track_ids: list[int] = Field(default_factory=list)
    parent_id: int | None = None


class TrackUpdateModel(BaseModel):
    id: int
    title: str | None = None
    rating: int | None = None
    bpmx100: int | None = None
    dj_comment: str | None = None
    color_id: int | None = None


class PlanRequest(BaseModel):
    template_path: str
    target_root: str
    playlists: list[PlaylistModel] = Field(default_factory=list)
    track_updates: list[TrackUpdateModel] = Field(default_factory=list)


class PlanModel(BaseModel):
    plan_id: str
    schema_version: int
    scope: str
    template_path: str
    template_sha256: str
    target_root: str
    volume_label: str
    volume_uuid: str
    authorization_id: str
    output_relative_path: str
    playlists: list[PlaylistModel]
    track_updates: list[TrackUpdateModel]


class ApplyRequest(BaseModel):
    plan: PlanModel
    confirmation: str


class ReceiptModel(BaseModel):
    plan_id: str
    volume_uuid: str
    output_relative_path: str
    output_sha256: str
    playlist_ids: list[int]
    verified: bool


class ReadbackRequest(BaseModel):
    plan: PlanModel
    receipt: ReceiptModel


class ReadbackModel(BaseModel):
    plan_id: str
    volume_uuid: str
    output_relative_path: str
    output_sha256: str
    playlists: list[dict[str, Any]]
    track_updates: list[dict[str, Any]]
    verified: bool


def _error(exc) -> JSONResponse:
    if exc.code == "platform_unsupported":
        status_code = 503
    elif exc.code.endswith(("_invalid", "_mismatch")):
        status_code = 422
    else:
        status_code = 409
    return JSONResponse(status_code=status_code, content={"detail": exc.to_dict()})


def _disabled_response(refusal: FlagRefusal | None) -> JSONResponse:
    """SAND-01/SAND-02: the same fourth refusal ``/api/v1/flags`` reports.

    A route that never read ``app.state.feature_flags`` stayed callable under
    the appstore profile even though the flag it exists to gate says off;
    this is the response that closes that gap. ``refusal`` is None when the
    flag is off for a LOCAL reason (a plain override, an explicit
    ``MDT_FEATURE_FLAGS_FILE``) rather than the shipped store profile or an
    actually-sandboxed runtime, in which case the response must not blame
    Apple's sandbox for a decision this machine made on its own.
    """
    detail: dict[str, str | None]
    if refusal is not None:
        detail = {
            "code": refusal.code,
            "message": refusal.message,
            "ui_title": refusal.ui_title,
        }
    else:
        detail = {
            "code": "usb_export_disabled_in_this_build",
            "message": "USB export is turned off by this build's own configuration.",
            "ui_title": None,
        }
    return JSONResponse(status_code=503, content={"detail": detail})


@router.post("/plan", response_model=PlanModel)
def plan_export(body: PlanRequest, request: Request) -> dict[str, Any] | JSONResponse:
    from apps.sync.usb.pioneer import export_workflow as workflow
    from apps.sync.usb.pioneer.writer_onelibrary import PlaylistSpec, TrackUpdate

    gate = usb_export_gate(request)
    if not gate.available:
        return _disabled_response(gate.refusal)
    try:
        # Planning reads the stick, so an eject must not unmount it midway
        # (Sol P1 4356187304).
        with volume_operation(body.target_root):
            plan = workflow.plan_export(
                template_path=body.template_path,
                target_root=body.target_root,
                playlists=tuple(
                    PlaylistSpec(
                        name=item.name,
                        track_ids=tuple(item.track_ids),
                        parent_id=item.parent_id,
                    )
                    for item in body.playlists
                ),
                track_updates=tuple(TrackUpdate(**item.model_dump()) for item in body.track_updates),
            )
    except VolumeBusy:
        return _busy_response()
    except workflow.UsbExportError as exc:
        return _error(exc)
    return plan.to_dict()


def _busy_response() -> JSONResponse:
    return JSONResponse(
        status_code=409,
        content={
            "detail": {
                "code": "usb_volume_busy",
                "message": USB_VOLUME_BUSY_MESSAGE,
            }
        },
    )


@router.post("/apply", response_model=ReceiptModel)
def apply_export(body: ApplyRequest, request: Request) -> dict[str, Any] | JSONResponse:
    # usb.export is checked FIRST so a disabled store build reports the SAME
    # refusal on apply as on plan/readback; checking the writeback gate first
    # would report the one-way-import refusal instead, a different reason for
    # the same disabled capability (SAND-01 review round 2, PR #1668).
    gate = usb_export_gate(request)
    if not gate.available:
        return _disabled_response(gate.refusal)
    from apps.sync.usb.pioneer import export_workflow as workflow

    require_writeback_enabled("http.usb-export.apply")
    attempt_token = export_job_begin(body.plan.plan_id)
    try:
        # Never overlap an eject of the same stick (Codex P1 4300896677).
        with volume_operation(body.plan.target_root):
            plan = workflow.ExportPlan.from_dict(body.plan.model_dump())
            receipt = workflow.apply_export(plan, confirmation=body.confirmation)
    except VolumeBusy:
        export_job_fail(attempt_token, "usb_volume_busy", USB_VOLUME_BUSY_MESSAGE)
        return _busy_response()
    except workflow.UsbExportError as exc:
        export_job_fail(attempt_token, exc.code, exc.message)
        return _error(exc)
    except Exception:
        export_job_fail(
            attempt_token,
            "usb_export_unexpected_failure",
            USB_EXPORT_UNEXPECTED_FAILURE_MESSAGE,
        )
        raise
    if receipt.verified:
        export_job_succeed(attempt_token)
    else:
        export_job_fail(
            attempt_token,
            "usb_export_unexpected_failure",
            USB_EXPORT_UNEXPECTED_FAILURE_MESSAGE,
        )
    return receipt.to_dict()


@router.post("/readback", response_model=ReadbackModel)
def readback_export(body: ReadbackRequest, request: Request) -> dict[str, Any] | JSONResponse:
    from apps.sync.usb.pioneer import export_workflow as workflow

    gate = usb_export_gate(request)
    if not gate.available:
        return _disabled_response(gate.refusal)
    try:
        # The stick stays held while it is read back, so an eject from another
        # tab or client cannot unmount it mid-read (Codex P2 4301348784).
        with volume_operation(body.plan.target_root):
            plan = workflow.ExportPlan.from_dict(body.plan.model_dump())
            receipt = workflow.ApplyReceipt.from_dict(body.receipt.model_dump())
            report = workflow.readback_export(plan, receipt)
    except VolumeBusy:
        return _busy_response()
    except workflow.UsbExportError as exc:
        return _error(exc)
    return report.to_dict()


# ----- agentic check / fix (#11168) -------------------------------------------


class AgentCheckRequest(BaseModel):
    volume_id: str = Field(min_length=1)


class AgentFindingModel(BaseModel):
    severity: Literal["info", "warn", "fail"]
    message: str
    path: str | None


class AgentCheckOut(BaseModel):
    volume_id: str
    mode: Literal["check"]
    skill: str
    model: str
    read_only: bool
    summary: str
    findings: list[AgentFindingModel]
    fix_suggestions: list[str]
    inventory: dict[str, Any]
    #: False while export or eject holds the stick; the fix control stays disabled then.
    fix_available: bool


class AgentFixRequest(BaseModel):
    volume_id: str = Field(min_length=1)
    check: AgentCheckOut
    confirmation: str


class AgentFixOut(BaseModel):
    volume_id: str
    mode: Literal["fix"]
    applied: bool
    steps: list[str]
    note: str


class AgentErrorDetail(BaseModel):
    code: str
    message: str


class AgentErrorOut(BaseModel):
    detail: AgentErrorDetail


_AGENT_RESPONSES: dict[int | str, dict[str, Any]] = {
    409: {
        "model": AgentErrorOut,
        "description": "usb_volume_busy while export or eject holds the stick, or usb_fix_not_confirmed",
    },
    502: {
        "model": AgentErrorOut,
        "description": "usb_agent_reply_invalid: the model reply did not match the report shape",
    },
    503: {"description": "usb.export disabled, volume discovery unavailable, or usb_agent_unavailable (no xAI key)"},
}


def _agent_error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": {"code": code, "message": message}})


@router.post("/agent-check", response_model=AgentCheckOut, responses=_AGENT_RESPONSES)
def agent_check(body: AgentCheckRequest, request: Request) -> dict[str, Any] | JSONResponse:
    """Read-only agentic check of one present stick; refused while export or eject holds it."""
    from apps.sync.usb.health import evaluate_volume_health
    from apps.sync.usb.pioneer import agent_check as check_mod
    from apps.webui.server.routes.usb_volumes import UsbDiscoveryUnavailable, present_volume_mount
    from apps.webui.server.routes.usb_volumes_mapping import _capability_response, _health_to_out

    gate = usb_export_gate(request)
    if not gate.available:
        return _disabled_response(gate.refusal)
    try:
        mount, diskutil_command = present_volume_mount(request, body.volume_id)
    except UsbDiscoveryUnavailable as exc:
        return _capability_response(exc)
    try:
        with volume_operation(mount):
            health = evaluate_volume_health(
                volume_id=body.volume_id, mount_root=mount, diskutil_command=diskutil_command
            )
            report = check_mod.run_agentic_check(
                volume_id=body.volume_id,
                mount_root=mount,
                health=_health_to_out(health).model_dump(),
                chat=check_mod._grok_with_web,
            )
    except VolumeBusy:
        return _busy_response()
    except check_mod.AgentReplyInvalid as exc:
        return _agent_error(502, "usb_agent_reply_invalid", str(exc))
    except RuntimeError as exc:
        return _agent_error(503, "usb_agent_unavailable", str(exc))
    return report.to_dict() | {"fix_available": fix_allowed(mount)}


@router.post("/agent-fix", response_model=AgentFixOut, responses=_AGENT_RESPONSES)
def agent_fix(body: AgentFixRequest, request: Request) -> dict[str, Any] | JSONResponse:
    """Warning-gated fix: refused without the confirmation phrase or while the stick is held."""
    from apps.sync.usb.pioneer import agent_check as check_mod
    from apps.webui.server.routes.usb_volumes import UsbDiscoveryUnavailable, present_volume_mount
    from apps.webui.server.routes.usb_volumes_mapping import _capability_response

    gate = usb_export_gate(request)
    if not gate.available:
        return _disabled_response(gate.refusal)
    # No writeback gate yet: this slice writes nothing (applied is always False).
    if body.confirmation.strip().lower() != check_mod.FIX_CONFIRMATION_PHRASE:
        return _agent_error(
            409,
            "usb_fix_not_confirmed",
            f"confirm the warning first; the fix needs {check_mod.FIX_CONFIRMATION_PHRASE!r}",
        )
    try:
        mount, _diskutil = present_volume_mount(request, body.volume_id)
    except UsbDiscoveryUnavailable as exc:
        return _capability_response(exc)
    if not fix_allowed(mount):
        return _busy_response()
    try:
        with volume_operation(mount):
            proposal = check_mod.propose_agentic_fix(
                volume_id=body.volume_id,
                fix_suggestions=body.check.fix_suggestions,
                confirmation=body.confirmation,
            )
    except VolumeBusy:
        return _busy_response()
    return proposal.to_dict()
