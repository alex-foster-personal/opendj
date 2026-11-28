"""MatrixRow renderers, fixture discovery, and run_matrix error paths.

[if] pure differ matrix helpers run [then] fixture error rows match contract, [else stop].
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import sys
from pathlib import Path

import pytest

from apps.sync.usb.pioneer import differ

pytestmark = pytest.mark.requirement("CAT-06")

from .test_differ_pure_support import _env_var, _snap

# --------------------------------------------------------------------------- #
# MatrixRow + renderers
# --------------------------------------------------------------------------- #


def test_matrix_row_to_dict_exposes_all_fields() -> None:
    row = differ.MatrixRow(
        fixture="f",
        mode="identity",
        status="ok",
        verdict="structurally_identical",
        tracks=100,
        playlists=5,
        delta_content=0,
        delta_playlist=0,
        reason="ok",
    )
    d = row.to_dict()
    assert d == {
        "fixture": "f",
        "mode": "identity",
        "status": "ok",
        "verdict": "structurally_identical",
        "tracks": 100,
        "playlists": 5,
        "delta_content": 0,
        "delta_playlist": 0,
        "reason": "ok",
    }


def test_render_matrix_markdown_formats_signs_and_status() -> None:
    rows = [
        differ.MatrixRow(
            fixture="f1",
            mode="identity",
            status="ok",
            verdict="structurally_identical",
            tracks=100,
            playlists=5,
            delta_content=0,
            delta_playlist=0,
            reason="",
        ),
        differ.MatrixRow(
            fixture="f2",
            mode="overlay",
            status="ok",
            verdict="expected_overlay_delta",
            tracks=100,
            playlists=5,
            delta_content=0,
            delta_playlist=1,
            reason="added 1",
        ),
        differ.MatrixRow(
            fixture="f3",
            mode="—",
            status="skipped",
            verdict="skipped",
            tracks=None,
            playlists=None,
            delta_content=None,
            delta_playlist=None,
            reason="host unmounted",
        ),
        differ.MatrixRow(
            fixture="f4",
            mode="—",
            status="error",
            verdict="error",
            tracks=None,
            playlists=None,
            delta_content=None,
            delta_playlist=None,
            reason="boom",
        ),
    ]
    when = _dt.datetime(2026, 4, 17, 5, 0, tzinfo=_dt.UTC)
    md = differ.render_matrix_markdown(rows, now=when)
    assert "Generated: 2026-04-17T05:00:00+00:00" in md
    assert "| `f1` | identity" in md
    assert "| `f2` | overlay" in md
    assert "+1" in md  # signed delta format
    assert "⏭" in md and "host unmounted" in md
    assert "⚠️" in md and "boom" in md


def test_render_matrix_json_roundtrips() -> None:
    row = differ.MatrixRow(
        fixture="f",
        mode="identity",
        status="ok",
        verdict="structurally_identical",
        tracks=1,
        playlists=1,
        delta_content=0,
        delta_playlist=0,
        reason="",
    )
    out = json.loads(differ.render_matrix_json([row]))
    assert out == {"rows": [row.to_dict()]}


# --------------------------------------------------------------------------- #
# discover_fixtures + run_matrix error paths
# --------------------------------------------------------------------------- #


def test_discover_fixtures_picks_up_dirs_and_extern_markers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = tmp_path / "fixtures"
    fake.mkdir()
    (fake / "rb-usb-export-a").mkdir()
    (fake / "rb-usb-export-b.extern").write_text("{}")
    (fake / "other-thing").mkdir()
    # .extern-suffixed DIR must be ignored (it's not the canonical form).
    (fake / "rb-usb-export-c.extern").mkdir()

    # Reload the resolver module reference so discover_fixtures sees the stub.
    import apps.sync.usb.pioneer.fixture_resolver as resolver  # type: ignore[import-not-found]

    monkeypatch.setattr(resolver, "FIXTURES_ROOT", fake)

    names = differ.discover_fixtures("rb-usb-export*")
    # 'a' (dir) + 'b' (.extern marker) should be discovered; 'other-thing'
    # does not match; 'c.extern' is a dir so is filtered out (dir path).
    assert set(names) >= {"rb-usb-export-a", "rb-usb-export-b"}
    assert "other-thing" not in names


def test_run_matrix_returns_error_row_for_unavailable_required_fixture(
    tmp_path: Path,
) -> None:
    """A REQUIRED fixture whose host is unmounted -> an error row, not skipped.

    PR #718 review: this CLI-facing matrix used to translate any
    ``FixtureNotAvailable`` into a "skipped" row, which let
    ``_cmd_diff_matrix`` exit 0 without ever having exercised a required
    CAT-06 fixture. Only :data:`differ.OPTIONAL_FIXTURE_NAMES` may skip;
    every other name must fail closed as an "error" row instead.

    Exercised via the real, already-committed ``rb-usb-export-big.extern``
    marker and the real, documented ``MUX_FIXTURE_HOST`` override --
    :func:`differ._resolve_matrix_fixture` is called directly with
    ``optional=False`` (bypassing this name's real OPTIONAL_FIXTURE_NAMES
    classification on purpose, to exercise the required-fixture branch) so
    no resolver state or FIXTURES_ROOT needs patching (AGENTS.md's
    no-mocks rule).
    """
    with _env_var("MUX_FIXTURE_HOST", str(tmp_path / "not-mounted")):
        _root, row = differ._resolve_matrix_fixture("rb-usb-export-big", optional=False)

    assert row is not None
    assert row.status == "error"
    assert row.fixture == "rb-usb-export-big"
    assert "not mounted" in row.reason


def test_run_matrix_skips_optional_fixture_when_unavailable(
    tmp_path: Path,
) -> None:
    """The one genuinely optional fixture still skips cleanly.

    Full production path, no test-only shortcuts: ``run_matrix()``
    discovers this name from the real, already-committed
    ``rb-usb-export-big.extern`` marker under the repo's real
    ``FIXTURES_ROOT`` (left untouched), classifies it through the real
    :data:`differ.OPTIONAL_FIXTURE_NAMES`, and resolves it through the
    real, documented ``MUX_FIXTURE_HOST`` override -- no monkeypatching,
    no scratch fixtures-root layout.
    """
    with _env_var("MUX_FIXTURE_HOST", str(tmp_path / "not-mounted")):
        rows = differ.run_matrix(work_root=tmp_path / "wk", fixture_glob="rb-usb-export-big")

    assert len(rows) == 1
    assert rows[0].status == "skipped"
    assert rows[0].fixture == "rb-usb-export-big"


def test_run_matrix_returns_error_row_when_fixture_missing_on_disk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import apps.sync.usb.pioneer.fixture_resolver as resolver  # type: ignore[import-not-found]

    def _raise(_name):
        raise FileNotFoundError("bad path")

    monkeypatch.setattr(differ, "discover_fixtures", lambda *_a, **_k: ["bust"])
    monkeypatch.setattr(resolver, "fixture_path", _raise)

    rows = differ.run_matrix(work_root=tmp_path / "wk")
    assert len(rows) == 1
    assert rows[0].status == "error"
    assert rows[0].verdict == "error"


def test_verify_fixture_contract_detects_mismatch_against_real_contract(
    tmp_path: Path,
) -> None:
    """A fixture root that fails its content contract raises, for real content.

    PR #718 review: the CLI matrix bypassed contract verification
    entirely, so a stale/regenerated ``MUX_FIXTURE_HOST`` tree could
    report a clean run without ever being checked against
    ``tests/fixtures/<name>.contract.json`` -- ``_resolve_matrix_fixture``
    converts that into an "error" row via the exact same
    try/except-then-row shape already covered end-to-end by the
    required-fixture-unavailable test above.

    This test covers the part that shape wraps: real detection. It uses
    the real, already-committed ``tests/fixtures/rb-usb-export.contract.json``
    (unmodified -- canonical fixture sources are immutable) against a
    caller-supplied ``root`` directory that deliberately does not match
    it. ``root`` is ``verify_fixture_contract``'s own, already-supported
    parameter, not a monkeypatch: no ``FIXTURES_ROOT`` or resolver state
    is patched, and the real canonical ``rb-usb-export`` fixture is never
    touched (AGENTS.md's no-mocks and immutable-fixtures rules).
    """
    from apps.sync.usb.pioneer.fixture_resolver import (  # type: ignore[import-not-found]
        FixtureContractMismatch,
        verify_fixture_contract,
    )

    mismatched_root = tmp_path / "not-the-real-fixture"
    mismatched_root.mkdir()
    (mismatched_root / "unexpected.bin").write_text("wrong content", encoding="utf-8")

    with pytest.raises(FixtureContractMismatch):
        verify_fixture_contract("rb-usb-export", mismatched_root)


def test_run_matrix_flags_missing_pioneer_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A root that has no ``PIONEER/`` subdir → error row."""
    import apps.sync.usb.pioneer.fixture_resolver as resolver  # type: ignore[import-not-found]

    root = tmp_path / "f"
    root.mkdir()
    monkeypatch.setattr(differ, "discover_fixtures", lambda *_a, **_k: ["f"])
    monkeypatch.setattr(resolver, "fixture_path", lambda _n: root)

    rows = differ.run_matrix(work_root=tmp_path / "wk")
    assert len(rows) == 1
    assert rows[0].status == "error"
    assert "no PIONEER/" in rows[0].reason


def test_run_matrix_flags_missing_exportlibrary_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PIONEER/ exists but exportLibrary.db is absent → error row."""
    import apps.sync.usb.pioneer.fixture_resolver as resolver  # type: ignore[import-not-found]

    root = tmp_path / "f"
    (root / "PIONEER" / "rekordbox").mkdir(parents=True)
    # No exportLibrary.db.
    monkeypatch.setattr(differ, "discover_fixtures", lambda *_a, **_k: ["f"])
    monkeypatch.setattr(resolver, "fixture_path", lambda _n: root)

    rows = differ.run_matrix(work_root=tmp_path / "wk")
    assert len(rows) == 1
    assert rows[0].status == "error"
    assert "exportLibrary.db" in rows[0].reason


# --------------------------------------------------------------------------- #
# round_trip_via_writer error paths
# --------------------------------------------------------------------------- #


def test_round_trip_via_writer_requires_exportlibrary_db(tmp_path: Path) -> None:
    pioneer = tmp_path / "PIONEER"
    (pioneer / "rekordbox").mkdir(parents=True)
    # No exportLibrary.db → FileNotFoundError.
    with pytest.raises(FileNotFoundError, match="OneLibrary template"):
        differ.round_trip_via_writer(pioneer, workdir=tmp_path / "wk")


# --------------------------------------------------------------------------- #
# snapshot_onelibrary when the OneLibrary reader is absent
# --------------------------------------------------------------------------- #


def test_snapshot_onelibrary_returns_error_when_reader_import_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the reader import raises, we get back an error-carrying snapshot."""
    # Force the import to fail by stubbing sys.modules before the local import.
    monkeypatch.setitem(sys.modules, "apps.sync.usb.pioneer.onelibrary", None)
    db = tmp_path / "exportLibrary.db"
    db.write_bytes(b"placeholder")
    snap = differ.snapshot_onelibrary(db)
    assert snap.error is not None and "not importable" in snap.error
    assert snap.tables == ()
    assert snap.playlist_names == ()


# --------------------------------------------------------------------------- #
# _overlay_spec_for_fixture when the reader is absent / DB missing
# --------------------------------------------------------------------------- #


def test_overlay_spec_for_fixture_handles_missing_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pioneer = tmp_path / "PIONEER"
    (pioneer / "rekordbox").mkdir(parents=True)
    # The reader import succeeds; the missing DB short-circuits first.
    spec = differ._overlay_spec_for_fixture(pioneer, tmp_path / "wk")
    assert spec == []


def test_overlay_spec_for_fixture_returns_empty_when_reader_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "apps.sync.usb.pioneer.onelibrary", None)
    pioneer = tmp_path / "PIONEER"
    (pioneer / "rekordbox").mkdir(parents=True)
    (pioneer / "rekordbox" / "exportLibrary.db").write_bytes(b"x")
    spec = differ._overlay_spec_for_fixture(pioneer, tmp_path / "wk")
    assert spec == []
