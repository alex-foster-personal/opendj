"""Exercise the real guidance cache without its former database-layer dependency."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_PROBE = r"""
import importlib
import importlib.abc
import sqlite3
import sys
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import FrameType


class DatabaseImportForbidden(importlib.abc.MetaPathFinder):
    def __init__(self) -> None:
        self.attempts: list[str] = []

    def find_spec(
        self, fullname: str, path: object = None, target: object = None
    ) -> ModuleSpec | None:
        if fullname == "apps.database" or fullname.startswith("apps.database."):
            self.attempts.append(fullname)
            raise AssertionError(f"Forbidden database import: {fullname}")
        return None


assert not any(
    name == "apps.database" or name.startswith("apps.database.")
    for name in sys.modules
)
blocker = DatabaseImportForbidden()
sys.meta_path.insert(0, blocker)
try:
    importlib.import_module("apps.database")
except AssertionError as exc:
    assert str(exc) == "Forbidden database import: apps.database"
else:
    raise AssertionError("The negative control did not block apps.database")
assert blocker.attempts == ["apps.database"]
blocker.attempts.clear()

from apps.shared.agents_md import generator
from apps.shared.state import schema_markers
from apps.shared.state.agents_md_cache import regenerate_agents_md_cached

state_dir = Path(sys.argv[1])
db_path = state_dir / "state.db"
owned_tables = frozenset({"tracks", "schema_meta_markers"})
conn = sqlite3.connect(db_path, isolation_level=None)
try:
    # Synthesized, disposable schema using real curated column descriptions.
    conn.execute("CREATE TABLE tracks (stable_id TEXT PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE schema_meta_markers (marker TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    marker = generator.agents_md_cache_marker(
        sqlite_schema_version=conn.execute("PRAGMA schema_version").fetchone()[0],
        schema_fingerprint=generator.schema_fingerprint(conn),
        owned_tables=owned_tables,
        generator_version=generator.GENERATOR_VERSION,
    )
    expected = generator.render(generator.introspect(conn, owned_tables=owned_tables))
    expected += "\n" + generator.agents_md_cache_line(marker) + "\n"

    assert regenerate_agents_md_cached(conn, state_dir, owned_tables=owned_tables) is True
    sidecar = state_dir / "AGENTS.md"
    assert sidecar.read_text(encoding="utf-8") == expected
    assert "## `tracks`" in expected
    assert "## `schema_meta_markers`" in expected
    assert schema_markers.has_marker(conn, marker)
    before_bytes = sidecar.read_bytes()
    before_rows = conn.execute("SELECT marker, applied_at FROM schema_meta_markers").fetchall()
    assert len(before_rows) == 1
    assert before_rows[0][0] == marker
    assert before_rows[0][1]
    persisted = sqlite3.connect(db_path)
    try:
        assert persisted.execute(
            "SELECT marker, applied_at FROM schema_meta_markers"
        ).fetchall() == before_rows
    finally:
        persisted.close()

    watched = {
        function.__code__
        for function in (generator.introspect, generator.render, generator.write_agents_md)
    }
    calls: list[str] = []

    def observe_generator_calls(frame: FrameType, event: str, arg: object) -> None:
        if event == "call" and frame.f_code in watched:
            calls.append(frame.f_code.co_name)

    previous_profiler = sys.getprofile()
    sys.setprofile(observe_generator_calls)
    try:
        assert regenerate_agents_md_cached(conn, state_dir, owned_tables=owned_tables) is False
    finally:
        sys.setprofile(previous_profiler)
    assert calls == [], calls
    assert sidecar.read_bytes() == before_bytes
    assert conn.execute(
        "SELECT marker, applied_at FROM schema_meta_markers"
    ).fetchall() == before_rows

    sidecar.unlink()
    assert regenerate_agents_md_cached(conn, state_dir, owned_tables=owned_tables) is True
    assert sidecar.read_bytes() == before_bytes
    assert conn.execute(
        "SELECT marker, applied_at FROM schema_meta_markers"
    ).fetchall() == before_rows
finally:
    conn.close()

assert blocker.attempts == [], blocker.attempts
assert not any(
    name == "apps.database" or name.startswith("apps.database.")
    for name in sys.modules
)
"""


def test_agents_md_cache_generates_and_reuses_without_database(tmp_path: Path) -> None:
    """If database imports are forbidden, guidance generates, caches, and recovers."""
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, (
        f"Cache probe exited {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
