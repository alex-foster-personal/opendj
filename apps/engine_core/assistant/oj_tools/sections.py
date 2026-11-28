"""A track's phrases (intro, verse, chorus, drop, breakdown, outro) with start times: ``track_sections``.

"Bring the transition forward to the second chorus" needs a time. The app
already has each track's phrase map in ``/api/v1/tracks/{id}/anlz``; Auto DJ's
own profile (``apps.autodj.http.build_service``) labels it in one vocabulary
whatever wrote it. This tool lists the sections with start times, numbers
each label's occurrences, and with ``section`` (and ``occurrence``) picks one,
so the model can pass its ``start_ms`` to the transition tools. A track with
no phrase analysis, or no beatgrid to place it on, says so plainly.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from apps.autodj.http import ProfileError, build_service
from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import MIRROR_PATH, engine_json
from apps.engine_core.assistant.oj_tools._args import int_arg, text_arg

TRACKS_PATH: str = "/api/v1/tracks"
#: The smallest waveform the route serves: only the phrases and grid are used.
ANLZ_POINTS: int = 100


def _clock(seconds: float) -> str:
    whole = max(0, round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def sections_answer(
    anlz: Mapping[str, Any], section: str | None = None, occurrence: int | None = None
) -> dict[str, Any]:
    """The sections of one ``/anlz`` payload with times, and the one asked for, or a plain reason there are none."""
    stable_id = anlz.get("stable_id")
    if not anlz.get("phrases"):
        return {
            "stable_id": stable_id,
            "sections": [],
            "reason": "this track has no phrase analysis; use a time or bars",
        }
    try:
        profile = build_service().profile_from_payloads(anlz)
    except ProfileError as exc:
        return {"stable_id": stable_id, "sections": [], "reason": f"the phrase map cannot be placed: {exc}"}
    seen: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    for row in profile.sections:
        seen[row.label] += 1
        rows.append(
            {
                "label": row.label,
                "raw": row.raw,
                "occurrence": seen[row.label],
                "start_ms": round(row.start_s * 1000),
                "end_ms": round(row.end_s * 1000),
                "start": _clock(row.start_s),
                "start_bar": row.start_bar,
                "bars": row.bars,
            }
        )
    out: dict[str, Any] = {"stable_id": stable_id, "source": profile.sections_source, "sections": rows}
    if section is not None:
        word = section.strip().casefold()
        hits = [entry for entry in rows if word in (entry["label"].casefold(), entry["raw"].casefold())]
        for index, hit in enumerate(hits, start=1):
            hit["nth"] = index
        want = occurrence or 1
        out["match"] = hits[want - 1] if len(hits) >= want else None
        if out["match"] is None:
            out["reason"] = f"this track has {len(hits)} section(s) called {section!r}, not {want}"
    return out


async def _stable_id(ctx: ToolContext, args: dict[str, Any]) -> str:
    stable_id = text_arg(args, "stable_id")
    deck = int_arg(args, "deck", low=1, high=4)
    if (stable_id is None) == (deck is None):
        raise ToolFailure("invalid_arguments", "give exactly one of stable_id or deck")
    if stable_id is not None:
        return stable_id
    mirror = await engine_json(ctx, "GET", MIRROR_PATH)
    loaded = ((mirror.get("decks") or {}).get(str(deck)) or {}).get("stable_id")
    if not loaded:
        raise ToolFailure("invalid_arguments", f"deck {deck} has no track loaded")
    return str(loaded)


async def _track_sections(ctx: ToolContext, args: dict[str, Any]) -> Any:
    section = text_arg(args, "section")
    occurrence = int_arg(args, "occurrence", low=1, high=64)
    stable_id = await _stable_id(ctx, args)
    anlz = await engine_json(ctx, "GET", f"{TRACKS_PATH}/{quote(stable_id, safe='')}/anlz?points={ANLZ_POINTS}")
    return sections_answer({**anlz, "stable_id": anlz.get("stable_id") or stable_id}, section, occurrence)


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="track_sections",
        description=(
            "A track's phrase sections with start times (label intro, verse, build, chorus, drop, breakdown, "
            "bridge, outro; raw is rekordbox's own word, e.g. Chorus), each numbered by occurrence. Give "
            "stable_id or a loaded deck; with section (and occurrence, default 1) it also returns that one as "
            "match, e.g. section chorus occurrence 2 for 'the second chorus'; pass match.start_ms to the "
            "transition tools. Says plainly when a track has no phrase analysis. "
            "CLI: opendj api GET /api/v1/tracks/{stable_id}/anlz; MCP: app_state with that path."
        ),
        parameters={
            "type": "object",
            "properties": {
                "stable_id": {"type": "string"},
                "deck": {"type": "integer", "minimum": 1, "maximum": 4, "description": "A loaded deck instead."},
                "section": {"type": "string", "description": "A label or raw word, e.g. chorus, drop, outro."},
                "occurrence": {"type": "integer", "minimum": 1, "description": "Which one: 2 is the second."},
            },
        },
        gate="read",
        run=_track_sections,
    ),
)
