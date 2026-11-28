"""The index body built from plain rows is byte-identical to the per-row model path (LIBM-172).

[if] the plain-row index body differs by one byte from the model path [then] fail, [else stop].

The route validates the whole index once and serializes once, instead of building a
``TrackOut`` per row, dumping it and validating a listing row again. CORE's condition
for that speedup: the wire body stays byte-identical, field order and number
formatting included. ``tests.webui.track_index_golden_probe`` builds both bodies in a
fresh engine process over tests.webui.test_track_index's 2,300 mapped rows (with real
ANLZ and artwork files for some) and compares them.

The same probe reports which fields each of the three row paths supplies itself
(issue #5987). ``GET /tracks`` and ``GET /tracks/index`` read
``_listing_row_from_builder``. The probe's oracle does not: it still builds a
``TrackOut`` and copies the builder row itself, so a wrong mapping in the helper
cannot move both sides of the byte comparison. A path that drops a field would
serve the model default in its place, which a byte comparison over default-valued
rows misses.

Regression one-liners:
  - if the plain-row body and the model-path body differ in any byte then broken
  - if the comparison covers fewer rows than the fixture holds then broken
  - if any row path leaves a field it serves to the model default then broken
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.webui.server import rb_vendor
from apps.webui.server.backend import TrackFilter
from apps.webui.server.models import TrackIndexItemOut, TrackListItemOut
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.webui.listing_boot_probe import REPO_ROOT, child_home_env, share_root_under
from tests.webui.test_listing_boot_perf import _write_assets
from tests.webui.test_track_index import TRACKS, _seed

pytestmark = [pytest.mark.requirement("LIBM-172")]

ASSET_ROWS = 200
#: Every field a listing row serves, and the ones an index row serves (not excluded).
LISTING_FIELDS = frozenset(TrackListItemOut.model_fields)
INDEX_FIELDS = frozenset(
    name for name, field in TrackIndexItemOut.model_fields.items() if not field.exclude
)


@pytest.fixture(scope="module")
def production_builder_row(tmp_path_factory: pytest.TempPathFactory):
    """Return one row emitted by the real production builder contract.

    The builder reads the fixture's own state.db (which maps every seeded track to
    rekordbox), so it must also read the fixture's own master.plain.db rather than the
    process-default path, which does not exist on a CI runner.
    """
    root = tmp_path_factory.mktemp("track-row-contract")
    data_dir, _home = _seed(root)
    state_db_path = data_dir / "state" / "state.db"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rb_config, "MASTER_PLAIN_DB", data_dir / "master.plain.db")
        backend = SqliteBackend(state_db_path)
        track = backend.list_tracks(TrackFilter(limit=1)).items[0]
        row = rb_vendor.build_track_rows(
            [track], data_dir=data_dir, state_db_path=state_db_path, with_row_assets=False
        )[0]
    return track, row


@pytest.fixture(scope="module")
def golden(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("track-index-golden")
    data_dir, home = _seed(root)
    share = share_root_under(home)
    for i in range(ASSET_ROWS):
        _write_assets(share, i)
    out = root / "golden.json"
    proc = subprocess.run(
        [sys.executable, "-m", "tests.webui.track_index_golden_probe", str(out)],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "MDT_DATA_DIR": str(data_dir),
            **child_home_env(home),
            "MDT_LIBRARY_MODE": "local",
        },
        capture_output=True, text=True, timeout=600, check=False,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(Path(out).read_text(encoding="utf-8"))


def test_plain_row_body_is_byte_identical_to_the_model_path(golden) -> None:
    """[if] the plain-row index body differs by one byte from the model path [then] fail, [else stop]."""
    print(f"new {golden['new']}, old {golden['old']}")
    assert golden["new"]["rows"] == golden["old"]["rows"] == TRACKS
    assert golden["first_difference"] is None, golden.get("context")
    assert golden["new"]["sha1"] == golden["old"]["sha1"]


def test_no_row_path_drops_a_field_the_others_serve(golden) -> None:
    """[if] a list row path leaves a served field to its model default [then] fail, [else stop]."""
    served = golden["served"]
    assert sorted(served) == ["index", "listing", "probe"]
    fields: dict[str, frozenset[str]] = {}
    for path, field_sets in served.items():
        assert len(field_sets) == 1, f"{path} builds its rows {len(field_sets)} ways: {field_sets}"
        fields[path] = frozenset(field_sets[0])
    dropped = {path: sorted(INDEX_FIELDS - supplied) for path, supplied in fields.items()}
    dropped["listing"] = sorted(LISTING_FIELDS - fields["listing"])
    assert not any(dropped.values()), f"fields left to the model default, by path: {dropped}"
    assert fields["index"] == INDEX_FIELDS, sorted(fields["index"] - INDEX_FIELDS)


# Sol P1 on #6019: every field the builder always emits is read by key, so a
# builder that stops emitting one fails loudly instead of serving 0/False/null.
def test_listing_row_reads_the_full_production_builder_row(production_builder_row) -> None:
    from apps.webui.server.routes.tracks import _listing_row_from_builder

    track, builder_row = production_builder_row
    out = _listing_row_from_builder(track, dict(builder_row))
    assert out["play_count"] == builder_row["play_count"]
    assert out["bpm_status"] == builder_row["bpm_status"]


def test_listing_row_refuses_a_production_builder_row_missing_each_contract_key(
    production_builder_row,
) -> None:
    from apps.webui.server.routes.tracks import _listing_row_from_builder

    track, builder_row = production_builder_row
    optional = {
        "bpm_source",
        "bpm_method",
        "bpm_confidence",
        "bpm_confidence_error",
    }
    baseline = _listing_row_from_builder(track, dict(builder_row))
    track_fields = set(vars(track))
    mapped_builder_keys = (set(builder_row) - track_fields) & set(baseline)
    for missing in sorted(mapped_builder_keys - optional):
        row = {key: value for key, value in builder_row.items() if key != missing}
        try:
            _listing_row_from_builder(track, row)
        except KeyError as error:
            assert missing in str(error)
        else:
            pytest.fail(f"mapper did not require production builder key {missing}")
