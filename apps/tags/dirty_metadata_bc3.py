"""BC3 dirty-metadata enrich: Grok draft, three lenses, SPLIT re-run, sidecar persist (issue #11177).

v0 never writes vendor library databases; proposals land in the title-fix sidecar only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace

from apps.tags.dirty_metadata import dirty_metadata_candidate
from apps.tags.title_fix import Proposal, Track, Verdict, regex_propose
from apps.tags.title_fix_model import Status
from apps.tags.title_fix_rows import (
    BC3_GROK_SOURCE,
    BC3_LENS_DIRT,
    BC3_LENS_FIDELITY,
    BC3_LENS_OVERWRITE,
    Bc3Provenance,
)
from apps.tags.title_fix_store import ProposalStore
from apps.tags.bc3_xai import draft_dirty_metadata_json, load_xai_config

DraftFn = Callable[..., tuple[dict[str, str], str]]


@dataclass(frozen=True)
class Bc3LensResult:
    name: str
    ok: bool
    reason: str = ""


@dataclass(frozen=True)
class Bc3TrackResult:
    track_id: str
    persisted: bool
    skip_reason: str
    lenses: tuple[Bc3LensResult, ...] = ()
    proposal_id: str | None = None


def _normalize(title: str, artist: str) -> tuple[str, str]:
    return title.strip(), artist.strip()


def rerun_splits(track: Track, *, title: str, artist: str) -> Proposal:
    """Re-run title-fix SPLIT rules on the Grok draft before persisting."""
    draft_track = replace(track, title=title, artist=artist)
    return regex_propose(draft_track)


def lens_dirt(track: Track, proposal: Proposal) -> Bc3LensResult:
    """The proposal must actually clean obvious dirt, not noop or widen junk."""
    raw_title, raw_artist = _normalize(track.title, track.artist)
    prop_title, prop_artist = _normalize(proposal.title, proposal.artist)
    if raw_title == prop_title and raw_artist == prop_artist:
        return Bc3LensResult(BC3_LENS_DIRT, False, "unchanged")
    baseline = regex_propose(track)
    if proposal.title == baseline.title and proposal.artist == baseline.artist and not baseline.transforms:
        return Bc3LensResult(BC3_LENS_DIRT, False, "no cleaning transforms")
    return Bc3LensResult(BC3_LENS_DIRT, True)


def lens_fidelity(track: Track, proposal: Proposal, *, eval_tags: Iterable[str] = ()) -> Bc3LensResult:
    """Reject drafts that would stomp artistic edge cases or approved rows."""
    tags = frozenset(eval_tags)
    if ("artistic_edge" in tags or track.id.startswith("edge-")) and _normalize(
        proposal.title, proposal.artist
    ) != _normalize(track.title, track.artist):
        return Bc3LensResult(BC3_LENS_FIDELITY, False, "artistic_edge")
    gate = dirty_metadata_candidate(track, eval_tags=tags)
    if (
        not gate.candidate
        and gate.skip_reason in ("artistic_edge", "approved", "store_clean")
        and _normalize(proposal.title, proposal.artist) != _normalize(track.title, track.artist)
    ):
        return Bc3LensResult(BC3_LENS_FIDELITY, False, gate.skip_reason)
    return Bc3LensResult(BC3_LENS_FIDELITY, True)


def lens_overwrite_risk(track: Track, proposal: Proposal, *, eval_tags: Iterable[str] = ()) -> Bc3LensResult:
    """must_not_overwrite and other no-touch rows must never get a persisted change."""
    tags = frozenset(eval_tags)
    if "must_not_overwrite" in tags:
        return Bc3LensResult(BC3_LENS_OVERWRITE, False, "must_not_overwrite")
    gate = dirty_metadata_candidate(track, eval_tags=tags, approved=bool(tags) and "approved" in tags)
    if not gate.candidate:
        if gate.skip_reason == "must_not_overwrite":
            return Bc3LensResult(BC3_LENS_OVERWRITE, False, gate.skip_reason)
        if gate.skip_reason in ("store_clean", "approved", "artistic_edge") and _normalize(
            proposal.title, proposal.artist
        ) != _normalize(track.title, track.artist):
            return Bc3LensResult(BC3_LENS_OVERWRITE, False, gate.skip_reason)
    return Bc3LensResult(BC3_LENS_OVERWRITE, True)


def run_bc3_lenses(
    track: Track,
    proposal: Proposal,
    *,
    eval_tags: Iterable[str] = (),
) -> tuple[Bc3LensResult, ...]:
    return (
        lens_dirt(track, proposal),
        lens_fidelity(track, proposal, eval_tags=eval_tags),
        lens_overwrite_risk(track, proposal, eval_tags=eval_tags),
    )


def _verdict_from_bc3(
    proposal: Proposal,
    *,
    provenance: Bc3Provenance,
) -> Verdict:
    status: Status = "review"
    return Verdict(
        status=status,
        artist=proposal.artist,
        title=proposal.title,
        source=BC3_GROK_SOURCE,
        regex=proposal,
        notes=provenance.note_lines(),
        tags=proposal.tags,
        original_artist=proposal.original_artist,
        featured_artists=proposal.featured_artists,
        producer=proposal.producer,
    )


def bc3_process_track(
    track: Track,
    *,
    eval_tags: Iterable[str] = (),
    approved: bool = False,
    draft_fn: DraftFn | None = None,
) -> tuple[Bc3TrackResult, Verdict | None]:
    """Draft with Grok (injected in tests), lenses, and SPLIT; no persistence."""
    gate = dirty_metadata_candidate(track, eval_tags=eval_tags, approved=approved)
    if not gate.candidate:
        return Bc3TrackResult(track.id, False, gate.skip_reason or "not_candidate"), None
    if draft_fn is None:
        load_xai_config()
    drafter = draft_fn or draft_dirty_metadata_json
    draft, model = drafter(title=track.title, artist=track.artist, filename=track.filename)
    proposal = rerun_splits(track, title=draft["title"], artist=draft["artist"])
    lenses = run_bc3_lenses(track, proposal, eval_tags=eval_tags)
    if not all(lens.ok for lens in lenses):
        failed = next(lens for lens in lenses if not lens.ok)
        return Bc3TrackResult(track.id, False, failed.name, lenses), None
    provenance = Bc3Provenance(
        model=model,
        lenses=tuple((lens.name, lens.ok, lens.reason) for lens in lenses),
        transforms=proposal.transforms,
    )
    verdict = _verdict_from_bc3(proposal, provenance=provenance)
    return Bc3TrackResult(track.id, True, "", lenses), verdict


def run_bc3_batch(
    store: ProposalStore,
    tracks: Sequence[Track],
    *,
    eval_tags_by_id: dict[str, tuple[str, ...]] | None = None,
    approved_by_id: dict[str, bool] | None = None,
    draft_fn: DraftFn | None = None,
    artists_by_id: dict[str, list[str]] | None = None,
) -> tuple[ScanRowLite, list[Bc3TrackResult]]:
    """Per-track BC3 fan-out; persists passing proposals to the sidecar only."""
    tag_map = eval_tags_by_id or {}
    artist_map = artists_by_id or {}
    approved_map = approved_by_id or {}
    candidates = [
        t
        for t in tracks
        if dirty_metadata_candidate(
            t, eval_tags=tag_map.get(t.id, ()), approved=approved_map.get(t.id, False)
        ).candidate
    ]
    scan = store.create_bc3_scan(len(candidates))
    results: list[Bc3TrackResult] = []
    processed = 0
    for track in tracks:
        tags = tag_map.get(track.id, ())
        approved = approved_map.get(track.id, False)
        gate = dirty_metadata_candidate(track, eval_tags=tags, approved=approved)
        if not gate.candidate:
            results.append(Bc3TrackResult(track.id, False, gate.skip_reason or "not_candidate"))
            continue
        result, verdict = bc3_process_track(
            track,
            eval_tags=tags,
            approved=approved,
            draft_fn=draft_fn,
        )
        if result.persisted and verdict is not None:
            row = store.add_verdict(scan.scan_id, track, artist_map.get(track.id, []), verdict)
            result = replace(result, proposal_id=row.proposal_id)
            processed += 1
        results.append(result)
    store.update_scan(scan.scan_id, finished_at=scan.started_at, state="done", processed=processed)
    return ScanRowLite(scan.scan_id, scan.requested, processed), results


@dataclass(frozen=True)
class ScanRowLite:
    scan_id: str
    requested: int
    processed: int


__all__ = [
    "Bc3LensResult",
    "Bc3TrackResult",
    "ScanRowLite",
    "bc3_process_track",
    "lens_dirt",
    "lens_fidelity",
    "lens_overwrite_risk",
    "rerun_splits",
    "run_bc3_batch",
    "run_bc3_lenses",
]
