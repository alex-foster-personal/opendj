"""HTTP parity for your own track field values (issue #7880).

``PUT`` keeps the user's value for one field, ``DELETE`` reverts to the
analysed or imported value, ``GET`` lists them with the value a revert brings
back. Writes need ``X-Undo-Session`` like every library organization write;
``opendj track user-value`` is the CLI twin.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from apps.shared.events import publish
from apps.shared.state import library_org as org
from apps.shared.state import user_values

from .key_edit import KeyEditError, canonical_edit_key
from .library_org import Reader, Session, _http

router = APIRouter(prefix="/tracks", tags=["track-user-values"])
MOUNT_UNDER_API_PREFIX = True


class UserValueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The value, typed for its field: text, a list of artists, a number or a key.
    value: Any
    #: Who set it; defaults to the undo session.
    set_by: str | None = None


class UserValueOut(BaseModel):
    row: dict[str, Any]
    undo_id: str | None


class UserValueRevertOut(BaseModel):
    undo_id: str | None


class UserValuesOut(BaseModel):
    rows: list[dict[str, Any]]


def _changed(stable_id: str) -> None:
    # The browser refreshes rows on "tracks", the kind every other field edit publishes.
    publish("library.changed", {"kind": "tracks", "ids": [stable_id]})


def _canonical(field: str, value: Any) -> Any:
    """A key in any notation the key cell reads, as canonical Camelot."""
    if field != "key" or not isinstance(value, str):
        return value
    try:
        return canonical_edit_key(value)
    except KeyEditError as exc:
        raise _http(org.OrgError("VALIDATION", str(exc), {"field": field})) from exc


@router.get("/{stable_id}/user-values", response_model=UserValuesOut)
def list_track_user_values(stable_id: str, reader: Reader) -> UserValuesOut:
    return UserValuesOut(rows=user_values.list_user_values(reader, stable_id))


@router.put("/{stable_id}/user-values/{field}", response_model=UserValueOut)
def set_track_user_value(stable_id: str, field: str, body: UserValueIn, session: Session) -> UserValueOut:
    result = session.run(
        user_values.set_user_value,
        track_id=stable_id,
        field=field,
        value=_canonical(field, body.value),
        set_by=body.set_by or session.undo_session,
    )
    _changed(stable_id)
    return UserValueOut(row=result.row, undo_id=result.undo_id)


@router.delete("/{stable_id}/user-values/{field}", response_model=UserValueRevertOut)
def revert_track_user_value(stable_id: str, field: str, session: Session) -> UserValueRevertOut:
    undo_id = session.run(user_values.revert_user_value, track_id=stable_id, field=field)
    _changed(stable_id)
    return UserValueRevertOut(undo_id=undo_id)


__all__ = ["router"]
