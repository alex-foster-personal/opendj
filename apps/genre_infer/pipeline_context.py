"""Track context building and duplicate-group planning for genre inference."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from apps.shared.state.user_values import effective_identity_sql

from . import findings, groups, jev, jev_store, providers, taxonomy
from .pipeline_types import OTHER_TITLES_MAX, SKIP_NO_ARTIST_TITLE, SKIP_NOT_A_TRACK


@dataclass(frozen=True)
class _Context:
    stable_id: str
    artist: str
    title: str
    base_state: str
    #: GENRE-08: the requested tracks this ask answers, the payer first (``stable_id`` may not be one of them).
    requested: tuple[str, ...] = ()
    #: The duplicate group the ask was planned for. Membership is read again when the
    #: result is stored: a retag can move a track while the calls are in flight.
    group_key: str = ""


# ------------------------------------------------------------------ context
def _other_titles(conn: sqlite3.Connection, facts: Mapping[str, Mapping[str, Any]]) -> dict[str, list[str]]:
    """stable_id -> up to 10 'artist - title' lines of the same artist's other live tracks."""
    artists = {str(f["artist"]) for f in facts.values() if f.get("artist")}
    by_artist: dict[str, list[tuple[str, str]]] = {}
    if artists:
        for sid, title, artists_json in conn.execute(
            f"SELECT stable_id, {effective_identity_sql('title')}, {effective_identity_sql('artist')} "
            "FROM tracks WHERE deleted_at IS NULL ORDER BY stable_id"
        ):
            name = jev_store.artist_name(artists_json)
            if name in artists and title:
                by_artist.setdefault(name, []).append((sid, f"{name} - {title}"))
    return {
        sid: [line for other, line in by_artist.get(str(f.get("artist")), []) if other != sid][:OTHER_TITLES_MAX]
        for sid, f in facts.items()
    }


def _artist_title(facts: Mapping[str, Any]) -> tuple[str, str]:
    return str(facts.get("artist") or "").strip(), str(facts.get("title") or "").strip()


def _searchable(artist: str, title: str) -> bool:
    return groups.nameable(artist, title)


def searchable_ids(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> list[str]:
    """The ids whose CURRENT artist and title are real (not empty, ``ID`` or ``Unknown``).

    Read at each call, so a track whose metadata is fixed later becomes searchable.
    """
    facts = jev_store.track_facts(conn, stable_ids)
    return [sid for sid in stable_ids if sid in facts and _searchable(*_artist_title(facts[sid]))]


def _contexts(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> tuple[dict[str, _Context], dict[str, str]]:
    """(contexts, skip reasons) for ``stable_ids``."""
    facts = jev_store.track_facts(conn, stable_ids)
    others = _other_titles(conn, facts)
    contexts: dict[str, _Context] = {}
    skipped: dict[str, str] = {}
    for sid in stable_ids:
        f = facts.get(sid)
        if f is None:
            skipped[sid] = SKIP_NOT_A_TRACK
            continue
        artist, title = _artist_title(f)
        if not _searchable(artist, title):
            skipped[sid] = SKIP_NO_ARTIST_TITLE
            continue
        state = jev.build_state(f)
        if others[sid]:
            state += "\nOther tracks by this artist in the library:\n" + "\n".join(others[sid])
        contexts[sid] = _Context(sid, artist, title, state)
    return contexts, skipped


def _bind_legacy(conn: sqlite3.Connection) -> None:
    """Give findings from before identities were recorded their identity, in one committed write."""
    began = groups.begin_write(conn)
    groups.bind_legacy(conn, groups.load(conn))
    if began:
        conn.commit()


def _plan(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> tuple[dict[str, _Context], dict[str, str]]:
    """(one context per duplicate group, skip reasons) for ``stable_ids`` (GENRE-08).

    The member asked is the copy that already holds the group's fused finding,
    so its stored request digest is compared with its own text; with no finding
    yet it is the first requested member.
    """
    contexts, skipped = _contexts(conn, stable_ids)
    grp = groups.load(conn)
    requested: dict[str, list[str]] = {}
    for sid in contexts:
        requested.setdefault(grp.key(sid), []).append(sid)
    firsts = [members[0] for members in requested.values()]
    stored = groups.findings_for(conn, grp, firsts, providers=[findings.PROVIDER_FUSED]) if firsts else {}
    holder_of = {sid: rows[0].stable_id for sid, rows in stored.items()}
    outside = [holder for holder in holder_of.values() if holder not in contexts]
    held_contexts = _contexts(conn, outside)[0] if outside else {}
    plan: dict[str, _Context] = {}
    for members in requested.values():
        holder = holder_of.get(members[0], members[0])
        ctx = contexts.get(holder) or held_contexts.get(holder) or contexts[members[0]]
        plan[ctx.stable_id] = replace(ctx, requested=tuple(members), group_key=grp.key(ctx.stable_id))
    return plan, skipped


def full_state(ctx: _Context, snippets: str) -> str:
    return ctx.base_state + ("\nWeb search results for this track:\n" + snippets if snippets.strip() else "")


def request_digest(state: str) -> str:
    doc = {
        "state": state,
        "taxonomy": taxonomy.TAXONOMY_VERSION,
        "prompt": providers.PROMPT_VERSION,
        "jev": providers.JEV_MODEL,
        "deepseek": providers.DEEPSEEK_MODEL,
        "query": providers.QUERY_VERSION,
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()
