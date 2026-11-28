"""Tests for ``apps.dedup.apply``."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from apps.dedup import apply as apply_mod
from apps.dedup import schema as dedup_schema
from apps.dedup.clusters_write import record_hash_duplicate

# This module exercises live-write MECHANICS against tmp fixtures, so it runs
# with the one-way rekordbox import gate ON (root conftest reads the marker).
# It never touches a real rekordbox target.
pytestmark = pytest.mark.rekordbox_writeback


def _seed_cluster(dedup_db: Path, *, canonical: str, alias: str, cluster_id: int = 1) -> None:
    conn = dedup_schema.ensure_schema(dedup_db)
    try:
        conn.execute(
            "INSERT INTO duplicate_clusters (cluster_id, canonical_stable_id, canonical_path, rationale) VALUES (?, ?, ?, ?)",
            (cluster_id, "cano", canonical, "test"),
        )
        conn.execute(
            "INSERT INTO track_aliases (alias_stable_id, alias_path, cluster_id, canonical_stable_id, similarity) VALUES (?, ?, ?, ?, ?)",
            ("alia", alias, cluster_id, "cano", 0.95),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.requirement("SETPREP-10626")
def test_audio_hash_cluster_plans_one_rewrite_without_the_self_alias(tmp_path: Path) -> None:
    """[if] an audio_hash cluster carries the canonical self-alias [then] the plan rewrites only the copy, [else stop]."""
    conn = dedup_schema.ensure_schema(tmp_path / "dedup.sqlite")
    try:
        record_hash_duplicate(
            conn, "new-id", "old-id", "sha256:" + "ab" * 32, new_path="/b/copy.mp3", existing_path="/a/orig.mp3"
        )
        plan = apply_mod._load_rewrite_plan(conn)
    finally:
        conn.close()
    assert [(row.canonical_path, row.alias_path) for row in plan] == [("/a/orig.mp3", "/b/copy.mp3")]


def _peek(db: Path, cid: str) -> str | None:
    conn = sqlite3.connect(db)
    try:
        row = conn.execute("SELECT FolderPath FROM djmdContent WHERE ID = ?", (cid,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.mark.requirement("META-03")
def test_dry_run_no_db_mutation(tmp_path: Path, tmp_rb_db: Path) -> None:
    dedup_db = tmp_path / "phase7.sqlite"
    conn = sqlite3.connect(tmp_rb_db)
    row = conn.execute("SELECT ID, FolderPath FROM djmdContent LIMIT 1").fetchone()
    conn.close()
    if row is None:
        pytest.skip("rb fixture empty")
    _rb_id, rb_path = row
    _seed_cluster(dedup_db, canonical="/canonical/path.mp3", alias=rb_path)

    before = _sha(tmp_rb_db)
    res = apply_mod.run_apply(
        apply_paths=apply_mod.DedupApplyPaths(
            dedup_db_path=dedup_db,
            rb_db_path=tmp_rb_db,
            plan_csv=tmp_path / "plan.csv",
            plan_md=tmp_path / "plan.md",
        ),
        live=False,
    )
    assert _sha(tmp_rb_db) == before, "dry-run mutated DB"
    assert res["dry_run"] is True
    assert res["plan_rows"] == 1
    assert res["with_rb"] == 1
    assert (tmp_path / "plan.csv").exists()
    assert (tmp_path / "plan.md").exists()


@pytest.mark.requirement("META-03")
def test_dry_run_plan_csv_shape(tmp_path: Path, tmp_rb_db: Path) -> None:
    dedup_db = tmp_path / "phase7.sqlite"
    _seed_cluster(dedup_db, canonical="/canon.mp3", alias="/alias-no-match.mp3")
    apply_mod.run_apply(
        apply_paths=apply_mod.DedupApplyPaths(
            dedup_db_path=dedup_db,
            rb_db_path=tmp_rb_db,
            plan_csv=tmp_path / "plan.csv",
            plan_md=tmp_path / "plan.md",
        ),
        live=False,
    )
    import csv

    with open(tmp_path / "plan.csv", encoding="utf-8") as fh:
        header = next(csv.reader(fh))
    assert header == [
        "cluster_id",
        "canonical_path",
        "alias_path",
        "rb_content_ids",
        "playlist_names",
    ]


@pytest.mark.requirement("META-03")
def test_cautious_live_rewrites_one_row(tmp_path: Path, tmp_rb_db: Path, monkeypatch) -> None:
    import pyrekordbox.db6.database as rb_db_mod

    monkeypatch.setattr(rb_db_mod, "get_rekordbox_pid", lambda: 0)

    dedup_db = tmp_path / "phase7.sqlite"
    conn = sqlite3.connect(tmp_rb_db)
    row = conn.execute("SELECT ID, FolderPath FROM djmdContent LIMIT 1").fetchone()
    conn.close()
    if row is None:
        pytest.skip("rb fixture empty")
    rb_id, rb_path = row
    canonical = str(tmp_path / "canonical" / "file.mp3")
    _seed_cluster(dedup_db, canonical=canonical, alias=rb_path)

    res = apply_mod.run_apply(
        apply_paths=apply_mod.DedupApplyPaths(
            dedup_db_path=dedup_db,
            rb_db_path=tmp_rb_db,
            plan_csv=tmp_path / "plan.csv",
            plan_md=tmp_path / "plan.md",
            backup_dir=tmp_path / "backups",
        ),
        live=True,
        allow_rb_running=True,
        confirm_fn=lambda: True,
    )

    assert res["applied"] == 1, f"expected 1 applied, got {res}"
    assert res["verified"] is True
    assert res["backup"] is not None
    assert res["reversal"] is not None
    assert _peek(tmp_rb_db, str(rb_id)) == canonical


@pytest.mark.requirement("META-03")
def test_abort_if_rb_running(tmp_path: Path, tmp_rb_db: Path, monkeypatch) -> None:
    monkeypatch.setattr(apply_mod, "_rekordbox_running", lambda: True)
    dedup_db = tmp_path / "phase7.sqlite"
    _seed_cluster(dedup_db, canonical="/a.mp3", alias="/b.mp3")
    before = _sha(tmp_rb_db)

    res = apply_mod.run_apply(
        apply_paths=apply_mod.DedupApplyPaths(
            dedup_db_path=dedup_db,
            rb_db_path=tmp_rb_db,
            plan_csv=tmp_path / "plan.csv",
            plan_md=tmp_path / "plan.md",
            backup_dir=tmp_path / "backups",
        ),
        live=True,
        allow_rb_running=False,
    )
    assert res["applied"] == 0
    assert any("Rekordbox is running" in e for e in res["errors"])
    assert _sha(tmp_rb_db) == before


@pytest.mark.requirement("META-03")
def test_confirm_refused_aborts(tmp_path: Path, tmp_rb_db: Path, monkeypatch) -> None:
    import pyrekordbox.db6.database as rb_db_mod

    monkeypatch.setattr(rb_db_mod, "get_rekordbox_pid", lambda: 0)
    dedup_db = tmp_path / "phase7.sqlite"
    conn = sqlite3.connect(tmp_rb_db)
    row = conn.execute("SELECT ID, FolderPath FROM djmdContent LIMIT 1").fetchone()
    conn.close()
    if row is None:
        pytest.skip("rb fixture empty")
    _rb_id, rb_path = row
    _seed_cluster(dedup_db, canonical="/canon.mp3", alias=rb_path)

    before = _sha(tmp_rb_db)
    res = apply_mod.run_apply(
        apply_paths=apply_mod.DedupApplyPaths(
            dedup_db_path=dedup_db,
            rb_db_path=tmp_rb_db,
            plan_csv=tmp_path / "plan.csv",
            plan_md=tmp_path / "plan.md",
            backup_dir=tmp_path / "backups",
        ),
        live=True,
        allow_rb_running=True,
        confirm_fn=lambda: False,
    )
    assert res["applied"] == 0
    assert any("Confirmation" in e for e in res["errors"])
    assert _sha(tmp_rb_db) == before


@pytest.mark.requirement("META-03")
def test_reversal_script_generated(tmp_path: Path, tmp_rb_db: Path, monkeypatch) -> None:
    import pyrekordbox.db6.database as rb_db_mod

    monkeypatch.setattr(rb_db_mod, "get_rekordbox_pid", lambda: 0)
    dedup_db = tmp_path / "phase7.sqlite"
    conn = sqlite3.connect(tmp_rb_db)
    row = conn.execute("SELECT ID, FolderPath FROM djmdContent LIMIT 1").fetchone()
    conn.close()
    if row is None:
        pytest.skip("rb fixture empty")
    _rb_id, rb_path = row
    _seed_cluster(dedup_db, canonical="/canon.mp3", alias=rb_path)

    backup_dir = tmp_path / "backups"
    res = apply_mod.run_apply(
        apply_paths=apply_mod.DedupApplyPaths(
            dedup_db_path=dedup_db,
            rb_db_path=tmp_rb_db,
            plan_csv=tmp_path / "plan.csv",
            plan_md=tmp_path / "plan.md",
            backup_dir=backup_dir,
        ),
        live=True,
        allow_rb_running=True,
        confirm_fn=lambda: True,
    )
    reversal = Path(res["reversal"])
    assert reversal.exists()
    assert "cp -v" in reversal.read_text()
    assert str(tmp_rb_db) in reversal.read_text()


@pytest.mark.requirement("META-03")
def test_cli_live_requires_i_understand(tmp_path: Path, tmp_rb_db: Path, capsys) -> None:
    dedup_db = tmp_path / "phase7.sqlite"
    _seed_cluster(dedup_db, canonical="/a.mp3", alias="/b.mp3")
    rc = apply_mod.main(
        [
            "--db",
            str(dedup_db),
            "--rb-db",
            str(tmp_rb_db),
            "--plan-csv",
            str(tmp_path / "plan.csv"),
            "--plan-md",
            str(tmp_path / "plan.md"),
            "--live",
        ]
    )
    assert rc == 2
    assert "i-understand-the-risks" in capsys.readouterr().err


@pytest.mark.requirement("META-03")
def test_cli_dry_run_smoke(tmp_path: Path, tmp_rb_db: Path, capsys) -> None:
    dedup_db = tmp_path / "phase7.sqlite"
    _seed_cluster(dedup_db, canonical="/a.mp3", alias="/b.mp3")
    rc = apply_mod.main(
        [
            "--db",
            str(dedup_db),
            "--rb-db",
            str(tmp_rb_db),
            "--plan-csv",
            str(tmp_path / "plan.csv"),
            "--plan-md",
            str(tmp_path / "plan.md"),
        ]
    )
    assert rc == 0
    assert "dry_run=True" in capsys.readouterr().out


@pytest.mark.requirement("META-03")
def test_reversal_script_written_before_write(tmp_path: Path, tmp_rb_db: Path, monkeypatch) -> None:
    """P0 regression (adversarial #3, HIGH): the reversal script MUST
    exist on disk BEFORE ``_apply_rewrites_live`` runs. Pre-fix the
    script was only emitted after verify, so a crash mid-write left
    the backup without a recovery path.
    """
    import pyrekordbox.db6.database as rb_db_mod

    monkeypatch.setattr(rb_db_mod, "get_rekordbox_pid", lambda: 0)

    dedup_db = tmp_path / "phase7.sqlite"
    conn = sqlite3.connect(tmp_rb_db)
    row = conn.execute("SELECT ID, FolderPath FROM djmdContent LIMIT 1").fetchone()
    conn.close()
    if row is None:
        pytest.skip("rb fixture empty")
    _rb_id, rb_path = row
    _seed_cluster(dedup_db, canonical="/canon.mp3", alias=rb_path)

    backup_dir = tmp_path / "backups"

    # Snapshot the reversal scripts that exist just before the write
    # runs. We intercept ``_apply_rewrites_live`` and raise from inside
    # it -- at that moment, the reversal script MUST already be on disk.
    reversal_snapshot: dict[str, list[Path]] = {"seen_at_write_time": []}

    original_apply = apply_mod._apply_rewrites_live

    def _exploding_apply(*args, **kwargs):
        # Capture every reversal-script filename visible to the
        # operator at the instant the live write begins. This is what
        # the adversarial review requires: a crash at this point must
        # leave a reversal path behind.
        reversal_snapshot["seen_at_write_time"] = sorted(backup_dir.glob("reverse-dedup-*.sh"))
        raise RuntimeError("simulated mid-write crash")

    monkeypatch.setattr(apply_mod, "_apply_rewrites_live", _exploding_apply)

    with pytest.raises(RuntimeError, match="simulated mid-write crash"):
        apply_mod.run_apply(
            apply_paths=apply_mod.DedupApplyPaths(
                dedup_db_path=dedup_db,
                rb_db_path=tmp_rb_db,
                plan_csv=tmp_path / "plan.csv",
                plan_md=tmp_path / "plan.md",
                backup_dir=backup_dir,
            ),
            live=True,
            allow_rb_running=True,
            confirm_fn=lambda: True,
        )

    # Rail 6 hardening: at the moment the write began, a reversal
    # script was already on disk. The post-crash filesystem therefore
    # gives the operator a recovery path.
    scripts_at_crash = reversal_snapshot["seen_at_write_time"]
    assert len(scripts_at_crash) == 1, f"expected reversal script to exist BEFORE write; found {scripts_at_crash}"
    script = scripts_at_crash[0]
    body = script.read_text()
    assert "cp -v" in body
    assert str(tmp_rb_db) in body

    # Also survives the crash (sanity check: file is still there after).
    after_crash = sorted(backup_dir.glob("reverse-dedup-*.sh"))
    assert after_crash == scripts_at_crash

    # Keep the unused original binding silenced; we intentionally did
    # not call it (the monkeypatch replaces it for the duration).
    del original_apply


CANON_SID = "merge-canon"
ALIAS_SID = "merge-alias"
OTHER_SID = "merge-other"


def _seed_opendj_state(path: Path) -> None:
    from apps.shared.state import db as state_db_mod
    from apps.shared.state.events import FakeEventBus
    from apps.shared.state.writer import StateWriter, compute_playlist_id

    conn = state_db_mod.open_rw(path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        for sid, title in (
            (CANON_SID, "Canon"),
            (ALIAS_SID, "Alias"),
            (OTHER_SID, "Other"),
        ):
            writer.upsert_track(
                stable_id=sid,
                stable_id_tier="inferred",
                title=title,
                artists=["Test"],
                album=None,
                isrc=None,
                duration_ms=180_000,
                file_path=f"/music/{sid}.flac",
            )
        pl_a = compute_playlist_id("test", "pla")
        pl_b = compute_playlist_id("test", "plb")
        writer.insert_playlist(playlist_id=pl_a, name="Pl-A", vendor="test", vendor_pl_id="pla")
        writer.insert_playlist(playlist_id=pl_b, name="Pl-B", vendor="test", vendor_pl_id="plb")
        writer.set_playlist_memberships(pl_a, [ALIAS_SID, OTHER_SID, ALIAS_SID])
        writer.set_playlist_memberships(pl_b, [ALIAS_SID])
    finally:
        writer.close()
        conn.close()


def _run_opendj_merge(path: Path) -> set[str]:
    from apps.dedup import schema as dedup_schema
    from apps.shared.state.events import FakeEventBus
    from apps.webui.server.dedup_decisions import DecisionStore
    from apps.webui.server.dedup_review_ops import cluster_key, prepare_merge_apply
    from apps.webui.server.playlist_store import PlaylistStore
    from apps.webui.server.sqlite_backend import SqliteBackend

    dedup_db = path / "dedup.sqlite"
    dedup_schema.ensure_schema(dedup_db).close()
    conn = sqlite3.connect(dedup_db)
    try:
        conn.execute(
            "INSERT INTO duplicate_clusters "
            "(cluster_id, canonical_stable_id, canonical_path, rationale) VALUES (?, ?, ?, ?)",
            (1, CANON_SID, f"/music/{CANON_SID}.flac", "test"),
        )
        conn.execute(
            "INSERT INTO track_aliases "
            "(alias_stable_id, alias_path, cluster_id, canonical_stable_id, similarity) "
            "VALUES (?, ?, ?, ?, ?)",
            (ALIAS_SID, f"/music/{ALIAS_SID}.flac", 1, CANON_SID, 0.99),
        )
        conn.commit()
    finally:
        conn.close()

    state_path = path / "state.db"
    _seed_opendj_state(state_path)
    backend = SqliteBackend(state_path)
    with PlaylistStore(state_path, bus=FakeEventBus()) as store:
        snap = DecisionStore(schema_version=2, decisions={}, applies={})
        member_ids = [CANON_SID, ALIAS_SID]
        current_cluster_key = cluster_key(member_ids)
        record, _apply_row, _journal = prepare_merge_apply(
            snap=snap,
            current_revision='"empty"',
            current_cluster_key=current_cluster_key,
            cluster_id=1,
            survivor=CANON_SID,
            member_ids=member_ids,
            backend=backend,
            store=store,
        )
        assert record.survivor == CANON_SID
        conn = sqlite3.connect(state_path)
        try:
            rows = conn.execute(
                "SELECT stable_id FROM playlist_memberships WHERE deleted_at IS NULL ORDER BY playlist_id, position"
            ).fetchall()
        finally:
            conn.close()
        return {str(row[0]) for row in rows}


@pytest.mark.requirement("LIBM-14083")
def test_losing_duplicate_belongs_to_multiple_playlists(tmp_path: Path) -> None:
    """[if] a losing duplicate belongs to multiple playlists [then] both list the alias, [else stop]."""
    state_path = tmp_path / "state.db"
    _seed_opendj_state(state_path)
    conn = sqlite3.connect(state_path)
    try:
        counts = conn.execute(
            "SELECT COUNT(DISTINCT playlist_id) FROM playlist_memberships WHERE deleted_at IS NULL AND stable_id = ?",
            (ALIAS_SID,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert counts == 2


@pytest.mark.requirement("LIBM-14083")
def test_successful_merge_leaves_no_orphan_memberships(tmp_path: Path) -> None:
    """[if] the duplicate merge succeeds [then] no membership names the alias, [else stop]."""
    stable_ids = _run_opendj_merge(tmp_path)
    assert ALIAS_SID not in stable_ids
    apply_mod.verify_opendj_merge_membership_integrity(
        tmp_path / "state.db",
        removed_stable_ids=frozenset({ALIAS_SID}),
    )


@pytest.mark.requirement("LIBM-14083")
def test_membership_referencing_removed_stable_id_fails_integrity(tmp_path: Path) -> None:
    """[if] a membership references the removed stable id after merge [then] verify fails, [else stop]."""
    state_path = tmp_path / "state.db"
    _seed_opendj_state(state_path)
    with pytest.raises(apply_mod.MergeMembershipIntegrityError, match=ALIAS_SID):
        apply_mod.verify_opendj_merge_membership_integrity(
            state_path,
            removed_stable_ids=frozenset({ALIAS_SID}),
        )


@pytest.mark.requirement("LIBM-14083")
def test_broken_rewrite_leaves_alias_in_membership(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] merge rewrite is broken [then] integrity verify rejects the alias id, [else stop]."""
    import apps.webui.server.dedup_review_ops as review_ops

    def _broken(items, alias_ids, survivor):
        del alias_ids, survivor
        return list(items)

    monkeypatch.setattr(review_ops, "rewrite_items", _broken)
    with pytest.raises(apply_mod.MergeMembershipIntegrityError, match=ALIAS_SID):
        _run_opendj_merge(tmp_path)
