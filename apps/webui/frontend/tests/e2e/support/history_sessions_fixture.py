"""Seed disposable root-Playwright history through the real session stores.

[if] the root fixture has fewer than two library tracks [then] fail explicitly.
[if] mode is populated [then] keep a current play and a recorded A, B, A timeline.
[if] mode is empty [then] remove only this helper's sets and start an empty session.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from apps.sets.state import Event, SetsState
from apps.webui.server.session_played import SessionPlayedStore

SESSION_ID = "e2e-history-recorded"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--mode", required=True, choices=("populated", "empty"))
    args = parser.parse_args()
    expected = Path(__file__).resolve().parents[1] / "fixtures" / "root-playwright-data"
    if args.data_dir.resolve() != expected:
        raise ValueError("history fixture writes are restricted to root-playwright-data")
    with sqlite3.connect(f"file:{args.data_dir / 'state' / 'state.db'}?mode=ro", uri=True) as connection:
        tracks = connection.execute(
            "SELECT stable_id FROM tracks WHERE deleted_at IS NULL ORDER BY stable_id"
        ).fetchall()
    if len(tracks) < 2:
        raise ValueError("history fixture requires two real ingested library tracks")
    stable_ids = [str(row[0]) for row in tracks[:2]]
    sets = SetsState(db_path=args.data_dir / "sets" / "sets.db")
    sets.delete_session(SESSION_ID)
    now_ms = int(time.time() * 1000)
    current = SessionPlayedStore(args.data_dir)
    current.new_session(now_ms=now_ms)
    if args.mode == "populated":
        current.add(stable_ids[0], now_ms=now_ms)
        started_at = datetime.now(UTC) - timedelta(days=1)
        sets.open_session(SESSION_ID, capture_device="e2e", started_at=started_at.isoformat())
        for index, stable_id in enumerate([stable_ids[0], stable_ids[1], stable_ids[0]]):
            timestamp_s = index * 180.0
            sets.record_event(
                Event(
                    session_id=SESSION_ID,
                    timestamp_s=timestamp_s,
                    wall_clock=(started_at + timedelta(seconds=timestamp_s)).isoformat(),
                    action="track_loaded",
                    source="opendj_decks",
                    deck="1",
                    track_stable_id=stable_id,
                    value={"audible_s": 120.0, "threshold_s": 30.0},
                )
            )
        sets.end_session(SESSION_ID, ended_at=(started_at + timedelta(minutes=9)).isoformat())
    print(json.dumps({"stable_ids": stable_ids, "session_id": SESSION_ID}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
