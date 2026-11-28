"""Command-line surface for DJ Copilot (Phase 13).

Subcommands: ``play-it``, ``suggest-next``, ``find-similar``, ``peak-pressure``.
Exit codes 0/1/2.
No network, no live-DB writes.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from apps.shared.harmonic import TrackFeature
from apps.shared.paths import STATE_DB
from apps.shared.play_orders.schema import apply_play_order_migrations
from apps.shared.state.migrated_open import open_rw_migrated

from .peak_pressure import PeakPlay, compute_peak_pressure
from .pinning import PinUnsatisfiableError
from .play_it import InsufficientDataError, play_it
from .session_context import PlayedTrack, SessionContext, load_session_context
from .set_goal import ARCS, SetGoal
from .suggester import FindSimilarMode, find_similar_tracks, suggest_next


def _load_tracks_from_json(path: Path) -> list[TrackFeature]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        TrackFeature(
            stable_id=str(row["stable_id"]),
            artist=row.get("artist"),
            bpm=(None if row.get("bpm") is None else float(row["bpm"])),
            key_camelot=row.get("key_camelot") or row.get("key"),
            energy=(None if row.get("energy") is None else int(row["energy"])),
            title=row.get("title"),
            never_played=bool(row.get("never_played")),
        )
        for row in raw
    ]


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dj-copilot", description=__doc__)
    p.add_argument("--db", type=Path, default=STATE_DB)
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("play-it")
    pi.add_argument("--playlist", required=True)
    pi.add_argument("--tracks-json", type=Path, required=True)
    pi.add_argument("--duration", type=int, required=True)
    pi.add_argument("--peak-at", type=int, default=None)
    pi.add_argument("--floor", type=int, default=3)
    pi.add_argument("--ceiling", type=int, default=9)
    pi.add_argument("--open-on", default=None)
    pi.add_argument("--close-on", type=int, default=None)
    pi.add_argument("--name", default="PLAY IT")
    pi.add_argument("--overwrite", action="store_true")
    pi.add_argument("--peak-pin", action="append", default=[], dest="peak_pins")
    pi.add_argument("--opener-pin", action="append", default=[], dest="opener_pins")
    pi.add_argument("--closer-pin", default=None)
    pi.add_argument("--arc", choices=ARCS, default="peak_at")

    sn = sub.add_parser("suggest-next")
    sn.add_argument("--current", required=True)
    sn.add_argument("--library-json", type=Path, required=True)
    sn.add_argument("--top", type=int, default=10)
    sn.add_argument(
        "--source",
        default="manual",
        choices=["auto", "phase12", "rekordbox_history", "djay_history", "manual"],
    )
    sn.add_argument("--session-json", type=Path, default=None)
    sn.add_argument("--explain", action="store_true")

    fs = sub.add_parser("find-similar")
    fs.add_argument("--stable-id", required=True)
    fs.add_argument(
        "--mode",
        choices=["generic", "specific", "niche"],
        default="specific",
    )
    fs.add_argument("--library-json", type=Path, required=True)
    fs.add_argument("--limit", type=int, default=20)

    pp = sub.add_parser("peak-pressure")
    pp.add_argument("--timeline-json", type=Path, required=True)
    return p


def _cmd_play_it(args: argparse.Namespace) -> int:
    try:
        goal = SetGoal(
            duration_min=args.duration,
            peak_at_min=args.peak_at,
            floor_energy=args.floor,
            ceiling_energy=args.ceiling,
            open_on_key=args.open_on,
            close_on_energy=args.close_on,
            peak_pins=tuple(args.peak_pins),
            opener_pins=tuple(args.opener_pins),
            closer_pin=args.closer_pin,
            arc=args.arc,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        tracks = _load_tracks_from_json(args.tracks_json)
    except (FileNotFoundError, json.JSONDecodeError, KeyError) as exc:
        print(f"error: failed to load tracks-json: {exc}", file=sys.stderr)
        return 2

    conn = open_rw_migrated(args.db, apply_play_order_migrations)
    try:
        try:
            po_id, result = play_it(
                conn=conn,
                playlist_id=args.playlist,
                goal=goal,
                tracks=tracks,
                name=args.name,
                overwrite=args.overwrite,
            )
        except InsufficientDataError as exc:
            print(f"pre-flight failed: {exc}", file=sys.stderr)
            return 1
        except PinUnsatisfiableError as exc:
            print(f"error: {exc.reason}: {exc}", file=sys.stderr)
            return 2
        has_roles = any(
            getattr(step, "pin_role", None) for step in result.per_step_trace
        )
        arc_suffix = "" if goal.arc == "peak_at" else f", arc={goal.arc}"
        print(
            f"PLAY IT stored: play_order_id={po_id}, "
            f"tracks={len(result.order)}, solve_ms={result.solve_ms:.2f}{arc_suffix}"
        )
        if has_roles:
            print(f"{'#':>3}  {'stable_id':<40}  {'hint':<20}  {'role':<8}")
        else:
            print(f"{'#':>3}  {'stable_id':<40}  {'hint':<20}")
        for i, sid in enumerate(result.order):
            hint = (
                result.per_step_trace[i].transition_hint
                if i < len(result.per_step_trace)
                else ""
            )
            if has_roles:
                role = (
                    result.per_step_trace[i].pin_role or ""
                    if i < len(result.per_step_trace)
                    else ""
                )
                print(f"{i:>3}  {sid:<40}  {hint:<20}  {role:<8}")
            else:
                print(f"{i:>3}  {sid:<40}  {hint:<20}")
        if result.constraints_unmet:
            print(
                f"\nconstraints_unmet ({len(result.constraints_unmet)}):",
                file=sys.stderr,
            )
            for unmet in result.constraints_unmet:
                print(
                    f"  [{unmet.position:>3}] {unmet.kind} {unmet.detail}",
                    file=sys.stderr,
                )
        return 0
    finally:
        conn.close()


def _cmd_find_similar(args: argparse.Namespace) -> int:
    try:
        library = _load_tracks_from_json(args.library_json)
    except (FileNotFoundError, json.JSONDecodeError, KeyError) as exc:
        print(f"error: failed to load library-json: {exc}", file=sys.stderr)
        return 2

    mode: FindSimilarMode = args.mode
    try:
        if mode == "specific":
            conn = sqlite3.connect(":memory:")
            try:
                doc = find_similar_tracks(
                    conn,
                    stable_id=args.stable_id,
                    mode=mode,
                    limit=args.limit,
                    library=library,
                )
            finally:
                conn.close()
        else:
            from apps.shared.state import db as state_db

            conn = state_db.open_ro(args.db)
            try:
                doc = find_similar_tracks(
                    conn,
                    stable_id=args.stable_id,
                    mode=mode,
                    limit=args.limit,
                )
            finally:
                conn.close()
    except InsufficientDataError as exc:
        print(f"pre-flight failed: {exc}", file=sys.stderr)
        return 1
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"mode={doc['mode']} provider={doc['provider']} track={doc['stable_id']}")
    for i, row in enumerate(doc["candidates"]):
        rationales = row.get("rationale_numbers") or {}
        nums = ",".join(f"{k}={v:.3f}" for k, v in sorted(rationales.items()))
        suffix = f"  ({nums})" if nums else ""
        print(f"{i:>3}  {row['stable_id']:<40}  {row['score']:>6.3f}{suffix}")
    return 0


def _load_timeline_from_json(path: Path) -> list[PeakPlay]:
    """Rows of ``stable_id``, ``energy``, ``tags`` in play order."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("expected a JSON list of plays")
    return [
        PeakPlay(
            stable_id=str(row["stable_id"]),
            energy=(None if row.get("energy") is None else int(row["energy"])),
            tags=tuple(str(tag) for tag in row.get("tags") or ()),
        )
        for row in raw
    ]


def _cmd_peak_pressure(args: argparse.Namespace) -> int:
    try:
        plays = _load_timeline_from_json(args.timeline_json)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as exc:
        print(f"error: failed to load timeline-json {args.timeline_json}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(compute_peak_pressure(plays)), indent=2, sort_keys=True))
    return 0


def _cmd_suggest_next(args: argparse.Namespace) -> int:
    try:
        library = _load_tracks_from_json(args.library_json)
    except (FileNotFoundError, json.JSONDecodeError, KeyError) as exc:
        print(f"error: failed to load library-json: {exc}", file=sys.stderr)
        return 2

    context: SessionContext | None = None
    manual_recent: list[PlayedTrack] | None = None
    if args.session_json is not None:
        raw = json.loads(args.session_json.read_text(encoding="utf-8"))
        now = datetime.now(UTC)
        manual_recent = [
            PlayedTrack(
                stable_id=row["stable_id"],
                artist=row.get("artist"),
                bpm=row.get("bpm"),
                key_camelot=row.get("key_camelot") or row.get("key"),
                energy=row.get("energy"),
                played_at=now,
                title=row.get("title"),
            )
            for row in raw
        ]
        if args.source == "manual":
            context = SessionContext(
                recent=manual_recent,
                source="manual",
                captured_at=now,
            )

    conn = open_rw_migrated(args.db, apply_play_order_migrations)
    try:
        if context is None:
            # Honor --source: auto/phase12/rekordbox_history/djay_history
            # use the loader (which can read from state DB); manual with
            # no session-json yields an empty manual context.
            context = load_session_context(
                conn=conn,
                source=args.source,
                manual=manual_recent,
            )
        suggestions = suggest_next(
            conn=conn,
            current_stable_id=args.current,
            library=library,
            context=context,
            top_n=args.top,
            explain=args.explain,
        )
        print(
            f"{'#':>3}  {'stable_id':<40}  {'score':>6}  {'rationale':<40}"
        )
        for i, sug in enumerate(suggestions):
            tags = ",".join(sug.rationale_tags)
            print(
                f"{i:>3}  {sug.stable_id:<40}  "
                f"{sug.score:>6.3f}  {tags:<40}"
            )
            if sug.unscored:
                print(f"       unscored: {', '.join(sug.unscored)}")
            if sug.explain_text:
                print(f"       explain: {sug.explain_text}")
        return 0
    finally:
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "play-it":
        return _cmd_play_it(args)
    if args.cmd == "suggest-next":
        return _cmd_suggest_next(args)
    if args.cmd == "find-similar":
        return _cmd_find_similar(args)
    if args.cmd == "peak-pressure":
        return _cmd_peak_pressure(args)
    parser.error(f"unknown command {args.cmd!r}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
