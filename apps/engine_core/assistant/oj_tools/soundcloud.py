"""SoundCloud from OJ (SC-16793): status, sign-in, the user's tracks, and uploading a recorded set.

Every tool calls one route in :data:`ROUTES` (``apps/webui/server/routes/soundcloud.py``),
the same routes the SoundCloud tab and ``opendj api`` use. ``soundcloud_upload_set``
is ``confirm``: the approval card is where the user acknowledges the rights to the
recording, so the tool sends ``acknowledge_rights`` only after that card is approved.
OJ never sees a password or a token: sign-in opens SoundCloud's own page in the
user's browser and the engine keeps the tokens in the Keychain.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlencode

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json
from apps.engine_core.assistant.oj_tools._args import int_arg, text_arg

# ----- configuration ------------------------------------------------------
BASE: str = "/api/v1/soundcloud"
STATUS_PATH: str = f"{BASE}/status"
SIGN_IN_PATH: str = f"{BASE}/sign-in"
TRACKS_PATH: str = f"{BASE}/tracks"
UPLOADS_PATH: str = f"{BASE}/uploads"
ROUTES: tuple[str, ...] = (STATUS_PATH, SIGN_IN_PATH, TRACKS_PATH, UPLOADS_PATH)
SHARING: tuple[str, ...] = ("private", "public")
MAX_TAGS: int = 30
#: Rows handed to the model per list call.
MAX_TRACK_ROWS: int = 50
TRACK_FIELDS: tuple[str, ...] = (
    "title",
    "permalink_url",
    "playback_count",
    "favoritings_count",
    "created_at",
    "sharing",
)


# ----- helpers ------------------------------------------------------------
def _tags_arg(args: dict[str, Any]) -> list[str]:
    tags = args.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS or not all(isinstance(t, str) and t.strip() for t in tags):
        raise ToolFailure(
            "invalid_arguments", f"tags must be a list of up to {MAX_TAGS} non-empty strings, got {tags!r}"
        )
    return [t.strip() for t in tags]


def _sharing_arg(args: dict[str, Any]) -> str:
    sharing = args.get("sharing", "private")
    if sharing not in SHARING:
        raise ToolFailure("invalid_arguments", f"sharing must be one of {', '.join(SHARING)}, got {sharing!r}")
    return str(sharing)


# ----- tools --------------------------------------------------------------
async def _soundcloud_status(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await engine_json(ctx, "GET", STATUS_PATH)


async def _soundcloud_sign_in(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await engine_json(ctx, "POST", SIGN_IN_PATH, {"open_browser": True})


async def _soundcloud_tracks(ctx: ToolContext, args: dict[str, Any]) -> Any:
    limit = int_arg(args, "limit", low=1, high=MAX_TRACK_ROWS, default=20)
    answer = await engine_json(ctx, "GET", f"{TRACKS_PATH}?{urlencode({'limit': limit})}")
    rows = answer["tracks"]
    return {
        "source": answer["source"],
        "tracks": [{name: row.get(name) for name in TRACK_FIELDS} for row in rows],
        "more": answer.get("next_href") is not None,
    }


async def _soundcloud_upload_set(ctx: ToolContext, args: dict[str, Any]) -> Any:
    body: dict[str, Any] = {
        "session_id": text_arg(args, "session_id", required=True),
        "acknowledge_rights": True,
        "sharing": _sharing_arg(args),
        "tags": _tags_arg(args),
    }
    for name in ("title", "description_intro", "genre", "artwork_path"):
        value = text_arg(args, name)
        if value is not None:
            body[name] = value
    return await engine_json(ctx, "POST", UPLOADS_PATH, body)


async def _soundcloud_upload_status(ctx: ToolContext, args: dict[str, Any]) -> Any:
    upload_id = text_arg(args, "upload_id")
    if upload_id is None:
        return {"uploads": await engine_json(ctx, "GET", UPLOADS_PATH)}
    return await engine_json(ctx, "GET", f"{UPLOADS_PATH}/{quote(upload_id, safe='')}")


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="soundcloud_status",
        description=(
            "Is SoundCloud ready: the API app is set up on this machine (else which names are missing and "
            "registration_url), the user is signed in, and as whom. Reads only. "
            "CLI: opendj api GET /api/v1/soundcloud/status; MCP: app_state with that path."
        ),
        parameters={"type": "object", "properties": {}},
        gate="read",
        run=_soundcloud_status,
    ),
    ToolSpec(
        name="soundcloud_sign_in",
        description=(
            "Open SoundCloud's own sign-in page in the user's browser so they sign in themselves; you never see "
            "a password or token. Fails engine_error naming 503 when the API app is not set up (then use "
            "soundcloud_browser_* tools instead) and 409 when the registered redirect URI does not reach this "
            "engine. CLI: opendj api POST /api/v1/soundcloud/sign-in."
        ),
        parameters={"type": "object", "properties": {}},
        gate="confirm",
        run=_soundcloud_sign_in,
    ),
    ToolSpec(
        name="soundcloud_tracks",
        description=(
            "The user's own SoundCloud tracks, newest first: title, link, play count, likes, date, sharing. "
            "Answers {source, tracks, more}. Needs sign-in (engine_error naming 401 otherwise). "
            "CLI: opendj api GET /api/v1/soundcloud/tracks?limit=N."
        ),
        parameters={
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": MAX_TRACK_ROWS}},
        },
        gate="read",
        run=_soundcloud_tracks,
    ),
    ToolSpec(
        name="soundcloud_upload_set",
        description=(
            "Upload one recorded set (session_id from set_find or set_tracklist) to the user's SoundCloud: the "
            "joined recording as audio, a title (default 'Live set, <date>'), the tracklist with timestamps in "
            "the description after description_intro, tags, genre, sharing (default private) and optional "
            "artwork_path (absolute jpg/png). Approving this card is the user confirming they hold the rights "
            "to publish the recording. Answers an upload with upload_id and state; poll soundcloud_upload_status. "
            "CLI: opendj api POST /api/v1/soundcloud/uploads."
        ),
        parameters={
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "title": {"type": "string", "maxLength": 200},
                "description_intro": {"type": "string", "maxLength": 2000},
                "tags": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_TAGS},
                "genre": {"type": "string"},
                "sharing": {"type": "string", "enum": list(SHARING)},
                "artwork_path": {"type": "string"},
            },
            "required": ["session_id"],
        },
        gate="confirm",
        run=_soundcloud_upload_set,
    ),
    ToolSpec(
        name="soundcloud_upload_status",
        description=(
            "Progress of a SoundCloud upload: state queued, joining, uploading, succeeded or failed, bytes "
            "sent of total, and on success the track link; on failure SoundCloud's reason. Omit upload_id "
            "to list every upload since the engine started. CLI: opendj api GET /api/v1/soundcloud/uploads/ID."
        ),
        parameters={"type": "object", "properties": {"upload_id": {"type": "string"}}},
        gate="read",
        run=_soundcloud_upload_status,
    ),
)
