"""Search, model calls, and finding storage for genre inference."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

from . import findings, groups, providers, taxonomy
from .pipeline_context import _Context, full_state, request_digest
from .pipeline_types import (
    FAIL_RETAGGED,
    OUTCOME_CANCELLED,
    OUTCOME_DONE,
    OUTCOME_FAILED,
    OUTCOME_UP_TO_DATE,
    TrackResult,
)


# --------------------------------------------------------------------- run
@dataclass(frozen=True)
class _Asked:
    ctx: _Context
    snippets: str | None
    paid_search: bool
    jev: providers.Answer | None = None
    deepseek: providers.Answer | None = None
    error: str | None = None


@dataclass(frozen=True)
class _Searched:
    """One query's search outcome: text, or an error; ``paid`` when the call was billed."""

    text: str | None
    paid: bool
    error: str | None = None


def _search(query: str, key: str) -> _Searched:
    """One billable search. Runs on a worker thread: no database."""
    try:
        return _Searched(providers.web_search(query, key), True)
    except providers.ResponseInvalid as exc:
        # The search was billed; only its body was unusable.
        return _Searched(None, True, f"search failed: {exc}")
    except providers.ProviderCallError as exc:
        return _Searched(None, False, f"search failed: {exc}")


def _ask(
    ctx: _Context,
    searched: _Searched,
    paid_here: bool,
    keys: Mapping[str, str],
    force_ask: bool,
    fused_digest: str | None,
) -> _Asked:
    """JEV and DeepSeek over the track's text. Runs on a worker thread: no database.

    ``paid_here`` is True for exactly one track per freshly searched query, so a
    search shared by duplicates is costed once.
    """
    if searched.text is None:
        return _Asked(ctx, None, paid_here, error=searched.error)
    state = full_state(ctx, searched.text)
    if not force_ask and fused_digest == request_digest(state):
        return _Asked(ctx, searched.text, paid_here)
    jev_answer = providers.JevProvider(keys["openrouter"]).answer(state)
    ds_answer = providers.DeepSeekProvider(keys["openrouter"]).answer(state)
    return _Asked(ctx, searched.text, paid_here, jev_answer, ds_answer)


def _store(conn: sqlite3.Connection, asked: _Asked) -> TrackResult:
    sid = asked.ctx.stable_id
    search_cost = providers.serper_usd_per_search() if asked.paid_search else 0.0
    if asked.paid_search and asked.snippets is not None:
        findings.put_search(
            conn, providers.search_query(asked.ctx.artist, asked.ctx.title), providers.QUERY_VERSION, asked.snippets
        )
    if asked.error is not None:
        return TrackResult(
            sid,
            OUTCOME_FAILED,
            asked.error,
            cost_usd=search_cost,
            paid_search=asked.paid_search,
            search_cost_usd=search_cost,
        )
    if asked.jev is None or asked.deepseek is None:
        return TrackResult(
            sid, OUTCOME_UP_TO_DATE, cost_usd=search_cost, paid_search=asked.paid_search, search_cost_usd=search_cost
        )
    return _store_answers(conn, asked, asked.jev, asked.deepseek, search_cost)


def _finding(sid: str, answer: providers.Answer | providers.Fused, **fields: Any) -> findings.Finding:
    return findings.Finding(
        stable_id=sid,
        status=findings.STATUS_OK if answer.genre else findings.STATUS_UNKNOWN,
        genre=answer.genre,
        confidence=answer.confidence,
        version=f"{taxonomy.TAXONOMY_VERSION} {providers.PROMPT_VERSION}",
        **fields,
    )


def _store_answers(
    conn: sqlite3.Connection, asked: _Asked, jev: providers.Answer, deepseek: providers.Answer, search_cost: float
) -> TrackResult:
    sid = asked.ctx.stable_id
    llm_cost = sum(a.cost_usd or 0.0 for a in (jev, deepseek))
    # GENRE-08: the group is read NOW, not as planned: a retag can move a track while the
    # calls are in flight. An asked track that moved was asked about its old name, so
    # nothing is stored (the answer would be read by every copy in its NEW group).
    grp = groups.load(conn)
    if grp.key(sid) != asked.ctx.group_key:
        return TrackResult(
            sid,
            OUTCOME_FAILED,
            FAIL_RETAGGED,
            cost_usd=llm_cost + search_cost,
            paid_search=asked.paid_search,
            search_cost_usd=search_cost,
        )
    # A failed call is not an answer: store no digest, so the next run asks again.
    digest = (
        None if jev.transient or deepseek.transient else request_digest(full_state(asked.ctx, asked.snippets or ""))
    )
    query = providers.search_query(asked.ctx.artist, asked.ctx.title)
    evidence = {
        "search_query": query,
        "query_version": providers.QUERY_VERSION,
        "snippets": bool(asked.snippets),
        # The group this answer is about: a later retag of the holder makes it unshared (GENRE-08).
        groups.EVIDENCE_IDENTITY: asked.ctx.group_key,
    }
    for answer in (jev, deepseek):
        findings.put_finding(
            conn,
            _finding(
                sid,
                answer,
                provider=answer.provider,
                reason=answer.reason,
                evidence=evidence,
                model=answer.model,
                request_digest=digest,
                cost_usd=answer.cost_usd,
            ),
        )
    # The group keeps ONE computed result, the one stored now; a track that left the
    # group meanwhile is no longer a copy and keeps its own findings.
    groups.delete_findings(conn, grp.siblings_of(sid), findings.COMPUTED_PROVIDERS)
    if jev.probabilities is not None:
        findings.put_vector(conn, sid, findings.PROVIDER_JEV, jev.probabilities)
    fused = providers.fuse(jev, deepseek)
    reason = None if fused.genre else f"jev: {jev.reason}; deepseek: {deepseek.reason}"
    findings.put_finding(
        conn,
        _finding(
            sid,
            fused,
            provider=findings.PROVIDER_FUSED,
            reason=reason,
            evidence={**evidence, "rule": fused.rule, "jev": jev.genre, "deepseek": deepseek.genre},
            model=f"{jev.model} + {deepseek.model}",
            request_digest=digest,
            cost_usd=round(llm_cost + search_cost, 6),
        ),
    )
    outcome = OUTCOME_DONE if fused.genre else OUTCOME_FAILED
    return TrackResult(
        sid,
        outcome,
        reason,
        fused.genre,
        fused.confidence,
        fused.rule,
        llm_cost + search_cost,
        asked.paid_search,
        search_cost,
    )


def _for_requested(conn: sqlite3.Connection, asked: _Asked, result: TrackResult) -> list[TrackResult]:
    """The group's result for each requested member: the first carries the cost, the rest share it.

    A requested member that left the group while the calls were in flight does not
    share the answer: it fails as :data:`FAIL_RETAGGED`, to be asked under its new name.
    So does every member when the copy that holds the group's result left it (an
    ``up_to_date`` group whose holder was retagged meanwhile has no result any more).
    """
    payer, *rest = asked.ctx.requested or (asked.ctx.stable_id,)
    shared = [
        replace(result, stable_id=sid, cost_usd=0.0, paid_search=False, search_cost_usd=0.0, shared_from=payer)
        for sid in rest
    ]
    grp = groups.load(conn)
    answered = (OUTCOME_DONE, OUTCOME_UP_TO_DATE)
    still = {sid for sid in (asked.ctx.stable_id, payer, *rest) if grp.key(sid) == asked.ctx.group_key}
    return [
        r
        if r.outcome not in answered or {asked.ctx.stable_id, r.stable_id} <= still
        else replace(r, outcome=OUTCOME_FAILED, reason=FAIL_RETAGGED, genre=None, confidence=None, rule=None)
        for r in (replace(result, stable_id=payer), *shared)
    ]


def _store_alone(conn: sqlite3.Connection, asked: _Asked) -> list[TrackResult]:
    """Store one group's result in its own write transaction and commit it.

    The lock is taken BEFORE the group is read again, so the membership the
    answer is checked against is the membership it is stored against.
    """
    began = groups.begin_write(conn)
    try:
        results = _for_requested(conn, asked, _store(conn, asked))
    except BaseException:
        if began:
            conn.rollback()
        raise
    conn.commit()
    return results


def _store_and_settle(
    conn: sqlite3.Connection, asked: _Asked, settle: Callable[[TrackResult], bool]
) -> list[TrackResult]:
    """Store one group and settle its requested members' jobs in one transaction.

    The store is kept when at least one member's claim still holds; when every
    one was cancelled meanwhile it is rolled back.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        results = _for_requested(conn, asked, _store(conn, asked))
        kept = [settle(result) for result in results]
        conn.execute("COMMIT" if any(kept) else "ROLLBACK")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    # Cancelled while the calls were in flight: the search was paid for, so it
    # stays cached, and the cost still counts; no finding is stored.
    if not any(kept) and asked.paid_search and asked.snippets is not None:
        findings.put_search(
            conn, providers.search_query(asked.ctx.artist, asked.ctx.title), providers.QUERY_VERSION, asked.snippets
        )
    return [
        result
        if held
        else replace(result, outcome=OUTCOME_CANCELLED, reason="cancelled while running", genre=None, confidence=None)
        for result, held in zip(results, kept, strict=True)
    ]


def required_keys(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Both keys, or :class:`providers.ProviderUnavailable` naming the first missing one."""
    return {
        "openrouter": providers.require_key(providers.OPENROUTER_KEY_ENV, environ),
        "serper": providers.require_key(providers.SERPER_KEY_ENV, environ),
    }


def _fused_digests(conn: sqlite3.Connection, contexts: Mapping[str, _Context]) -> dict[str, str | None]:
    stored = findings.findings_for(conn, contexts)
    return {
        sid: next(
            (f.request_digest for f in rows if f.provider == findings.PROVIDER_FUSED and f.request_digest is not None),
            None,
        )
        for sid, rows in stored.items()
    }


def _ask_all(
    conn: sqlite3.Connection, contexts: Mapping[str, _Context], keys: Mapping[str, str], *, force: bool, workers: int
) -> list[_Asked]:
    """Search each uncached query once, then ask the models for every track, concurrently."""
    fused_digest = _fused_digests(conn, contexts)
    query_of = {sid: providers.search_query(c.artist, c.title) for sid, c in contexts.items()}
    searched: dict[str, _Searched] = {}
    for query in dict.fromkeys(query_of.values()):
        text = findings.cached_search(conn, query, providers.QUERY_VERSION)
        if text is not None:
            searched[query] = _Searched(text, False)
    to_search = [q for q in dict.fromkeys(query_of.values()) if q not in searched]
    # The first track of each freshly searched query carries its cost; duplicates share it.
    payer = {q: next(sid for sid, qq in query_of.items() if qq == q) for q in to_search}

    def ask(c: _Context) -> _Asked:
        found = searched[query_of[c.stable_id]]
        paid_here = found.paid and payer.get(query_of[c.stable_id]) == c.stable_id
        return _ask(c, found, paid_here, keys, force, fused_digest.get(c.stable_id))

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        searched.update(zip(to_search, pool.map(lambda q: _search(q, keys["serper"]), to_search), strict=True))
        return list(pool.map(ask, contexts.values()))
