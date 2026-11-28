"""Ingest enrichment lane facts read only the batch's own analysis rows (PERF-MON16 round 1).

The enrichment loop asks for a waiting batch's lane facts twice every 5 s tick. Each answer read the
whole ``analysis`` table nine times (done, declined and placeholder per lane), about 4.4 s a call on a
15k-track library, so the thread never rested and starved the engine at start-up.

Regression one-liners:
  - [if] a batch's lane facts carry rows of tracks outside the batch [then] broken (whole-table read), [else stop].
  - [if] done_ids or declined_ids with ids differ from the whole-library answer cut to those ids [then] broken, [else stop].
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest

from apps.analysis import store as analysis_store
from apps.analysis_beatgrid.version import PRODUCER_VERSION
from apps.webui.server import ingest_enrichment as ie
from apps.webui.server.ahead_analysis_records import declined_ids, done_ids
from tests.analysis_beatgrid.test_version_requeue import BACKEND, _failed, _ok, _track

pytestmark = pytest.mark.requirement("PERF-15174")

IDS = ("in-ok", "in-fail", "out-ok", "out-fail")


def _state_db(tmp_path: Path) -> Path:
    path = tmp_path / "state" / "state.db"
    path.parent.mkdir()
    conn = analysis_store.open_conn(path)
    try:
        for sid in IDS:
            _track(conn, sid)
        conn.commit()
    finally:
        conn.close()
    for sid in IDS:
        record = _failed(sid, PRODUCER_VERSION) if sid.endswith("fail") else _ok(sid, PRODUCER_VERSION)
        analysis_store.upsert_record(record, db_path=path)
    return path


def test_batch_lane_facts_read_only_the_batch(tmp_path: Path) -> None:
    """[if] a batch's lane facts carry rows of tracks outside the batch [then] broken, [else stop]."""
    path = _state_db(tmp_path)
    app = types.SimpleNamespace(state=types.SimpleNamespace(state_db_path=str(path)))
    facts = ie.build_for_app(app)._src.facts_fn(["in-ok", "in-fail"])
    assert facts.done[BACKEND] == {"in-ok", "in-fail"}
    assert set(facts.declined["beatgrid"]) == {"in-fail"}


def test_id_scoped_reads_match_the_whole_library_cut_to_the_ids(tmp_path: Path) -> None:
    """[if] done_ids or declined_ids with ids differ from the whole answer cut to those ids [then] broken."""
    path = _state_db(tmp_path)

    def opener():
        return analysis_store.open_conn(path)

    batch = ["in-ok", "in-fail", "never-analysed"]
    assert done_ids(opener, BACKEND, batch) == done_ids(opener, BACKEND) & set(batch)
    whole = declined_ids(opener, "beatgrid", BACKEND)
    assert declined_ids(opener, "beatgrid", BACKEND, batch) == {k: v for k, v in whole.items() if k in batch}
    assert done_ids(opener, BACKEND, []) == set()
