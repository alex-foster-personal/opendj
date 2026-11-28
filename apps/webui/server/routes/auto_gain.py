"""Auto gain per track: what the deck applies at load, and the user's own value.

  GET /api/v1/auto-gain/tracks/{id}              resolved offset + why (AUTOGAIN-01..05)
  PUT /api/v1/auto-gain/tracks/{id}/user-offset  set or clear the user's dB (AUTOGAIN-04)

The deck reads the GET at every load and applies ``effective_offset_db`` at
the trim stage, under the TRIM knob. The analysed value comes from the
``loudness`` lane (integrated LUFS and true peak, BS.1770), the target and
on/off from the ``auto_gain`` UI pref, and the user value from the track field
``auto_gain_user_db``, which no analysis writes.

CLI twin: ``opendj track auto-gain <id> [set <dB>|clear]``; the pref is
``opendj api PUT /api/v1/ui-prefs`` with ``{"auto_gain": {...}}``.

-Claude
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from apps.analysis_loudness.http import auto_gain
from apps.shared.events import publish

from ..backend import StateBackend, Track
from ..deps import get_read_state, get_write_state
from ..etag import compute_etag
from ..track_loudness import measured_loudness
from . import ui_prefs

router = APIRouter(prefix="/auto-gain", tags=["auto-gain"])
MOUNT_UNDER_API_PREFIX = True

USER_FIELD = "auto_gain_user_db"


class AutoGainOut(BaseModel):
    stable_id: str
    status: Literal["analysed", "user", "not_analysed", "off"]
    enabled: bool
    target_lufs: float
    integrated_lufs: float | None
    true_peak_dbtp: float | None
    analysed_offset_db: float | None
    user_offset_db: float | None
    effective_offset_db: float
    limited_by: Literal["range", "true_peak"] | None
    #: Why the loudness is not usable, when it is not (lane status/reason).
    loudness_reason: str | None
    offset_min_db: float = auto_gain.OFFSET_MIN_DB
    offset_max_db: float = auto_gain.OFFSET_MAX_DB
    true_peak_ceiling_dbtp: float = auto_gain.TRUE_PEAK_CEILING_DBTP


class UserOffsetIn(BaseModel):
    #: dB, or null to drop the user's value and use the analysed one again.
    offset_db: float | None


def _measured_number(state_db_path: Path, stable_id: str, field: str) -> tuple[float | None, str | None]:
    """The measured loudness scalar, or None with the reason it is not usable.

    Read from the loudness projection itself, never through the lane selection: rekordbox has no loudness, so a
    rekordbox-mapped track's loudness lane serves nothing and every measured track read "not analysed"
    (AUTOGAIN-15136). A broken store is "not usable" with its reason, as the track route serves it.
    """
    try:
        measured = measured_loudness(state_db_path, stable_id, field)
    except (FileNotFoundError, RuntimeError, ValueError, sqlite3.Error) as error:
        return None, f"{field} unreadable ({type(error).__name__}: {error})"
    if measured.status != "ok":
        return None, measured.reason or f"{field} {measured.status}"
    return measured.lufs, None


def resolve_for_track(track: Track, prefs: dict[str, Any], state_db_path: Path) -> AutoGainOut:
    lufs, reason = _measured_number(state_db_path, track.stable_id, "loudness_lufs")
    peak, _ = _measured_number(state_db_path, track.stable_id, "loudness_dbtp")
    resolved = auto_gain.compute_auto_gain(
        enabled=prefs["enabled"],
        target_lufs=prefs["target_lufs"],
        integrated_lufs=lufs,
        true_peak_dbtp=peak,
        user_offset_db=track.auto_gain_user_db,
    )
    return AutoGainOut(
        stable_id=track.stable_id,
        status=resolved.status,
        enabled=resolved.enabled,
        target_lufs=resolved.target_lufs,
        integrated_lufs=resolved.integrated_lufs,
        true_peak_dbtp=resolved.true_peak_dbtp,
        analysed_offset_db=resolved.analysed_offset_db,
        user_offset_db=resolved.user_offset_db,
        effective_offset_db=resolved.effective_offset_db,
        limited_by=resolved.limited_by,
        loudness_reason=reason,
    )


def _state_db_path(request: Request) -> Path:
    return Path(request.app.state.state_db_path)


def _prefs(request: Request) -> dict[str, Any]:
    return ui_prefs.get_ui_prefs(request).auto_gain.model_dump()


@router.get("/tracks/{stable_id}", response_model=AutoGainOut)
def get_track_auto_gain(
    stable_id: str,
    request: Request,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> AutoGainOut:
    """The offset a deck applies when it loads this track, and why."""
    track = backend.get_track(stable_id)  # NotFoundError -> 404 (app handler)
    return resolve_for_track(track, _prefs(request), _state_db_path(request))


@router.put("/tracks/{stable_id}/user-offset", response_model=AutoGainOut)
def put_track_auto_gain_user_offset(
    stable_id: str,
    body: UserOffsetIn,
    request: Request,
    backend: StateBackend = Depends(get_write_state),  # noqa: B008  # FastAPI DI
) -> AutoGainOut:
    """Set (or clear with null) the user's own offset. It wins over the analysed
    one and is never replaced by re-analysis."""
    if body.offset_db is not None:
        try:
            auto_gain.validate_user_offset_db(body.offset_db)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail={"code": "AUTO_GAIN_INVALID", "message": str(exc)}) from exc
    current = backend.get_track(stable_id)  # NotFoundError -> 404 (app handler)
    updated = backend.update_track(
        stable_id,
        {USER_FIELD: body.offset_db},
        expected_etag=compute_etag(current.stable_id, current.updated_at, current.selection_tag),
        source="webui",
    )
    publish("library.changed", {"kind": "tracks", "ids": [stable_id]})
    return resolve_for_track(updated, _prefs(request), _state_db_path(request))
