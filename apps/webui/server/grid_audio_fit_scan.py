"""Judge the library's beatgrids against their audio (GRIDFIT-02).

Only unedited rekordbox PQTZ grids are judged. Own and edited grids return
explicit unknowns, so a deck never warns about a different grid. The audio is
the track's file on this machine,
decoded by the shipped `odj-audio` (`engine_decode.decode_f32`), so the
verdict is the same under the Tauri and Electron shells. Off-beat is judged
only when the in-house Beat This! analysis left its activations behind.

COST. About 1 s of one core per track (decode 0.15 to 0.4 s, judge 0.5 to
1.5 s, measured Tue 27 Oct 2026 on 3 to 8 minute tracks) and 140 to 280 MB
peak, so this is never part of a listing: it runs on its own thread, started
by `POST /beatgrid-flags/audio-fit/scan` or the CLI, and incrementally: a
track whose source, edits, grid, audio, activations and rule are unchanged is
skipped after a metadata snapshot. `judge_track` does one track on demand (a deck load).

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 judge_track(): verdict for one track, stored.
    [if] the track has no rekordbox grid or no audio here [then] unknown with
      that reason ⛔️ a guessed verdict or a crash
    [if] the decoder cannot read the file [then] unknown, decode_failed ⛔️ fit
    [if] the rule returns a reason [then] the stored row carries it ⛔️ reason null on a judged fit
  ✔︎ ✅ 🎯 scan_library(): every present track, incremental.
    [if] nothing changed since the last scan [then] nothing is decoded ⛔️
    [if] the audio file changed [then] re-judged ⛔️ a stale verdict

-Claude
"""

from __future__ import annotations

import logging
import math
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from apps.analysis_beatgrid.grid_audio_fit import GridAudioFit, GridBeat, judge_grid_against_audio, rule_version
from apps.shared.engine_decode import (
    EngineDecodeFailed,
    EngineDecodeLimitExceeded,
    EngineDecoderUnavailable,
    decode_f32,
    probe_duration_s,
)
from apps.shared.platform_paths import AssetResolver
from apps.webui.server import grid_audio_fit_store
from apps.webui.server.grid_audio_fit_inputs import (
    MAX_DURATION_S,
    MAX_PCM_BYTES,
    activation_snapshot,
    load_logits,
)
from apps.webui.server.grid_audio_fit_inputs import (
    Subject as _Subject,
)
from apps.webui.server.grid_audio_fit_inputs import (
    subjects as _subjects,
)
from apps.webui.server.grid_audio_fit_store import StoredGridAudioFit
from apps.webui.server.grid_quality_scan import ScanResult, ScanRunner, read_pqtz_grid

log = logging.getLogger(__name__)

REASON_NO_GRID = "no_rekordbox_grid"
REASON_GRID_UNREADABLE = "grid_unreadable"
REASON_NO_AUDIO = "audio_not_on_this_machine"
REASON_DECODE_FAILED = "decode_failed"
REASON_DECODER_UNAVAILABLE = "decoder_unavailable"

BACKGROUND_PAUSE_S = 0.05
WRITE_BATCH = 20
SCAN_THREAD_NAME = "grid-audio-fit-scan"


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _beat_logits(stable_id: str, resolver: AssetResolver) -> tuple[np.ndarray, float] | None:
    """Compatibility reader; judgments load their already-pinned descriptor."""
    return load_logits(activation_snapshot(stable_id, resolver))


def _is_current(previous: StoredGridAudioFit | None, subject: _Subject, rule: str) -> bool:
    return previous is not None and (previous.grid_version, previous.audio_version, previous.rule_version) == (
        subject.grid_version,
        subject.audio_version,
        rule,
    )


def current_rows(stable_ids: list[str]) -> dict[str, StoredGridAudioFit]:
    """Stored rows safe to present now, without probing or decoding anything."""
    stored = grid_audio_fit_store.read_many(stable_ids)
    rule = rule_version()
    return {
        s.stable_id: stored[s.stable_id] for s in _subjects(stable_ids) if _is_current(stored.get(s.stable_id), s, rule)
    }


def _row(subject: _Subject, rule: str, fit: GridAudioFit | None, reason: str | None) -> StoredGridAudioFit:
    return StoredGridAudioFit(
        stable_id=subject.stable_id,
        grid_version=subject.grid_version,
        audio_version=subject.audio_version,
        rule_version=rule,
        verdict=fit.verdict if fit is not None else "unknown",
        reason=reason,
        grid_bpm=fit.grid_bpm if fit else None,
        audio_bpm=fit.audio_bpm if fit else None,
        fold_sharpness_audio=fit.fold_sharpness_audio if fit else None,
        fold_sharpness_grid=fit.fold_sharpness_grid if fit else None,
        kick_offset_ms=fit.kick_offset_ms if fit else None,
        kick_spread_ms=fit.kick_spread_ms if fit else None,
        kick_coverage=fit.kick_coverage if fit else None,
        onbeat_ratio=fit.onbeat_ratio if fit else None,
        computed_at=_utc_now(),
    )


def _deck_grid(subject: _Subject, dat_path: Path) -> tuple[list[GridBeat], None] | tuple[None, str]:
    """The grid the deck plays, or why there is none.

    rekordbox's times with the MP3 lead-in taken off, exactly as `/anlz`
    serves it (`lead_in_shift.on_our_timeline`).
    """
    try:
        grid = read_pqtz_grid(dat_path)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        log.warning("grid-audio-fit: unreadable ANLZ %s (%s)", dat_path, exc)
        return None, REASON_GRID_UNREADABLE
    if grid is None:
        return None, REASON_NO_GRID
    beats = [
        GridBeat(t=round(t - subject.lead_in_s, 3), bpm=bpm)
        for t, bpm in zip(grid[0], grid[1], strict=True)
        if t - subject.lead_in_s >= 0
    ]
    if len(beats) < 2:
        return None, REASON_NO_GRID
    return beats, None


def _duration_reason(path: Path) -> str | None:
    duration = probe_duration_s(path)
    if duration is None or not math.isfinite(duration) or duration <= 0:
        return "audio_duration_unavailable"
    if duration > MAX_DURATION_S:
        return "audio_duration_exceeds_limit"
    return None


def _judge(subject: _Subject, rule: str) -> StoredGridAudioFit:
    if subject.scope_reason is not None:
        return _row(subject, rule, None, subject.scope_reason)
    if subject.dat_path is None:
        return _row(subject, rule, None, subject.grid_reason or REASON_NO_GRID)
    if subject.audio_path is None or subject.audio_version == "missing":
        return _row(subject, rule, None, REASON_NO_AUDIO)
    beats, reason = _deck_grid(subject, subject.dat_path)
    if beats is None:
        return _row(subject, rule, None, reason)
    try:
        duration_reason = _duration_reason(subject.audio_path)
        if duration_reason is not None:
            return _row(subject, rule, None, duration_reason)
        raw, sr, _channels = decode_f32(subject.audio_path, mono=True, max_bytes=MAX_PCM_BYTES)
    except EngineDecoderUnavailable:
        raise  # the engine itself is broken: stop, do not store a verdict per track
    except EngineDecodeLimitExceeded:
        return _row(subject, rule, None, "audio_decode_limit_exceeded")
    except EngineDecodeFailed as exc:
        log.warning("grid-audio-fit: %s", exc)
        return _row(subject, rule, None, REASON_DECODE_FAILED)
    beat_logits, logits_fps = load_logits(subject.activations) or (None, 50.0)
    fit = judge_grid_against_audio(
        np.frombuffer(raw, dtype="<f4"),
        sr,
        beats,
        beat_logits=beat_logits,
        logits_fps=logits_fps,
    )
    return _row(subject, rule, fit, fit.reason)


def judge_track(stable_id: str, *, force: bool = False) -> StoredGridAudioFit:
    """The current verdict for one track, judging it now if the stored one is stale."""
    rule = rule_version()
    subject = _subjects([stable_id])[0]
    previous = grid_audio_fit_store.read_many([stable_id]).get(stable_id)
    if not force and _is_current(previous, subject, rule):
        assert previous is not None
        return previous
    for _attempt in range(2):
        row = _judge(subject, rule)
        fresh = _subjects([stable_id])[0]
        if _is_current(row, fresh, rule):
            grid_audio_fit_store.upsert_many([row])
            return row
        subject = fresh
    raise RuntimeError(f"grid-audio-fit inputs changed during judgment for {stable_id}; retry")


def _write_current(rows: list[StoredGridAudioFit], rule: str) -> int:
    """Discard judgments whose pinned inputs changed before publication."""
    snapshots = {s.stable_id: s for s in _subjects([row.stable_id for row in rows])} if rows else {}
    current = [row for row in rows if _is_current(row, snapshots[row.stable_id], rule)]
    grid_audio_fit_store.upsert_many(current)
    return len(current)


def scan_library(*, scope: str = "present", pause_s: float = 0.0) -> ScanResult:
    """Bring the stored verdict of every present track up to date."""
    if scope != "present":
        raise ValueError("grid-audio-fit scans only tracks whose audio is on this machine (scope 'present')")
    started = time.perf_counter()
    rule = rule_version()
    subjects = _subjects(None)
    stored = grid_audio_fit_store.read_many([s.stable_id for s in subjects])
    pending: list[StoredGridAudioFit] = []
    judged = unchanged = written = 0
    for subject in subjects:
        previous = stored.get(subject.stable_id)
        if _is_current(previous, subject, rule):
            unchanged += 1
            continue
        pending.append(_judge(subject, rule))
        judged += 1
        if pause_s > 0:
            time.sleep(pause_s)
        if len(pending) >= WRITE_BATCH:
            written += _write_current(pending, rule)
            pending = []
    written += _write_current(pending, rule)
    return ScanResult(
        scope="present",
        considered=len(subjects),
        parsed=judged,
        unchanged=unchanged,
        written=written,
        duration_s=round(time.perf_counter() - started, 3),
        finished_at=_utc_now(),
    )


_RUNNER_GUARD = threading.Lock()


def runner_for(app_state: Any) -> ScanRunner:
    """The one audio-fit runner of a FastAPI app (`app.state`)."""
    with _RUNNER_GUARD:
        runner = getattr(app_state, "grid_audio_fit_runner", None)
        if runner is None:
            runner = ScanRunner(scan_library, thread_name=SCAN_THREAD_NAME, label="grid-audio-fit")
            app_state.grid_audio_fit_runner = runner
        return runner


__all__ = [
    "BACKGROUND_PAUSE_S",
    "SCAN_THREAD_NAME",
    "judge_track",
    "runner_for",
    "scan_library",
]
