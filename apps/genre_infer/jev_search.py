"""Cmd K AI search (CMDK-20, issue #6093): rank a shortlist by JEV, in ONE call.

The bar shortlists tracks that can mix into the master (BPM range, compatible
key, not already played) from its own in-memory index, then sends that list
here with the DJ's words. JEV (``~typesafe/jev-latest`` on the OpenRouter
decisions endpoint, :mod:`apps.genre_infer.jev`) gets one STATE listing every
shortlisted track by number and one yes/no ("noul") question per track,
"does track N fit: <the words>?", and answers a probability for each. JEV
charges per call, not per question, so a whole shortlist costs one call.

The model sees only the text the library already has (artist, title, album,
genre, BPM, key); it never hears audio, and nothing it answers is written
anywhere. A missing key, a failed call or an answer missing any track is an
error with a reason, never a partial or invented ranking.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from apps.genre_infer import jev, keystore

#: The bar shortlists about 50; more would crowd JEV's context with little gain.
MAX_TRACKS = 60
MAX_WORDS = 200

_FIELDS: tuple[tuple[str, str], ...] = (
    ("artist", "Artist"),
    ("title", "Title"),
    ("album", "Album"),
    ("genre", "Genre"),
    ("bpm", "BPM"),
    ("key", "Key"),
)


class SearchKeyMissing(RuntimeError):
    """No OpenRouter key in the engine's environment."""


class SearchFailed(RuntimeError):
    """The call failed or its answer was unusable; the message says which."""


@dataclass(frozen=True)
class SearchTrack:
    stable_id: str
    fields: Mapping[str, Any]


def track_line(index: int, fields: Mapping[str, Any]) -> str:
    """``Track N: Artist: x; Title: y; BPM: 124`` with empty fields left out."""
    parts = []
    for key, label in _FIELDS:
        value = fields.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if isinstance(value, float):
            value = f"{value:g}"
        parts.append(f"{label}: {value}")
    return f"Track {index}: " + ("; ".join(parts) if parts else "(nothing known)")


def build_request(words: str, tracks: Sequence[SearchTrack], model: str) -> dict[str, Any]:
    """One STATE with every track numbered from 1, one noul question per track."""
    words = words.strip()
    if not words:
        raise ValueError("AI search needs words to judge the tracks against")
    if len(words) > MAX_WORDS:
        raise ValueError(f"AI search words are limited to {MAX_WORDS} characters")
    if not tracks:
        raise ValueError("AI search needs at least one track")
    if len(tracks) > MAX_TRACKS:
        raise ValueError(f"AI search takes at most {MAX_TRACKS} tracks, got {len(tracks)}")
    lines = [
        "The STATE lists tracks from a DJ's music library by number, with whatever artist, "
        "title, album, genre, tempo and key the library knows. The DJ is looking for: "
        f"{words}",
        "",
    ]
    lines += [track_line(i, t.fields) for i, t in enumerate(tracks, start=1)]
    questions = {
        f"t{i}": {
            "type": "noul",
            "instructions": f"Does track {i} fit what the DJ is looking for ({words})? Judge track {i} only.",
        }
        for i in range(1, len(tracks) + 1)
    }
    state = "\n".join(lines)
    if len(state) > jev.MAX_STATE_CHARS:
        raise ValueError("AI search shortlist is too long for JEV's context")
    return {"model": model, "state": state, "questions": questions}


def parse_answer(doc: Any, tracks: Sequence[SearchTrack]) -> dict[str, float]:
    """``{stable_id: P(fits)}`` for every track, or :class:`SearchFailed` naming what is missing."""
    answers = doc.get("answers") if isinstance(doc, Mapping) else None
    if not isinstance(answers, Mapping):
        raise SearchFailed("JEV's answer has no answers")
    out: dict[str, float] = {}
    for i, track in enumerate(tracks, start=1):
        ans = answers.get(f"t{i}")
        p = jev._prob(ans.get("noul")) if isinstance(ans, Mapping) else None
        if p is None:
            raise SearchFailed(f"JEV's answer for track {i} is missing or out of range")
        out[track.stable_id] = round(p, 4)
    return out


def rank(
    words: str,
    tracks: Sequence[SearchTrack],
    *,
    key: str | None = None,
    model: str | None = None,
    post: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Ask JEV once and return ``{scores, model, cost}``.

    ``post`` is the HTTP call (``jev._http_post``); tests pass a recorded reply.
    """
    key = key if key is not None else keystore.resolve(jev.KEY_ENV)
    if not key:
        raise SearchKeyMissing(f"AI search needs an OpenRouter key: set {jev.KEY_ENV} in the engine's environment")
    body = build_request(words, tracks, jev.resolve_model(model))
    try:
        doc = (post or jev._http_post)(body, key)
    except Exception as exc:  # urllib, http.client and json errors all mean the call failed
        raise SearchFailed(f"JEV call failed: {type(exc).__name__}: {exc}") from exc
    scores = parse_answer(doc, tracks)
    return {"scores": scores, "model": doc.get("model"), "cost": jev._cost(doc.get("usage"))}


def configured(environ: Mapping[str, str] | None = None) -> bool:
    """Whether an OpenRouter key is set (an empty value counts as unset)."""
    return bool(keystore.resolve(jev.KEY_ENV, environ))


def forum_configured(environ: Mapping[str, str] | None = None) -> bool:
    """Whether a Serper key is set for niche forum research (empty counts as unset)."""
    return keystore.serper_configured(environ)


# ----------------------------------------------------------------- niche forum research (issue #11191)


class ForumSearchKeyMissing(RuntimeError):
    """No Serper key in the engine's environment."""


class ForumSearchFailed(RuntimeError):
    """The search failed or its answer was unusable."""


class ForumPostRefused(RuntimeError):
    """A forum post was not sent (missing preview, wrong confirm token, or live post off)."""


FORUM_QUERY_TEMPLATE = 'DJ forum "{label}"'
FORUM_FIXTURE_ENV = "MDT_NICHE_FORUM_SERPER_FIXTURE"
FORUM_RESULTS_PER_LABEL = 6
_LIVE_POST_ENV = "MDT_NICHE_FORUM_POST_LIVE"

_FORUM_URL_MARKERS: tuple[str, ...] = (
    "forum",
    "/forums/",
    "discourse",
    "reddit.com/r/",
    "groups.google.com",
    "gearspace.com/board",
    "gearslutz.com",
    "pioneerdj.com/hc/",
    "virtualdj.com/forums",
    "serato.com/forum",
)


@dataclass(frozen=True)
class ForumHit:
    url: str
    title: str
    quote: str
    label: str


@dataclass(frozen=True)
class ForumPostPreview:
    preview_id: str
    target_url: str
    body: str
    confirm_token: str


_post_previews: dict[str, ForumPostPreview] = {}


def reset_forum_post_previews() -> None:
    """Clear pending forum post previews (tests only)."""
    _post_previews.clear()


def forum_query(label: str) -> str:
    """Frozen Serper query for one accepted niche label."""
    cleaned = label.strip()
    if not cleaned:
        raise ValueError("niche forum research needs a non-empty label")
    return FORUM_QUERY_TEMPLATE.format(label=cleaned.replace('"', ""))


def _is_forum_url(url: str) -> bool:
    lower = url.lower()
    return any(marker in lower for marker in _FORUM_URL_MARKERS)


def hits_from_serper(doc: Any, label: str) -> list[ForumHit]:
    """Forum thread rows with citation URL and quote or title; never library cosine neighbours."""
    organic = doc.get("organic") if isinstance(doc, Mapping) else None
    if not isinstance(organic, list):
        return []
    out: list[ForumHit] = []
    for row in organic:
        if not isinstance(row, Mapping):
            continue
        url = str(row.get("link") or row.get("url") or "").strip()
        if not url or not _is_forum_url(url):
            continue
        title = str(row.get("title") or "").strip()
        quote = str(row.get("snippet") or "").strip() or title
        if not title and not quote:
            continue
        out.append(
            ForumHit(
                url=url,
                title=title or quote[:120],
                quote=quote,
                label=label,
            )
        )
    return out


def _default_serper_post(body: dict[str, Any], key: str) -> dict[str, Any]:
    from apps.genre_infer import providers

    payload = {**providers.QUERY_PARAMS, **body}
    return providers._post_json(providers._serper_url(), payload, {"X-API-KEY": key})


def research_forum(
    labels: Sequence[str],
    *,
    key: str | None = None,
    search_post: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Return cited forum sources for accepted labels, or an honest empty list."""
    query_labels = [label.strip() for label in labels if label and label.strip()]
    if not query_labels:
        return {
            "schema": jev.FORUM_RESEARCH_SCHEMA,
            "query_labels": [],
            "status": "no_research_hits",
            "hits": [],
            "message": "no accepted niche labels to research",
        }
    post = search_post or _default_serper_post
    key = key if key is not None else keystore.resolve(keystore.SERPER_KEY_ENV)
    if not key and search_post is None:
        raise ForumSearchKeyMissing(
            f"niche forum research needs a Serper key: set {keystore.SERPER_KEY_ENV} in the engine environment"
        )
    merged: list[ForumHit] = []
    seen: set[str] = set()
    for label in query_labels:
        body = {"q": forum_query(label)}
        try:
            doc = post(body, key or "fixture")
        except Exception as exc:
            raise ForumSearchFailed(f"forum search failed for {label!r}: {type(exc).__name__}") from exc
        for hit in hits_from_serper(doc, label)[:FORUM_RESULTS_PER_LABEL]:
            if hit.url in seen:
                continue
            seen.add(hit.url)
            merged.append(hit)
            if len(merged) >= limit:
                break
        if len(merged) >= limit:
            break
    hit_dicts = [{"url": h.url, "title": h.title, "quote": h.quote, "label": h.label} for h in merged[:limit]]
    if not hit_dicts:
        return {
            "schema": jev.FORUM_RESEARCH_SCHEMA,
            "query_labels": query_labels,
            "status": "no_research_hits",
            "hits": [],
            "message": "no forum threads matched these niche labels",
        }
    return {
        "schema": jev.FORUM_RESEARCH_SCHEMA,
        "query_labels": query_labels,
        "status": "hits",
        "hits": hit_dicts,
        "message": None,
    }


def preview_forum_post(target_url: str, body: str) -> ForumPostPreview:
    """Stage a forum reply; nothing is sent until :func:`send_forum_post`."""
    import secrets

    target_url = target_url.strip()
    body = body.strip()
    if not target_url or not body:
        raise ValueError("forum post preview needs target_url and body")
    preview_id = secrets.token_urlsafe(12)
    confirm_token = secrets.token_urlsafe(16)
    preview = ForumPostPreview(preview_id, target_url, body, confirm_token)
    _post_previews[preview_id] = preview
    return preview


def send_forum_post(
    preview_id: str,
    confirm_token: str,
    *,
    post_http: Callable[[str, str], Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Send the previewed forum post only when ``confirm_token`` matches."""
    import os
    import secrets

    preview = _post_previews.get(preview_id)
    if preview is None or not secrets.compare_digest(preview.confirm_token, confirm_token):
        raise ForumPostRefused("forum post refused: confirm token does not match a preview")
    env = os.environ if environ is None else environ
    live = env.get(_LIVE_POST_ENV, "").strip().lower() in {"1", "true", "yes", "on"}
    sender = post_http
    if sender is None and live:
        raise ForumPostRefused("forum post live mode is on but no post_http seam is configured")
    if sender is None:
        raise ForumPostRefused(f"forum posts are preview-only until {_LIVE_POST_ENV}=1 and a post_http seam is wired")
    del _post_previews[preview_id]
    result = sender(preview.target_url, preview.body)
    return {
        "schema": jev.FORUM_RESEARCH_SCHEMA,
        "status": "sent",
        "target_url": preview.target_url,
        "body": preview.body,
        "result": result,
    }
