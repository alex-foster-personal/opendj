"""Cloud offload HTTP surface (OFFLOAD, spec ``private-path-redacted``).

    POST /api/v1/offload/tracks                    {stable_ids}          -> 202 operation
    POST /api/v1/offload/playlists/{id}                                  -> 202 operation
    POST /api/v1/offload/restore                   {stable_ids, mode}    -> 202 operation
    POST /api/v1/offload/playlists/{id}/restore    {mode}                -> 202 operation
    GET  /api/v1/offload/operations[/{op_id}]                            -> progress
    POST /api/v1/offload/operations/{op_id}/cancel                       -> operation
    GET  /api/v1/offload/tracks?stable_ids=a,b                           -> per-track state
    GET  /api/v1/offload/summary                                         -> counts, bytes freed
    GET  /api/v1/offload/config                                          -> {configured, missing}
    GET  /api/v1/offload/credentials                                     -> per-field set + source
    PUT  /api/v1/offload/credentials   {account_id, access_key_id, bucket, secret_access_key}
    POST /api/v1/offload/credentials/test                                -> {ok, bucket, error, missing}
    POST /api/v1/offload/sweep                     {dry_run}             -> 202 operation

The context-menu entries, the CLI (``opendj offload ...``) and the MCP tools
(``offload_*``) all call these, so there is one implementation to drift.
``mode`` is ``temporary`` ("Download for 24h") or ``permanent`` ("Re-download
permanently"). Missing R2 credentials answer 503 naming the variables;
``GET /config`` says so up front (names only, never values), so the menu can
disable its items with a reason instead of letting every click fail.

-Claude
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from apps.cloud import credentials, offload, offload_ledger
from apps.cloud.config import CloudConfig, MissingEnvError

from ..backend import NotFoundError, StateBackend
from ..cloud_offload_service import Operation, service_for
from ..deps import get_read_state

router = APIRouter(prefix="/offload", tags=["cloud-offload"])
MOUNT_UNDER_API_PREFIX = True

MAX_IDS = 5000


class TracksIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stable_ids: list[str] = Field(min_length=1, max_length=MAX_IDS)


class RestoreIn(TracksIn):
    mode: offload_ledger.RestoreMode


class PlaylistRestoreIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: offload_ledger.RestoreMode


class OffloadConfigOut(BaseModel):
    """Whether this process can reach R2. ``missing`` names absent variables; it never carries a value."""

    configured: bool
    missing: list[str]


class SweepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = False


def _submit(request: Request, kind: str, stable_ids: list[str], **kwargs: Any) -> dict[str, Any]:
    try:
        op = service_for(request.app).submit(kind, stable_ids, **kwargs)  # type: ignore[arg-type]
    except MissingEnvError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "OFFLOAD_CREDENTIALS_MISSING", "message": str(exc)},
        ) from exc
    return op.wire()


def _playlist_ids(backend: StateBackend, playlist_id: str) -> list[str]:
    try:
        items = list(backend.get_playlist(playlist_id).items)
    except NotFoundError as exc:
        raise HTTPException(
            status_code=404, detail={"code": "PLAYLIST_NOT_FOUND", "message": f"no playlist {playlist_id}"}
        ) from exc
    if not items:
        raise HTTPException(
            status_code=409, detail={"code": "PLAYLIST_EMPTY", "message": f"playlist {playlist_id} has no tracks"}
        )
    return items


def _operation(request: Request, op_id: str) -> Operation:
    op = service_for(request.app).get(op_id)
    if op is None:
        raise HTTPException(status_code=404, detail={"code": "OPERATION_NOT_FOUND", "message": op_id})
    return op


@router.post("/tracks", status_code=202, operation_id="offload_tracks")
def offload_tracks(body: TracksIn, request: Request) -> dict[str, Any]:
    """Upload, verify, then delete the local files of each track."""
    return _submit(request, "offload", body.stable_ids)


@router.post("/playlists/{playlist_id}", status_code=202, operation_id="offload_playlist")
def offload_playlist(
    playlist_id: str,
    request: Request,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    return _submit(request, "offload", _playlist_ids(backend, playlist_id), playlist_id=playlist_id)


@router.post("/restore", status_code=202, operation_id="offload_restore")
def restore_tracks(body: RestoreIn, request: Request) -> dict[str, Any]:
    return _submit(request, "restore", body.stable_ids, mode=body.mode)


@router.post("/playlists/{playlist_id}/restore", status_code=202, operation_id="offload_restore_playlist")
def restore_playlist(
    playlist_id: str,
    body: PlaylistRestoreIn,
    request: Request,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    ids = _playlist_ids(backend, playlist_id)
    return _submit(request, "restore", ids, mode=body.mode, playlist_id=playlist_id)


@router.post("/sweep", status_code=202, operation_id="offload_sweep")
def run_sweep(body: SweepIn, request: Request) -> dict[str, Any]:
    return _submit(request, "sweep", [], dry_run=body.dry_run)


@router.get("/operations", operation_id="offload_operations")
def list_operations(request: Request) -> list[dict[str, Any]]:
    return [op.wire() for op in service_for(request.app).operations()]


@router.get("/operations/{op_id}", operation_id="offload_operation")
def get_operation(op_id: str, request: Request) -> dict[str, Any]:
    return _operation(request, op_id).wire()


@router.post("/operations/{op_id}/cancel", operation_id="offload_cancel")
def cancel_operation(op_id: str, request: Request) -> dict[str, Any]:
    _operation(request, op_id)
    op = service_for(request.app).cancel(op_id)
    assert op is not None
    return op.wire()


@router.get("/tracks", operation_id="offload_status")
def track_states(
    request: Request,
    stable_ids: str = Query(..., description="comma-separated stable_ids"),  # FastAPI DI
) -> dict[str, Any]:
    ids = [sid for sid in stable_ids.split(",") if sid]
    if not ids or len(ids) > MAX_IDS:
        raise HTTPException(status_code=422, detail={"code": "BAD_STABLE_IDS", "message": "1..5000 ids"})
    states = offload.offload_states(service_for(request.app).data_dir, ids)
    return {sid: (states[sid].wire() if sid in states else None) for sid in ids}


@router.get("/summary", operation_id="offload_summary")
def get_summary(request: Request) -> dict[str, int]:
    data_dir = service_for(request.app).data_dir
    if not offload_ledger.ledger_path(data_dir).is_file():
        return {**{state: 0 for state in offload_ledger.OFFLOAD_STATES}, "bytes_freed": 0}
    with offload_ledger.open_ledger(data_dir) as conn:
        return offload_ledger.summary(conn)


@router.get("/config", operation_id="offload_config", response_model=OffloadConfigOut)
def get_config() -> OffloadConfigOut:
    """Whether cloud offload is set up on this machine: the same check every submit makes, names only."""
    missing = credentials.missing()
    return OffloadConfigOut(configured=not missing, missing=missing)


class CredentialsIn(BaseModel):
    """Omitted fields are kept; a blank non-secret field clears it from settings."""

    model_config = ConfigDict(extra="forbid")
    account_id: str | None = Field(default=None, max_length=256)
    access_key_id: str | None = Field(default=None, max_length=256)
    bucket: str | None = Field(default=None, max_length=256)
    # No length rules: a 422 would echo the rejected input, and this one is a secret.
    secret_access_key: str | None = Field(default=None, repr=False)


class CredentialsTestOut(BaseModel):
    ok: bool
    bucket: str | None = None
    error: str | None = None
    # Variable names only (never values), so the app can name each field by its on-screen label.
    missing: list[str] = Field(default_factory=list)


def _credentials_status() -> dict[str, Any]:
    try:
        return credentials.status()
    except credentials.CredentialsError as exc:
        raise HTTPException(503, {"code": "OFFLOAD_CREDENTIALS_UNREADABLE", "message": str(exc)}) from exc


@router.get("/credentials", operation_id="offload_credentials")
def get_credentials() -> dict[str, Any]:
    """Which R2 fields are set and where from; the secret shows only as set/unset."""
    return _credentials_status()


@router.put("/credentials", operation_id="offload_set_credentials")
def put_credentials(body: CredentialsIn) -> dict[str, Any]:
    """Non-secret fields go to app settings, the secret to the Keychain; answers like GET."""
    if body.secret_access_key is not None and not body.secret_access_key.strip():
        raise HTTPException(
            400,
            {"code": "OFFLOAD_SECRET_BLANK", "message": "secret_access_key is blank; omit it to keep the stored one"},
        )
    try:
        credentials.update(
            account_id=body.account_id,
            access_key_id=body.access_key_id,
            bucket=body.bucket,
            secret_access_key=body.secret_access_key,
        )
    except credentials.CredentialsError as exc:
        raise HTTPException(503, {"code": "OFFLOAD_KEYCHAIN_UNAVAILABLE", "message": str(exc)}) from exc
    return _credentials_status()


def probe_bucket(cfg: CloudConfig) -> None:  # pragma: no cover - network; tests replace it
    """One HEAD on the audio bucket; raises with the provider's error code on refusal."""
    import boto3  # type: ignore[import-not-found]

    from apps.cloud.asset_store import SIGV4_REGION

    boto3.client(
        "s3",
        endpoint_url=cfg.r2_endpoint,
        aws_access_key_id=cfg.r2_access_key_id,
        aws_secret_access_key=cfg.r2_secret_access_key,
        region_name=SIGV4_REGION,
    ).head_bucket(Bucket=cfg.audio_bucket)


def _error_name(exc: Exception) -> str:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code") if hasattr(exc, "response") else None
    return f"{code or type(exc).__name__}: {exc}"


@router.post("/credentials/test", operation_id="offload_test_credentials", response_model=CredentialsTestOut)
def test_credentials() -> CredentialsTestOut:
    """A real, cheap call (HEAD on the audio bucket) with the resolved credentials."""
    try:
        cfg = credentials.load_config()
    except MissingEnvError as exc:
        return CredentialsTestOut(ok=False, error=f"OFFLOAD_CREDENTIALS_MISSING: {exc}", missing=credentials.missing())
    try:
        probe_bucket(cfg)
    except Exception as exc:  # noqa: BLE001 - every refusal is reported by name, not raised
        return CredentialsTestOut(ok=False, bucket=cfg.audio_bucket, error=_error_name(exc))
    return CredentialsTestOut(ok=True, bucket=cfg.audio_bucket)
