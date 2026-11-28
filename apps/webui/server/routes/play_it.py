"""PLAY IT sort action (play-it-sort-action, LANE djcopilot-router pane).

CONTRACT this router owns:

  POST /api/v1/play-it/{playlist_id}/solve
    body:  PlayItGoalIn  {duration_min, peak_at_min?, floor_energy?,
                           ceiling_energy?}
    200:   PlayItSolveOut {playlist_id, etag, previous_order, proposed_order,
                            unchanged, steps: [PlayItStepOut],
                            constraints_unmet: [PlayItUnmetOut], solve_ms,
                            unscored_edges}
    404:   ErrorBody {error: "not_found", message}          unknown playlist
    422:   ErrorBody {error: "insufficient_data", message,
                       details: {missing: {bpm: [ids], key: [ids]}}}
           when more than 5% of the playlist's tracks are missing bpm or
           key (mirrors ``apps.dj_copilot.play_it._check_coverage``; energy
           is reported but not gating -- same known sqlite-backend gap
           documented in ``routes/copilot.py``).
    422:   ErrorBody {error: "invalid_goal", message}        bad SetGoal input

  POST /api/v1/play-it/{playlist_id}/score
    body:  PlayItScoreIn  {order: [stable_id, ...], ...PlayItGoalIn fields}
    200:   PlayItScoreOut {playlist_id, etag, order, edges: [PlayItEdgeOut],
                            objective, abrupt_edges, unscored_edges}
           Scores the given order edge by edge with the solver's scorer
           (``apps.dj_copilot.order_score``); no solve runs.
    422:   ErrorBody {error: "order_mismatch", message,
                       details: {missing: [ids], extra: [ids]}}
           when the order is not exactly the playlist's members.

This endpoint is pure compute over the read backend: it does not write
anything (no state.db / play_orders dependency), so it behaves identically
against ``InMemoryBackend`` fixtures and a live daemon. ``etag`` in the
response is ``compute_etag(playlist_id, playlist.updated_at)`` -- the same
value the (separately landing) playlists-write router's
``PUT /playlists/{id}/tracks`` expects as ``If-Match`` -- so a client can
solve, preview, and apply the proposed order (or reapply ``previous_order``
to undo) without a round trip to fetch a fresh etag first. Applying/undoing
is a plain call to that existing membership-replace endpoint; this router
does not duplicate it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Literal

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from apps.dj_copilot.order_score import score_order
from apps.dj_copilot.pinning import PinUnsatisfiableError
from apps.dj_copilot.set_goal import SetGoal
from apps.dj_copilot.solver import suggest_order
from apps.shared.harmonic import TrackFeature

from ..backend import StateBackend, Track
from ..deps import get_read_state
from ..errors import ErrorBody
from ..etag import compute_etag
from ..track_features import track_to_feature

router = APIRouter(prefix="/play-it", tags=["play-it"])
MOUNT_UNDER_API_PREFIX = True

_MISSING_FIELD_LIMIT: float = 0.05


class PlayItGoalIn(BaseModel):
    duration_min: int = Field(60, ge=30, le=240)
    peak_at_min: int | None = Field(None, ge=0)
    floor_energy: int = Field(3, ge=1, le=10)
    ceiling_energy: int = Field(9, ge=1, le=10)
    peak_pins: list[str] = Field(default_factory=list)
    opener_pins: list[str] = Field(default_factory=list)
    closer_pin: str | None = None


class PlayItStepOut(BaseModel):
    position: int
    stable_id: str
    title: str | None
    artist: str | None
    bpm: float | None
    key_camelot: str | None
    energy: int | None
    transition_hint: str
    camelot_distance: int | None
    bpm_delta_pct: float | None
    target_energy: float
    actual_energy: float
    pin_role: Literal["opener", "peak", "closer"] | None = None
    unscored: list[str] = Field(default_factory=list)


class PlayItUnmetOut(BaseModel):
    kind: str
    position: int
    detail: dict[str, float | str]


class PlayItSolveOut(BaseModel):
    playlist_id: str
    etag: str
    previous_order: list[str]
    proposed_order: list[str]
    unchanged: bool
    steps: list[PlayItStepOut]
    constraints_unmet: list[PlayItUnmetOut]
    solve_ms: float
    unscored_edges: int = 0


class PlayItScoreIn(PlayItGoalIn):
    order: list[str] = Field(description="Every playlist member's stable_id, in the order to score")


class PlayItEdgeOut(BaseModel):
    from_id: str
    to_id: str
    score: float
    camelot_distance: int | None
    bpm_delta_pct: float | None
    transition_hint: str
    unscored: list[str] = Field(default_factory=list)


class PlayItScoreOut(BaseModel):
    playlist_id: str
    etag: str
    order: list[str]
    edges: list[PlayItEdgeOut]
    objective: float
    abrupt_edges: int
    unscored_edges: int


def _missing_fields(features: list[TrackFeature]) -> dict[str, list[str]] | None:
    """bpm/key coverage gate; energy is reported elsewhere but not gating
    (SqliteBackend does not project it yet -- see routes/copilot.py)."""
    missing: dict[str, list[str]] = {"bpm": [], "key": []}
    for f in features:
        if f.bpm is None:
            missing["bpm"].append(f.stable_id)
        if not f.key_camelot:
            missing["key"].append(f.stable_id)
    total = max(1, len(features))
    if any(len(sids) / total > _MISSING_FIELD_LIMIT for sids in missing.values()):
        return missing
    return None


def _member_missing(playlist_id: str, items: list[str], tracks_map: Mapping[str, Track]) -> JSONResponse | None:
    missing_rows = [sid for sid in items if sid not in tracks_map]
    if not missing_rows:
        return None
    # Dangling membership = corrupt state.db; fail loudly, mirroring
    # routes/playlists.py's own PLAYLIST_MEMBER_MISSING guard.
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=ErrorBody(
            error="playlist_member_missing",
            message=(
                f"playlist {playlist_id} references {len(missing_rows)} "
                f"stable_ids with no track row (first: {missing_rows[:5]})"
            ),
        ).model_dump(),
    )


def _goal(body: PlayItGoalIn) -> SetGoal | JSONResponse:
    try:
        return SetGoal(
            duration_min=body.duration_min,
            peak_at_min=body.peak_at_min,
            floor_energy=body.floor_energy,
            ceiling_energy=body.ceiling_energy,
            peak_pins=tuple(body.peak_pins),
            opener_pins=tuple(body.opener_pins),
            closer_pin=body.closer_pin,
        )
    except ValueError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=ErrorBody(error="invalid_goal", message=str(exc)).model_dump(),
        )


@router.post(
    "/{playlist_id}/solve",
    response_model=PlayItSolveOut,
    responses={
        404: {"model": ErrorBody, "description": "unknown playlist"},
        422: {"model": ErrorBody, "description": "insufficient analysis data / bad goal"},
    },
)
def solve_play_it(
    playlist_id: str,
    body: PlayItGoalIn,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> PlayItSolveOut | JSONResponse:
    # Unknown playlist -> NotFoundError -> 404 via the app-level handler.
    playlist = backend.get_playlist(playlist_id)

    tracks_map = backend.get_tracks_bulk(playlist.items)
    dangling = _member_missing(playlist_id, playlist.items, tracks_map)
    if dangling is not None:
        return dangling

    ordered_tracks = [tracks_map[sid] for sid in playlist.items]
    features = [track_to_feature(t) for t in ordered_tracks]

    missing = _missing_fields(features)
    if missing is not None:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=ErrorBody(
                error="insufficient_data",
                message=(
                    f"playlist {playlist_id!r} failed PLAY IT pre-flight: "
                    + "; ".join(
                        f"{field}: {', '.join(sids[:5])}{'...' if len(sids) > 5 else ''}"
                        for field, sids in missing.items()
                        if sids
                    )
                ),
                details={"missing": missing},
            ).model_dump(),
        )

    goal = _goal(body)
    if isinstance(goal, JSONResponse):
        return goal

    try:
        result = suggest_order(tracks=features, goal=goal)
    except PinUnsatisfiableError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=ErrorBody(
                error="pin_unsatisfiable",
                message=str(exc),
                details={"reason": exc.reason, "missing": list(exc.missing)},
            ).model_dump(),
        )

    titles = {t.stable_id: t for t in ordered_tracks}
    feature_by_id = {f.stable_id: f for f in features}
    steps = [
        PlayItStepOut(
            position=trace.position,
            stable_id=trace.stable_id,
            title=titles[trace.stable_id].title,
            artist=titles[trace.stable_id].artist,
            bpm=feature_by_id[trace.stable_id].bpm,
            key_camelot=feature_by_id[trace.stable_id].key_camelot,
            energy=feature_by_id[trace.stable_id].energy,
            transition_hint=trace.transition_hint,
            camelot_distance=trace.camelot_distance,
            bpm_delta_pct=trace.bpm_delta_pct,
            target_energy=trace.target_energy,
            actual_energy=trace.actual_energy,
            pin_role=trace.pin_role,
            unscored=list(trace.unscored),
        )
        for trace in result.per_step_trace
    ]

    return PlayItSolveOut(
        playlist_id=playlist.playlist_id,
        etag=compute_etag(playlist.playlist_id, playlist.updated_at),
        previous_order=list(playlist.items),
        proposed_order=list(result.order),
        unchanged=result.order == list(playlist.items),
        steps=steps,
        constraints_unmet=[
            PlayItUnmetOut(kind=u.kind, position=u.position, detail=dict(u.detail)) for u in result.constraints_unmet
        ],
        solve_ms=result.solve_ms,
        unscored_edges=result.unscored_edges,
    )


@router.post(
    "/{playlist_id}/score",
    response_model=PlayItScoreOut,
    responses={
        404: {"model": ErrorBody, "description": "unknown playlist"},
        422: {"model": ErrorBody, "description": "order is not the playlist's members / bad goal"},
    },
)
def score_play_it_order(
    playlist_id: str,
    body: PlayItScoreIn,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> PlayItScoreOut | JSONResponse:
    """Score a given order edge by edge with the solver's scorer, without solving (#15612)."""
    playlist = backend.get_playlist(playlist_id)
    wanted, given = Counter(playlist.items), Counter(body.order)
    missing = sorted((wanted - given).elements())
    extra = sorted((given - wanted).elements())
    if missing or extra:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=ErrorBody(
                error="order_mismatch",
                message=f"order must hold exactly the playlist's members; missing: {missing}, extra: {extra}",
                details={"missing": missing, "extra": extra},
            ).model_dump(),
        )
    tracks_map = backend.get_tracks_bulk(body.order)
    dangling = _member_missing(playlist_id, body.order, tracks_map)
    if dangling is not None:
        return dangling
    goal = _goal(body)
    if isinstance(goal, JSONResponse):
        return goal
    scored = score_order([track_to_feature(tracks_map[sid]) for sid in body.order], goal)
    return PlayItScoreOut(
        playlist_id=playlist.playlist_id,
        etag=compute_etag(playlist.playlist_id, playlist.updated_at),
        order=list(body.order),
        edges=[
            PlayItEdgeOut(
                from_id=e.from_id,
                to_id=e.to_id,
                score=e.score,
                camelot_distance=e.camelot_distance,
                bpm_delta_pct=e.bpm_delta_pct,
                transition_hint=e.transition_hint,
                unscored=list(e.unscored),
            )
            for e in scored.edges
        ],
        objective=scored.objective,
        abrupt_edges=scored.abrupt_edges,
        unscored_edges=scored.unscored_edges,
    )
