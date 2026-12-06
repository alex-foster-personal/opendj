"""Library listing and playlist detail do no sqlite work per row (LIBM-130, #3962).

[if] a listing page issues sqlite work per row [then] fail, [else stop].

Found at 10k folder-imported tracks (LIBM-120 measurement, Fri 25 Sep 2026):
every row with no rekordbox mapping opened its OWN read-only state.db
connection and re-ran two schema probes plus two lookups, so a 500-row page
paid ~2,500 statements and 500 connections, a 10,000-member playlist 50,000.

The library is manifest-locked audio imported only through production
``run_folder_import``; five path residency shapes are derived on the disposable
copy. The instrument is the real connection's trace callback (``sql_trace``).
Both page sizes sit inside ONE 500-id bind batch. The engine runs in a child
process under the production ``MDT_DATA_DIR`` contract (``listing_probe``).
The overshoot control is ``local_artwork_available`` per row.

Regression one-liners:
  - if listing N unmapped tracks issues more sqlite statements than listing 4 then broken
  - if listing N unmapped tracks opens more sqlite connections than listing 4 then broken
  - if a listed row's artwork verdict differs from local_artwork_available(stable_id) then broken
  - if the probe runs without MDT_DATA_DIR resolving to the fixture then broken
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from apps.shared.setup import record as setup_record
from apps.sync.usb.pioneer.fixture_resolver import FixtureNotAvailable
from tests.support.root_conftest import _fail_closed_missing_fixture
from tests.webui.libm130_listing_library import (
    LIBM130_SLUG,
    NOW,
    seed_listing_library,
    seed_playlists,
)
from tests.webui.listing_probe import REPO_ROOT, run_probe
from tests.webui.sql_trace import statement_shapes

pytestmark = [
    pytest.mark.requirement("LIBM-130"),
    pytest.mark.requirement("LIBM-14803"),
]

SMALL, LARGE = 4, 20
SMALL_PLAYLIST, LARGE_PLAYLIST = "pl-small", "pl-large"
TRACKS_SMALL, TRACKS_LARGE = f"/api/v1/tracks?limit={SMALL}", f"/api/v1/tracks?limit={LARGE}"
DETAIL_SMALL = f"/api/v1/playlists/{SMALL_PLAYLIST}"
DETAIL_LARGE = f"/api/v1/playlists/{LARGE_PLAYLIST}"


@pytest.fixture(scope="module")
def folder_import_library(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """One engine run over a folder-imported library, measured in a child process."""
    root = tmp_path_factory.mktemp("listing-libm130")
    data_dir, state_path, stable_ids = seed_listing_library(root, track_count=LARGE)
    seed_playlists(
        state_path,
        stable_ids,
        small_id=SMALL_PLAYLIST,
        large_id=LARGE_PLAYLIST,
        small=SMALL,
        large=LARGE,
    )
    scratch = tmp_path_factory.mktemp("listing-probe-scratch")
    result = run_probe(
        data_dir,
        {
            "mode": "listing",
            "measure": [TRACKS_SMALL, TRACKS_LARGE, DETAIL_SMALL, DETAIL_LARGE],
            "fetch": {"listing": TRACKS_LARGE, "detail": DETAIL_LARGE},
            "oracle_ids": stable_ids,
        },
        scratch,
    )
    result["state_path"] = str(state_path)
    result["data_dir"] = str(data_dir)
    result["stable_ids"] = stable_ids
    return result


def _assert_constant(library: dict[str, Any], small_url: str, large_url: str) -> None:
    small, large = library["measured"][small_url], library["measured"][large_url]
    assert small["statements"], "trace saw no statements: the instrument is not attached"
    grew = (statement_shapes(large["statements"]) - statement_shapes(small["statements"])).most_common(6)
    assert (large["connections"], len(large["statements"])) == (
        small["connections"],
        len(small["statements"]),
    ), (
        f"{small_url}: {small['connections']} connections / {len(small['statements'])} "
        f"statements; {large_url}: {large['connections']} / {len(large['statements'])}. "
        f"Statement shapes that grew with the row count: {grew}"
    )


def test_track_listing_statement_count_is_constant_in_page_size(folder_import_library) -> None:
    """[if] listing 20 unmapped rows [then] it issues what 4 rows do, [else stop]."""
    _assert_constant(folder_import_library, TRACKS_SMALL, TRACKS_LARGE)


def test_playlist_detail_statement_count_is_constant_in_member_count(folder_import_library) -> None:
    """[if] a 20-member playlist opens [then] it issues what a 4-member one does, [else stop]."""
    _assert_constant(folder_import_library, DETAIL_SMALL, DETAIL_LARGE)


def _as_facts(available: bool | None) -> tuple[bool | None, str]:
    if available is True:
        return True, "ok"
    if available is False:
        return False, "no_image_path"
    return None, "unresolved"


def test_batched_artwork_verdicts_match_the_per_row_oracle(folder_import_library) -> None:
    """[if] artwork is batched [then] each row matches the per-row verdict, [else stop]."""
    listing = folder_import_library["fetched"]["listing"]["items"]
    detail = folder_import_library["fetched"]["detail"]["tracks"]
    oracle = {sid: _as_facts(available) for sid, available in folder_import_library["oracle"].items()}
    assert len(listing) == LARGE and len(detail) == LARGE
    verdicts: Counter[tuple[bool | None, str]] = Counter()
    for row in detail:
        expected = oracle[row["stable_id"]]
        assert (row["artwork_available"], row["artwork_status"]) == expected, row["stable_id"]
        verdicts[expected] += 1
    for row in listing:
        assert row["artwork_available"] == oracle[row["stable_id"]][0], row["stable_id"]
    resolvable = 2 * LARGE // len(("file", "location", "missing", "streaming", "pathless"))
    assert verdicts[(True, "ok")] == resolvable, verdicts
    assert verdicts[(False, "no_image_path")] == LARGE - resolvable, verdicts


def test_fixture_rows_are_really_unmapped(folder_import_library) -> None:
    """[if] the fixture gains a rekordbox mapping [then] fail loudly, [else stop]."""
    conn = sqlite3.connect(folder_import_library["state_path"])
    try:
        mapped = conn.execute("SELECT COUNT(*) FROM track_vendor_ids").fetchone()[0]
    finally:
        conn.close()
    assert mapped == 0


def test_library_rows_came_from_production_folder_import(folder_import_library) -> None:
    """[if] rows are raw INSERTs not folder import [then] fail, [else stop]."""
    data_dir = Path(folder_import_library["data_dir"])
    saved = setup_record.read(data_dir)
    last = saved.last_import
    assert last is not None
    assert last["kind"] == "folder"
    assert last["tracks_written"] == LARGE
    conn = sqlite3.connect(folder_import_library["state_path"])
    try:
        rows = conn.execute(
            "SELECT COUNT(*) FROM tracks WHERE deleted_at IS NULL AND audio_hash IS NOT NULL"
        ).fetchone()[0]
    finally:
        conn.close()
    assert rows == LARGE


def test_listing_probe_honors_mdt_data_dir(folder_import_library: dict[str, Any], tmp_path: Path) -> None:
    """[if] MDT_DATA_DIR does not resolve to the ingested fixture [then] fail, [else stop]."""
    spec_path = tmp_path / "probe-spec.json"
    out_path = tmp_path / "probe-out.json"
    spec_path.write_text(
        json.dumps(
            {
                "mode": "listing",
                "measure": [TRACKS_SMALL],
                "fetch": {"listing": TRACKS_SMALL},
                "oracle_ids": folder_import_library["stable_ids"][:SMALL],
                "out": str(out_path),
            }
        ),
        encoding="utf-8",
    )
    wrong_data = tmp_path / "wrong-data"
    wrong_data.mkdir()
    proc = subprocess.run(
        [sys.executable, "-m", "tests.webui.listing_probe", str(spec_path)],
        cwd=REPO_ROOT,
        env={**os.environ, "MDT_DATA_DIR": str(wrong_data)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode != 0
    combined = proc.stderr + proc.stdout
    assert "MDT_DATA_DIR was not honored" in combined or "state/state.db" in combined


def test_canonical_fixture_host_missing_fails_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] the canonical fixture host is missing [then] fail, [else stop]."""
    from apps.sync.usb.pioneer.fixture_resolver import verify_fixture_manifest as _verify_manifest

    def _unavailable(slug: str):
        if slug == LIBM130_SLUG:
            raise FixtureNotAvailable("canonical libm130 fixture host absent (test)")
        return _verify_manifest(slug)

    monkeypatch.setattr(
        "tests.webui.libm130_listing_library.verify_fixture_manifest",
        _unavailable,
    )
    # Exercise the private-checkout path even in a public clone, which skips instead (#17198).
    monkeypatch.setattr("tests.support.public_clone.is_public_clone", lambda *_a, **_k: False)
    monkeypatch.delenv("MDT_ALLOW_MISSING_FIXTURES", raising=False)
    with pytest.raises(BaseException) as raised:
        try:
            from tests.webui import libm130_listing_library as lib

            lib.copy_verified_import_slots(tmp_path / "music", slots=1)
        except FixtureNotAvailable as exc:
            _fail_closed_missing_fixture(f"libm130 folder import corpus not available: {exc}")
    assert "MDT_ALLOW_MISSING_FIXTURES" in str(raised.value)
