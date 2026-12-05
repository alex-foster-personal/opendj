"""Read-only HQ-stem and lyric-match projection for issue #11220.

Stored artifacts and applicability verdicts remain authoritative; querying does
not write terminal states or start enrichment. Every present track has two
explicit axes, including incomplete work. All counters share the caller's fresh
resolvable-audio population before filtering or limiting items.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from apps.cloud import stem_index
from apps.lyrics import cache as lyrics_cache
from apps.lyrics import fetch_verdicts
from apps.lyrics.store import LyricVerdict, bulk_verdicts
from apps.lyrics.vocal_presence import coverage_verdict
from apps.vocals import cache as vocal_cache
from apps.webui.server.routes.ingest_coverage import lyrics_terminal_ids
from apps.webui.server.routes.ingest_job import valid_lyrics_ids

CompletionState = Literal["done", "na", "incomplete"]
CompletionReason = Literal[
    "no_lyrics",
    "no_vocals",
    "lyrics_terminal",
    "corrupt_bundle",
    "missing_bundle",
    "corrupt_lyrics",
    "corrupt_vocals",
    "missing_lyrics",
]


class AxisCompletion(BaseModel):
    state: CompletionState
    reason: CompletionReason | None


class TrackCompleteness(BaseModel):
    hq_stems: AxisCompletion
    lyric_match: AxisCompletion

    @property
    def complete(self) -> bool:
        return self.hq_stems.state != "incomplete" and self.lyric_match.state != "incomplete"


class AxisCompletionCounts(BaseModel):
    done: int = 0
    na: int = 0
    incomplete: int = 0


class LibraryCompleteness(BaseModel):
    enabled: bool
    denominator: Literal["present"] = "present"
    present: int
    hq_stems: AxisCompletionCounts
    lyric_match: AxisCompletionCounts
    complete: int
    incomplete: int


def _no_vocals_reason(
    verdict: LyricVerdict | None,
    vocal_path: Path,
    audio_path: Path,
) -> tuple[CompletionReason | None, bool]:
    """Applicability from the strongest available evidence, plus corrupt-cache signal."""
    if verdict is not None and verdict.effective == "no-lyrics":
        return "no_lyrics", False
    if verdict is not None and verdict.effective in ("vocal", "sparse"):
        return None, False
    try:
        entry = vocal_cache.load_valid_entry(vocal_path, audio_path)
    except ValueError:
        return None, True
    if entry is not None and coverage_verdict(entry["coverage_pct"]) == "no-lyrics":
        return "no_vocals", False
    return None, False


def _stems_axis(
    sid: str,
    done: set[str],
    corrupt: set[str],
    no_vocals: CompletionReason | None,
) -> AxisCompletion:
    if sid in done:
        return AxisCompletion(state="done", reason=None)
    if sid in corrupt:
        return AxisCompletion(state="incomplete", reason="corrupt_bundle")
    if no_vocals is not None:
        return AxisCompletion(state="na", reason=no_vocals)
    return AxisCompletion(state="incomplete", reason="missing_bundle")


def _lyrics_axis(
    sid: str,
    verdict: LyricVerdict | None,
    done: set[str],
    corrupt: set[str],
    terminal: set[str],
    no_vocals: CompletionReason | None,
    corrupt_vocals: bool,
) -> AxisCompletion:
    if verdict is not None and verdict.override == "no-lyrics":
        return AxisCompletion(state="na", reason="no_lyrics")
    if sid in done:
        return AxisCompletion(state="done", reason=None)
    if no_vocals is not None:
        return AxisCompletion(state="na", reason=no_vocals)
    if sid in terminal:
        return AxisCompletion(state="na", reason="lyrics_terminal")
    if sid in corrupt:
        return AxisCompletion(state="incomplete", reason="corrupt_lyrics")
    if corrupt_vocals:
        return AxisCompletion(state="incomplete", reason="corrupt_vocals")
    return AxisCompletion(state="incomplete", reason="missing_lyrics")


def _terminal_for_vocal_override(data_dir: Path, sid: str) -> bool:
    """Unavailable lyrics can be NA even when the human correctly marked vocals present."""
    fetched = fetch_verdicts.load_verdict(data_dir, sid)
    if fetched is None or fetched.outcome != "no_source":
        return False
    index = stem_index.load_cached_index_memo(data_dir)
    digest = next(
        (value for name, value in (index.get(sid) or {}).items() if name.startswith("vocals.")),
        None,
    )
    return fetch_verdicts.is_terminal_fresh(fetched, digest, data_dir=data_dir)


def read_completeness(
    conn: sqlite3.Connection,
    present: Sequence[tuple[str, str]],
    data_dir: Path,
    stems_done: set[str],
    stems_corrupt: set[str],
) -> dict[str, TrackCompleteness]:
    """Reuse canonical validators once per scan; chunk live applicability reads."""
    ids = [sid for sid, _path in present]
    verdicts: dict[str, LyricVerdict] = {}
    for start in range(0, len(ids), 500):
        verdicts.update(bulk_verdicts(conn, ids[start : start + 500]))
    lyrics_done, lyrics_corrupt = valid_lyrics_ids(lyrics_cache.cache_dir(data_dir))
    terminal = lyrics_terminal_ids(data_dir, ids)
    # A human vocal/sparse override vetoes automatic instrumentality, but
    # cannot make an unavailable lyric source exist. Keep only fresh no-source
    # terminal evidence for these tracks, using the fetch store's own rule.
    terminal = {
        sid
        for sid in terminal
        if not (sid in verdicts and verdicts[sid].override in ("vocal", "sparse"))
        or _terminal_for_vocal_override(data_dir, sid)
    }
    result: dict[str, TrackCompleteness] = {}
    for sid, audio_path in present:
        verdict = verdicts.get(sid)
        no_vocals, corrupt_vocals = _no_vocals_reason(
            verdict,
            vocal_cache.cache_path(data_dir, sid),
            Path(audio_path),
        )
        result[sid] = TrackCompleteness(
            hq_stems=_stems_axis(sid, stems_done, stems_corrupt, no_vocals),
            lyric_match=_lyrics_axis(
                sid,
                verdict,
                lyrics_done,
                lyrics_corrupt,
                terminal,
                no_vocals,
                corrupt_vocals,
            ),
        )
    return result


def summarize_completeness(
    tracks: dict[str, TrackCompleteness],
    *,
    enabled: bool,
) -> LibraryCompleteness:
    """Partitions are over the entire measured population, never a listed subset."""
    stems = AxisCompletionCounts()
    lyrics = AxisCompletionCounts()
    for track in tracks.values():
        for counts, axis in ((stems, track.hq_stems), (lyrics, track.lyric_match)):
            setattr(counts, axis.state, getattr(counts, axis.state) + 1)
    present = len(tracks)
    complete = sum(track.complete for track in tracks.values())
    for counts in (stems, lyrics):
        if counts.done + counts.na + counts.incomplete != present:
            raise RuntimeError("Completeness partition does not match present audio")
    return LibraryCompleteness(
        enabled=enabled,
        present=present,
        hq_stems=stems,
        lyric_match=lyrics,
        complete=complete,
        incomplete=present - complete,
    )
