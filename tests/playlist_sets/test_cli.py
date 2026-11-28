"""CLI tests for playlist sets (SET-05).

[if] the CLI performs a set [then] play_count increments and membership stays put, [else stop].
[if] the playlist-sets CLI diverges from the store contract [then] fail, [else stop].
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests.shared.playlist_sets.conftest import seed_playlist_sets_db

pytestmark = pytest.mark.requirement("SET-05")


def _run_cli(db: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "apps.playlist_sets", "--db", str(db), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def test_create_then_list(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    seed_playlist_sets_db(db)
    assert _run_cli(db, "create", "--playlist", "pl1", "--name", "A").returncode == 0
    assert _run_cli(db, "create", "--playlist", "pl1", "--name", "B").returncode == 0
    listed = _run_cli(db, "list", "--playlist", "pl1")
    assert listed.returncode == 0
    names = {line.split("\t", 1)[0] for line in listed.stdout.strip().splitlines()}
    assert names == {"A", "B"}


def test_perform_increments_membership_unchanged(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    seed_playlist_sets_db(db)
    created = _run_cli(db, "--json", "create", "--playlist", "pl1", "--name", "Gig")
    set_id = json.loads(created.stdout)["id"]
    conn = sqlite3.connect(db)
    before_entries = conn.execute(
        "SELECT stable_id, position FROM playlist_set_entries WHERE set_id=?",
        (set_id,),
    ).fetchall()
    performed = _run_cli(db, "--json", "perform", "--set", str(set_id))
    assert performed.returncode == 0
    body = json.loads(performed.stdout)
    assert body["kind"] == "performance"
    assert body["play_count"] == 1
    after_entries = conn.execute(
        "SELECT stable_id, position FROM playlist_set_entries WHERE set_id=?",
        (set_id,),
    ).fetchall()
    conn.close()
    assert before_entries == after_entries


@pytest.mark.requirement("SET-16223")
def test_remove_entry_success_and_refusal(tmp_path: Path) -> None:
    """[if] remove-entry runs on CLI [then] entry count drops or exit 1 on last."""
    db = tmp_path / "state.db"
    seed_playlist_sets_db(db)
    created = _run_cli(db, "--json", "create", "--playlist", "pl1", "--name", "Long")
    set_id = json.loads(created.stdout)["id"]
    conn = sqlite3.connect(db)
    conn.executemany(
        "INSERT INTO playlist_set_entries(set_id, stable_id, position) VALUES (?, ?, ?)",
        [(set_id, "x-a", 0), (set_id, "x-b", 1), (set_id, "x-c", 2)],
    )
    conn.commit()
    conn.close()
    ok = _run_cli(db, "--json", "remove-entry", "--set", str(set_id), "--position", "1")
    assert ok.returncode == 0
    body = json.loads(ok.stdout)
    assert [e["stable_id"] for e in body["entries"]] == ["x-a", "x-c"]
    shrink = _run_cli(db, "remove-entry", "--set", str(set_id), "--position", "0")
    assert shrink.returncode == 0
    bad = _run_cli(db, "remove-entry", "--set", str(set_id), "--position", "0")
    assert bad.returncode == 1


def test_practice_does_not_increment(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    seed_playlist_sets_db(db)
    created = _run_cli(db, "--json", "create", "--playlist", "pl1", "--name", "Rehearsal")
    set_id = json.loads(created.stdout)["id"]
    practiced = _run_cli(db, "--json", "practice", "--set", str(set_id))
    assert practiced.returncode == 0
    body = json.loads(practiced.stdout)
    assert body["kind"] == "practice"
    assert body["play_count"] == 0
