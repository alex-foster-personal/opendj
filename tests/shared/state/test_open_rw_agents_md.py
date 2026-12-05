"""open_rw post-migration AGENTS.md hook -- real sqlite, no mocks."""
from __future__ import annotations

import errno
import logging
import os
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

from apps.database import regenerate_agents_md_if_writable
from apps.shared.agents_md import generator as agents_md_generator
from apps.database.generate_agents_md import (
    GENERATOR_VERSION,
    ForeignAgentsMdError,
    MissingColumnDocsError,
    agents_md_cache_line,
    agents_md_cache_marker,
    schema_fingerprint,
    write_agents_md,
)
from apps.shared.state import schema as state_schema
from apps.shared.state import schema_markers, sync_stamp
from apps.shared.state.agents_md_cache import regenerate_agents_md_cached
from apps.shared.state.db import open_dry_run, open_rw

_AGENTS_HEADER = "# state.db -- generated table reference"


def test_open_rw_writes_agents_md_with_real_table_heading(tmp_path: Path) -> None:
    """if open_rw migrates a fresh DB then AGENTS.md is written with real headings - broken"""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path)
    conn.close()

    agents_md = tmp_path / "AGENTS.md"
    assert agents_md.is_file()
    text = agents_md.read_text(encoding="utf-8")
    assert _AGENTS_HEADER in text
    assert "## `tracks`" in text


def test_open_rw_without_schema_does_not_write_agents_md(tmp_path: Path) -> None:
    """if open_rw is called with apply_schema=False then AGENTS.md is not written - broken"""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path, apply_schema=False)
    try:
        pass
    finally:
        conn.close()

    assert not (tmp_path / "AGENTS.md").exists()


def test_regenerate_skips_when_state_dir_unwritable(tmp_path: Path) -> None:
    """if state_dir is unwritable then regenerate skips and writes nothing - broken"""
    # WAL pragmas need a writable parent, so this skip is tested on the hook
    # itself with an already-open connection. Reopening via open_rw is the
    # next test: sqlite fails at PRAGMA, before the hook runs.
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "state.db"

    conn = open_rw(db_path)
    try:
        agents_md = state_dir / "AGENTS.md"
        if agents_md.exists():
            agents_md.unlink()

        original_mode = state_dir.stat().st_mode
        state_dir.chmod(0o555)
        try:
            if os.access(state_dir, os.W_OK):
                pytest.skip("chmod did not make state_dir unwritable: permission bits do not bind root: run this test as a normal user")
            assert regenerate_agents_md_if_writable(conn, state_dir) is False
            assert not agents_md.exists()
        finally:
            state_dir.chmod(original_mode)
    finally:
        conn.close()


def test_open_rw_raises_when_state_dir_unwritable(tmp_path: Path) -> None:
    """if state_dir is unwritable then open_rw fails at sqlite pragmas - broken"""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "state.db"

    conn = open_rw(db_path)
    conn.close()

    original_mode = state_dir.stat().st_mode
    state_dir.chmod(0o555)
    try:
        if os.access(state_dir, os.W_OK):
            pytest.skip("chmod did not make state_dir unwritable: permission bits do not bind root: run this test as a normal user")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            open_rw(db_path)
    finally:
        state_dir.chmod(original_mode)


def test_regenerate_raises_on_undocumented_table(tmp_path: Path) -> None:
    """if an undocumented table exists then regenerate_agents_md_if_writable raises - broken"""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path)
    try:
        conn.execute("CREATE TABLE undocumented_xyz (id INTEGER PRIMARY KEY)")
        with pytest.raises(MissingColumnDocsError):
            regenerate_agents_md_if_writable(conn, tmp_path)
    finally:
        conn.close()


@pytest.mark.requirement("LIBM-13766")
def test_open_rw_opens_a_db_a_newer_build_added_a_column_to(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a column a newer build added stops open_rw or rewrites AGENTS.md [then] fail, [else stop]."""
    # Thu 12 Nov 2026: a newer build added playlist_memberships.edit_id, and
    # the older build then refused to start. The drift guard is for developers.
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    sidecar = tmp_path / "AGENTS.md"
    before = sidecar.read_bytes()
    conn = sqlite3.connect(db_path)
    conn.execute("ALTER TABLE playlist_memberships ADD COLUMN edit_id_from_a_newer_build TEXT")
    conn.close()

    with caplog.at_level(logging.WARNING, logger="apps.shared.state.agents_md_cache"):
        reopened = open_rw(db_path)
    try:
        reopened.execute("SELECT edit_id_from_a_newer_build FROM playlist_memberships").fetchall()
        warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1, warnings
        assert "playlist_memberships.edit_id_from_a_newer_build" in warnings[0]
        assert sidecar.read_bytes() == before, "the existing AGENTS.md is left as is"

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="apps.shared.state.agents_md_cache"):
            open_rw(db_path).close()
        assert not caplog.records, "a later open on the same schema neither re-runs nor re-warns"

        # The generator's own strict path still raises: drift is caught in CI.
        with pytest.raises(MissingColumnDocsError) as excinfo:
            write_agents_md(reopened, tmp_path / "strict" / "AGENTS.md")
        assert "playlist_memberships.edit_id_from_a_newer_build" in str(excinfo.value)
    finally:
        reopened.close()


def test_open_rw_tolerates_reverted_v25_playlist_columns(tmp_path: Path) -> None:
    """if a DB migrated by #7886's reverted v25 build is reopened then it opens and the columns are documented - broken"""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path)
    live = {row[1] for row in conn.execute("PRAGMA table_info(playlists)")}
    if "parent_id" not in live:
        conn.execute("ALTER TABLE playlists ADD COLUMN parent_id TEXT")
    if "kind" not in live:
        conn.execute(
            "ALTER TABLE playlists ADD COLUMN kind TEXT NOT NULL DEFAULT 'playlist' "
            "CHECK (kind IN ('folder', 'playlist', 'set'))"
        )
    if "stage" not in live:
        conn.execute(
            "ALTER TABLE playlists ADD COLUMN stage TEXT "
            "CHECK (stage IN ('inbox', 'sorting', 'ready', 'archive'))"
        )
    if "set_status" not in live:
        conn.execute(
            "ALTER TABLE playlists ADD COLUMN set_status TEXT "
            "CHECK (set_status IN ('draft', 'ready', 'performed', 'background'))"
        )
    if "sort_index" not in live:
        conn.execute("ALTER TABLE playlists ADD COLUMN sort_index INTEGER")
    conn.close()

    reopened = open_rw(db_path)  # must not raise MissingColumnDocsError
    try:
        live = {
            row[1]
            for row in reopened.execute("PRAGMA table_info(playlists)")
        }
        assert live >= {
            "parent_id",
            "kind",
            "stage",
            "set_status",
            "sort_index",
        }
    finally:
        reopened.close()

    text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    playlists_start = text.index("## `playlists`")
    playlists_block = text[playlists_start:]
    next_heading = playlists_block.find("\n## `", 1)
    if next_heading != -1:
        playlists_block = playlists_block[:next_heading]
    for column in ("parent_id", "kind", "stage", "set_status", "sort_index"):
        assert column in playlists_block


def test_open_rw_omits_legacy_leftover_tables_and_still_opens(tmp_path: Path) -> None:
    """if leftover lyric_*_legacy tables exist then open_rw still writes AGENTS.md - broken"""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path)
    conn.execute(
        "CREATE TABLE lyric_verdict_legacy (stable_id TEXT PRIMARY KEY)"
    )
    conn.execute(
        "CREATE TABLE lyric_word_legacy ("
        "stable_id TEXT NOT NULL, idx INTEGER NOT NULL, PRIMARY KEY (stable_id, idx))"
    )
    conn.close()

    reopened = open_rw(db_path)
    try:
        live = {
            row[0]
            for row in reopened.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "lyric_verdict_legacy" in live
        assert "lyric_word_legacy" in live
    finally:
        reopened.close()

    text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert _AGENTS_HEADER in text
    assert "## `tracks`" in text
    assert "lyric_verdict_legacy" not in text
    assert "lyric_word_legacy" not in text


def test_open_rw_refuses_to_overwrite_foreign_agents_md(tmp_path: Path) -> None:
    """if parent AGENTS.md is not a generated sidecar then open_rw does not clobber it - broken"""
    db_path = tmp_path / "state.db"
    agents_md = tmp_path / "AGENTS.md"
    handwritten = "# apps/database\n\nhand-authored -- do not destroy\n"
    agents_md.write_text(handwritten, encoding="utf-8")

    with pytest.raises(ForeignAgentsMdError, match="not a generated"):
        open_rw(db_path)

    assert agents_md.read_text(encoding="utf-8") == handwritten


def test_open_rw_replaces_generated_agents_md_sidecar(tmp_path: Path) -> None:
    """if parent AGENTS.md already has the generated header then open_rw rewrites it - broken"""
    db_path = tmp_path / "state.db"
    agents_md = tmp_path / "AGENTS.md"
    stale = _AGENTS_HEADER + "\n\nGENERATED FILE. stale sidecar\n"
    agents_md.write_text(stale, encoding="utf-8")

    conn = open_rw(db_path)
    conn.close()

    text = agents_md.read_text(encoding="utf-8")
    assert text.startswith(_AGENTS_HEADER)
    assert "stale sidecar" not in text
    assert "## `tracks`" in text


@pytest.mark.requirement("LIBM-12644")
def test_open_rw_keeps_foreign_authority_tables_in_agents_md(tmp_path: Path) -> None:
    """[if] sqlite schema changes between opens [then] open_rw regenerates AGENTS.md, [else stop]."""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path)
    conn.execute(
        "CREATE TABLE launcher_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    conn.close()

    reopened = open_rw(db_path)
    reopened.close()

    text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "## `tracks`" in text
    assert "## `launcher_meta`" in text
    assert "## `schema_meta`" in text


def test_open_dry_run_does_not_create_agents_md(tmp_path: Path) -> None:
    """if open_dry_run runs on a DB without AGENTS.md then it does not create one - broken"""
    db_path = tmp_path / "state.db"
    raw = sqlite3.connect(str(db_path))
    try:
        state_schema.apply_migrations(raw)
        sync_stamp.backfill_local_machine_id(raw)
    finally:
        raw.close()
    assert not (tmp_path / "AGENTS.md").exists()

    dry = open_dry_run(db_path)
    try:
        pass
    finally:
        dry.close()

    assert not (tmp_path / "AGENTS.md").exists()


def _marker_for(conn: sqlite3.Connection, owned_tables: frozenset[str], version: int) -> str:
    return agents_md_cache_marker(
        sqlite_schema_version=conn.execute("PRAGMA schema_version").fetchone()[0],
        schema_fingerprint=schema_fingerprint(conn),
        owned_tables=owned_tables,
        generator_version=version,
    )


def _marker_for_db(db_path: Path) -> str:
    conn = sqlite3.connect(db_path)
    try:
        return _marker_for(conn, state_schema.ALL_KNOWN_TABLES, GENERATOR_VERSION)
    finally:
        conn.close()


def _delete_all_markers(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(f"DELETE FROM {schema_markers.MARKER_TABLE}")
        conn.commit()
    finally:
        conn.close()


def _record_oserror_capture(captured: list[OSError], exc: BaseException) -> None:
    assert isinstance(exc, OSError)
    captured.append(exc)


def _patch_deny_agents_md_path_open(monkeypatch: pytest.MonkeyPatch) -> None:
    real_open = Path.open

    def deny_agents_md_open(self: Path, *args: Any, **kwargs: Any):
        if self.name == "AGENTS.md":
            raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_agents_md_open)


def test_agents_md_cache_marker_changes_with_each_real_input(tmp_path: Path) -> None:
    """if schema version, fingerprint, tables or generator differ, the marker differs - broken"""
    tracks_only = frozenset({"tracks"})
    tracks_and_playlists = frozenset({"tracks", "playlists"})

    def marker(
        schema: int, tables: frozenset[str], version: int, fingerprint: str = "aaaa"
    ) -> str:
        return agents_md_cache_marker(
            sqlite_schema_version=schema,
            schema_fingerprint=fingerprint,
            owned_tables=tables,
            generator_version=version,
        )

    base = marker(19, tracks_only, GENERATOR_VERSION)
    assert base == marker(19, tracks_only, GENERATOR_VERSION)
    assert base != marker(20, tracks_only, GENERATOR_VERSION)
    assert base != marker(19, tracks_only, GENERATOR_VERSION, fingerprint="bbbb")
    assert base != marker(19, tracks_and_playlists, GENERATOR_VERSION)
    assert base != marker(19, tracks_only, GENERATOR_VERSION + 1)


def test_open_rw_tolerates_permission_error_reading_agents_md_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """if the AGENTS.md sidecar cannot be read then open_rw still opens and regenerates - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    agents_md = tmp_path / "AGENTS.md"
    before_ino = agents_md.stat().st_ino
    sidecar_reads = 0

    def deny_sidecar_read(path: Path, marker: str) -> bool:
        nonlocal sidecar_reads
        sidecar_reads += 1
        raise PermissionError(13, "Permission denied", str(path))

    # regenerate_agents_md_cached imports sidecar_carries_cache_line inside the
    # function body, so the name is resolved from the shared generator on each
    # call and this patch is live.
    monkeypatch.setattr(
        "apps.shared.agents_md.generator.sidecar_carries_cache_line",
        deny_sidecar_read,
    )

    conn = open_rw(db_path)
    try:
        conn.execute("SELECT 1").fetchone()
    finally:
        conn.close()

    assert sidecar_reads == 1
    # write_agents_md uses os.replace; a regeneration always changes the inode.
    assert agents_md.stat().st_ino != before_ino


@pytest.mark.skipif(
    not hasattr(os, "geteuid"),
    reason="chmod 000 sidecar test requires POSIX geteuid (unavailable on Windows)",
)
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores chmod 000 mode bits",
)
def test_open_rw_tolerates_chmod_zero_agents_md_sidecar(tmp_path: Path) -> None:
    """if AGENTS.md is unreadable then open_rw still opens without raising - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    agents_md = tmp_path / "AGENTS.md"
    agents_md.chmod(0)
    try:
        conn = open_rw(db_path)
        try:
            assert conn.execute("SELECT 1").fetchone() == (1,)
        finally:
            conn.close()
    finally:
        agents_md.chmod(0o644)


@pytest.mark.parametrize("marker_present", [True, False], ids=["marker-present", "marker-absent"])
def test_open_rw_tolerates_agents_md_path_open_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_present: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """if Path.open on AGENTS.md is denied then open_rw still opens with a warning - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    if not marker_present:
        _delete_all_markers(db_path)
    _patch_deny_agents_md_path_open(monkeypatch)

    with caplog.at_level(logging.WARNING, logger="apps.shared.state.agents_md_cache"):
        conn = open_rw(db_path)
        try:
            assert conn.execute("SELECT 1").fetchone() == (1,)
        finally:
            conn.close()

    assert any("AGENTS.md" in record.message for record in caplog.records)


@pytest.mark.parametrize("marker_present", [True, False], ids=["marker-present", "marker-absent"])
def test_open_rw_tolerates_oserror_on_agents_md_replace_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker_present: bool
) -> None:
    """if os.replace onto AGENTS.md hits PermissionError then open_rw opens - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    if marker_present:
        monkeypatch.setattr(
            "apps.shared.agents_md.generator.sidecar_carries_cache_line",
            lambda path, marker: False,
        )
    else:
        _delete_all_markers(db_path)

    real_replace = os.replace

    def fail_agents_md_replace(src: str | bytes, dst: str | bytes) -> None:
        if Path(os.fsdecode(dst)).name == "AGENTS.md":
            raise PermissionError(13, "Permission denied", os.fsdecode(dst))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_agents_md_replace)

    conn = open_rw(db_path)
    try:
        assert conn.execute("SELECT 1").fetchone() == (1,)
    finally:
        conn.close()

    assert list(tmp_path.glob(".AGENTS.md.*.tmp")) == []


@pytest.mark.parametrize("marker_present", [True, False], ids=["marker-present", "marker-absent"])
def test_open_rw_survives_enospc_on_agents_md_temp_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_present: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """if temp write for AGENTS.md hits ENOSPC then open_rw opens and logs error - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    marker = _marker_for_db(db_path)
    if marker_present:
        monkeypatch.setattr(
            "apps.shared.agents_md.generator.sidecar_carries_cache_line",
            lambda path, marker: False,
        )
    else:
        _delete_all_markers(db_path)

    captured: list[OSError] = []
    monkeypatch.setattr(
        "apps.shared.state.agents_md_cache._capture_sidecar_write_failure",
        lambda exc: _record_oserror_capture(captured, exc),
    )

    real_write_text = Path.write_text

    def fail_temp_write(self: Path, data: str, *args: Any, **kwargs: Any):
        if self.name.startswith(".AGENTS.md.") and self.name.endswith(".tmp"):
            raise OSError(errno.ENOSPC, "No space left on device", str(self))
        return real_write_text(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_temp_write)

    with caplog.at_level(logging.ERROR, logger="apps.shared.state.agents_md_cache"):
        conn = open_rw(db_path)
        try:
            assert conn.execute("SELECT 1").fetchone() == (1,)
        finally:
            conn.close()

    assert list(tmp_path.glob(".AGENTS.md.*.tmp")) == []
    assert any("persistence failed" in record.message for record in caplog.records)
    assert len(captured) == 1
    assert captured[0].errno == errno.ENOSPC

    check = sqlite3.connect(db_path)
    try:
        assert schema_markers.has_marker(check, marker) is marker_present
    finally:
        check.close()


@pytest.mark.parametrize("marker_present", [True, False], ids=["marker-present", "marker-absent"])
def test_open_rw_survives_eio_on_agents_md_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_present: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """if os.replace onto AGENTS.md raises EIO then open_rw opens and logs error - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    marker = _marker_for_db(db_path)
    if marker_present:
        monkeypatch.setattr(
            "apps.shared.agents_md.generator.sidecar_carries_cache_line",
            lambda path, marker: False,
        )
    else:
        _delete_all_markers(db_path)

    captured: list[OSError] = []
    monkeypatch.setattr(
        "apps.shared.state.agents_md_cache._capture_sidecar_write_failure",
        lambda exc: _record_oserror_capture(captured, exc),
    )

    real_replace = os.replace

    def fail_agents_md_replace(src: str | bytes, dst: str | bytes) -> None:
        if Path(os.fsdecode(dst)).name == "AGENTS.md":
            raise OSError(errno.EIO, "I/O error", os.fsdecode(dst))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_agents_md_replace)

    with caplog.at_level(logging.ERROR, logger="apps.shared.state.agents_md_cache"):
        conn = open_rw(db_path)
        try:
            assert conn.execute("SELECT 1").fetchone() == (1,)
        finally:
            conn.close()

    assert list(tmp_path.glob(".AGENTS.md.*.tmp")) == []
    assert any("persistence failed" in record.message for record in caplog.records)
    assert len(captured) == 1
    assert captured[0].errno == errno.EIO

    check = sqlite3.connect(db_path)
    try:
        assert schema_markers.has_marker(check, marker) is marker_present
    finally:
        check.close()


@pytest.mark.requirement("LIBM-12644")
def test_open_rw_reopen_on_unchanged_schema_skips_regeneration(tmp_path: Path) -> None:
    """[if] open_rw reruns on unchanged schema [then] AGENTS.md is not rewritten, [else stop]."""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    agents_md = tmp_path / "AGENTS.md"
    conn = open_rw(db_path)
    try:
        marker = _marker_for(conn, state_schema.ALL_KNOWN_TABLES, GENERATOR_VERSION)
        assert schema_markers.has_marker(conn, marker)
    finally:
        conn.close()
    assert agents_md.read_text(encoding="utf-8").endswith(agents_md_cache_line(marker) + "\n")

    # write_agents_md always lands via os.replace of a fresh temp file, so a
    # regeneration ALWAYS changes the inode: an unchanged inode after reopen
    # is positive proof the write did not run.
    before = agents_md.stat().st_ino
    open_rw(db_path).close()
    assert agents_md.stat().st_ino == before


@pytest.mark.requirement("LIBM-12644")
def test_open_rw_unchanged_schema_does_not_yaml_dump_on_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] open_rw reruns on unchanged schema [then] no table YAML is rendered, [else stop]."""
    table_blocks: list[str] = []
    real_table_block = agents_md_generator._table_block

    def counting_table_block(table: agents_md_generator.TableInfo) -> str:
        table_blocks.append(table.name)
        return real_table_block(table)

    monkeypatch.setattr(agents_md_generator, "_table_block", counting_table_block)
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    assert table_blocks, "first open must regenerate AGENTS.md"
    table_blocks.clear()
    open_rw(db_path).close()
    assert table_blocks == []


def test_regenerate_reruns_when_owned_tables_input_changes(tmp_path: Path) -> None:
    """if owned_tables differs from the cached marker then regenerate writes again - broken"""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path)
    try:
        agents_md = tmp_path / "AGENTS.md"
        before = agents_md.stat().st_ino
        # Same call shape open_rw already made: the cache HIT this fix exists for.
        assert regenerate_agents_md_cached(
            conn, tmp_path, owned_tables=state_schema.ALL_KNOWN_TABLES
        ) is False
        assert agents_md.stat().st_ino == before

        # A genuinely different owned_tables set is a different real input,
        # so it must MISS: the gate does not just always skip.
        narrowed = frozenset({"tracks"})
        assert narrowed != state_schema.ALL_KNOWN_TABLES
        assert regenerate_agents_md_cached(conn, tmp_path, owned_tables=narrowed) is True
        assert agents_md.stat().st_ino != before
    finally:
        conn.close()


def test_regenerate_reruns_for_a_marker_an_older_generator_wrote(tmp_path: Path) -> None:
    """if the DB only holds an older generator's marker then regenerate writes again - broken"""
    db_path = tmp_path / "state.db"
    conn = open_rw(db_path)
    try:
        tables = state_schema.ALL_KNOWN_TABLES
        current = _marker_for(conn, tables, GENERATOR_VERSION)
        older = _marker_for(conn, tables, GENERATOR_VERSION - 1)
        # Real on-disk state of a DB last opened by the previous generator:
        # its marker row, and no row for the current one.
        conn.execute(f"DELETE FROM {schema_markers.MARKER_TABLE} WHERE marker = ?", (current,))
        schema_markers.insert_marker(conn, older)
        conn.commit()
        assert not schema_markers.has_marker(conn, current)

        assert regenerate_agents_md_cached(conn, tmp_path, owned_tables=tables) is True
        assert schema_markers.has_marker(conn, current)
    finally:
        conn.close()


def test_open_rw_regenerates_a_missing_sidecar_despite_the_db_marker(tmp_path: Path) -> None:
    """if state.db carries the marker but AGENTS.md is gone then open_rw rewrites it - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    agents_md = tmp_path / "AGENTS.md"
    agents_md.unlink()

    # The marker row is still in the DB (it travels with a restored copy).
    # This reopen also re-records an ALREADY-present marker, the exact path
    # two concurrent missing opens take: it must not abort on the key.
    open_rw(db_path).close()

    assert agents_md.is_file()
    assert _AGENTS_HEADER in agents_md.read_text(encoding="utf-8")


def test_open_rw_regenerates_a_sidecar_written_for_another_schema(tmp_path: Path) -> None:
    """if a copied state.db lands beside another DB's AGENTS.md then open_rw rewrites it - broken"""
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    open_rw(source_dir / "state.db").close()

    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()
    shutil.copy2(source_dir / "state.db", dest_dir / "state.db")
    # A real generated sidecar for a different input (one owned table),
    # carrying ITS OWN cache line, sits where the copy is restored.
    conn = sqlite3.connect(dest_dir / "state.db")
    try:
        narrowed = frozenset({"tracks"})
        foreign_marker = _marker_for(conn, narrowed, GENERATOR_VERSION)
        write_agents_md(
            conn, dest_dir / "AGENTS.md", owned_tables=narrowed, cache_marker=foreign_marker
        )
    finally:
        conn.close()
    assert "## `playlists`" not in (dest_dir / "AGENTS.md").read_text(encoding="utf-8")

    open_rw(dest_dir / "state.db").close()

    text = (dest_dir / "AGENTS.md").read_text(encoding="utf-8")
    assert "## `playlists`" in text
    assert agents_md_cache_line(foreign_marker) not in text


# One CREATE TABLE each, so both bump sqlite's schema counter by exactly one.
_LAUNCHER_META_DDL = "CREATE TABLE launcher_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
_PAIRINGS_DDL = (
    "CREATE TABLE pairings (from_stable_id TEXT NOT NULL, to_stable_id TEXT NOT NULL, "
    "direction TEXT NOT NULL, source TEXT NOT NULL, notes TEXT, confidence REAL, "
    "created_at TEXT NOT NULL, modified_at TEXT NOT NULL, "
    "PRIMARY KEY (from_stable_id, to_stable_id, direction))"
)


def _schema_counter(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("PRAGMA schema_version").fetchone()[0]
    finally:
        conn.close()


def test_open_rw_regenerates_for_a_restored_db_that_only_shares_the_schema_counter(
    tmp_path: Path,
) -> None:
    """if a restored DB has another schema at the same counter then open_rw rewrites - broken"""
    restored_dir, live_dir = tmp_path / "restored", tmp_path / "live"
    for state_dir, ddl in ((restored_dir, _PAIRINGS_DDL), (live_dir, _LAUNCHER_META_DDL)):
        state_dir.mkdir()
        open_rw(state_dir / "state.db").close()
        peer = sqlite3.connect(state_dir / "state.db", isolation_level=None)
        peer.execute(ddl)
        peer.close()
        # The reopen misses on the new schema, regenerates, records its marker.
        open_rw(state_dir / "state.db").close()
    # Precondition, not decoration: the two schemas differ while sqlite's
    # counter agrees, which is the collision a counter-only key cannot see.
    assert _schema_counter(restored_dir / "state.db") == _schema_counter(live_dir / "state.db")
    live_md = live_dir / "AGENTS.md"
    assert "## `launcher_meta`" in live_md.read_text(encoding="utf-8")
    assert "## `pairings`" not in live_md.read_text(encoding="utf-8")

    shutil.copy2(restored_dir / "state.db", live_dir / "state.db")
    open_rw(live_dir / "state.db").close()

    text = live_md.read_text(encoding="utf-8")
    assert "## `pairings`" in text
    assert "## `launcher_meta`" not in text


def test_insert_marker_if_absent_keeps_one_row_where_insert_marker_aborts(tmp_path: Path) -> None:
    """if two opens record the same cache marker then neither aborts - broken"""
    conn = open_rw(tmp_path / "state.db")
    try:
        schema_markers.insert_marker_if_absent(conn, "cache-probe")
        schema_markers.insert_marker_if_absent(conn, "cache-probe")
        count = conn.execute(
            f"SELECT COUNT(*) FROM {schema_markers.MARKER_TABLE} WHERE marker = ?",
            ("cache-probe",),
        ).fetchone()[0]
        assert count == 1
        # Control: the table really enforces the key, so the idempotent
        # insert is what kept this quiet, not a missing constraint.
        with pytest.raises(sqlite3.IntegrityError):
            schema_markers.insert_marker(conn, "cache-probe")
    finally:
        conn.close()


def test_open_rw_never_waits_on_a_peer_writer_to_record_the_cache_marker(
    tmp_path: Path,
) -> None:
    """if a peer holds the writer lock after a schema change then open_rw does not wait - broken"""
    db_path = tmp_path / "state.db"
    open_rw(db_path).close()
    agents_md = tmp_path / "AGENTS.md"

    # A real schema change (sqlite's schema_version moves) with no table
    # change, so the next open MISSES the cache exactly as a lazily created
    # analysis table makes a request's open miss.
    peer = sqlite3.connect(str(db_path), isolation_level=None)
    peer.execute("CREATE INDEX cache_probe_idx ON tracks(title)")
    peer.execute("DROP INDEX cache_probe_idx")
    # WAL: BEGIN IMMEDIATE takes the writer lock and still lets readers in.
    peer.execute("BEGIN IMMEDIATE")
    try:
        before = agents_md.stat().st_ino
        started = time.monotonic()
        conn = open_rw(db_path, busy_timeout_s=3.0)
        waited_s = time.monotonic() - started
        try:
            marker = _marker_for(conn, state_schema.ALL_KNOWN_TABLES, GENERATOR_VERSION)
            # The open neither blocked for the 3 s busy timeout nor raised.
            assert waited_s < 1.5, waited_s
            # The sidecar still regenerated for the new schema: the miss ran.
            assert agents_md.stat().st_ino != before
            assert agents_md.read_text(encoding="utf-8").endswith(
                agents_md_cache_line(marker) + "\n"
            )
            # The row could not be written under the peer's lock.
            assert not schema_markers.has_marker(conn, marker)
            # The zero-wait attempt did not leak: the handle keeps the
            # caller's busy timeout for its own later writes.
            assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 3000
        finally:
            conn.close()
    finally:
        peer.rollback()
        peer.close()

    # Control against the overshoot "never record": once the lock is free,
    # the next open records the marker, so the cache still converges.
    conn = open_rw(db_path)
    try:
        assert schema_markers.has_marker(conn, marker)
    finally:
        conn.close()


def test_open_dry_run_does_not_overwrite_existing_agents_md(tmp_path: Path) -> None:
    """if AGENTS.md already exists then open_dry_run leaves its bytes unchanged - broken"""
    db_path = tmp_path / "state.db"
    raw = sqlite3.connect(str(db_path))
    try:
        state_schema.apply_migrations(raw)
        sync_stamp.backfill_local_machine_id(raw)
    finally:
        raw.close()

    sentinel = b"sentinel-agents-md-must-not-change\n"
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_bytes(sentinel)

    dry = open_dry_run(db_path)
    try:
        pass
    finally:
        dry.close()

    assert agents_md.read_bytes() == sentinel
