"""PGCL-7693: a missing rekordbox bpm or key falls through to an ok own value.

[if] an rbx lane serves 0 or empty beside a finished own value, or replaces a real rekordbox value [then] fail, [else stop].

ADR: `private-path-redacted`.

Acceptance lines exercised here:
- [if] rekordbox holds bpm 0 (or null, or no usable key) and the own lane is
  `ok` [then] the row, the smartlist and the BPM autolist serve the own value.
- [if] rekordbox holds a real value [then] it is served unchanged.
- [if] the own value is `failed` or absent [then] the row keeps what rekordbox had.
- [if] the PARITY-02 toggle pins the lane to rbx [then] the gap is shown.
- [if] Python and SQL disagree on what "missing" means [then] the row and the
  smartlist serve different values, so one test compares them input by input.

-Claude
"""
from __future__ import annotations

import sqlite3

import pytest

from apps.analysis import selection
from apps.analysis import store as analysis_store
from apps.smartlists.evaluator import evaluate
from apps.webui.server import sqlite_backend as sb

pytestmark = pytest.mark.requirement("PGCL-7693")

STAMP = "2026-09-09T00:00:00Z"


@pytest.fixture()
def state(tmp_path):
    """A state.db with one track carrying a rekordbox key and bpm in track_fields."""
    path = tmp_path / "state.db"
    conn = analysis_store.open_conn(path)
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, created_at, updated_at) "
        "VALUES ('t1', 'inferred', 'Fixture', ?, ?)", (STAMP, STAMP),
    )
    for field_name, value_json in (("key", '"5A"'), ("bpm", "124.0")):
        conn.execute(
            "INSERT INTO track_fields (stable_id, field_name, value_json, source, "
            "confidence, modified_at) VALUES ('t1', ?, ?, 'rekordbox', 1.0, ?)",
            (field_name, value_json, STAMP),
        )
    yield path, conn
    conn.close()


@pytest.fixture(autouse=True)
def _clean_toggles():
    selection.reset_toggles()
    yield
    selection.reset_toggles()


#-----------------------------------------------------------------------------
# a MISSING rekordbox value falls through to an ok own projection
#-----------------------------------------------------------------------------

def _set_rbx(conn: sqlite3.Connection, field_name: str, value_json: str) -> None:
    conn.execute(
        "UPDATE track_fields SET value_json = ? WHERE stable_id = 't1' AND field_name = ?",
        (value_json, field_name),
    )


def _project(
    conn: sqlite3.Connection, field_name: str, value: object, *, status: str = "ok",
) -> None:
    """One projection row, written directly: this suite is about the READ."""
    from apps.analysis import queue_store

    queue_store.ensure_queue_tables(conn)  # open_conn has the analysis schema
    conn.execute(
        "INSERT INTO analysis_projection (stable_id, field, value, status, reason, "
        "confidence, backend, backend_version, updated_at) "
        "VALUES ('t1', ?, ?, ?, NULL, 0.9, ?, '1.0.0', ?)",
        (field_name, value, status,
         "own_beatgrid.backfill" if field_name == "bpm" else "own_key.inapp", STAMP),
    )


@pytest.mark.parametrize("rb_mapped", [None, {"t1": True}])
@pytest.mark.parametrize("missing_json", ["0.0", "0", "null", "-1"])
def test_a_missing_rekordbox_bpm_falls_through_to_the_own_value(
    state, rb_mapped, missing_json: str,
) -> None:
    """if rekordbox never analyzed a track, its 0.0 hides a finished own BPM -- broken."""
    _, conn = state
    _set_rbx(conn, "bpm", missing_json)
    _project(conn, "bpm", 132.5)
    fields = selection.effective_fields(
        conn, ["t1"], selection.Selection.resolve(conn), rb_mapped=rb_mapped
    )
    assert fields["t1"]["bpm"].value == 132.5
    assert fields["t1"]["bpm"].source == "own_beatgrid.backfill"
    assert fields["t1"]["bpm"].status == "ok"
    # The key lane has a real rekordbox value and is untouched.
    assert fields["t1"]["key"].value == "5A"
    assert fields["t1"]["key"].source == "rekordbox"


@pytest.mark.parametrize("rb_mapped", [None, {"t1": True}])
@pytest.mark.parametrize("missing_json", ['""', '"  "', "null"])
def test_a_missing_rekordbox_key_falls_through_to_the_own_value(
    state, rb_mapped, missing_json: str,
) -> None:
    _, conn = state
    _set_rbx(conn, "key", missing_json)
    _project(conn, "key", "8A")
    fields = selection.effective_fields(
        conn, ["t1"], selection.Selection.resolve(conn), rb_mapped=rb_mapped
    )
    assert fields["t1"]["key"].value == "8A"
    assert fields["t1"]["key"].source == "own_key.inapp"
    assert fields["t1"]["bpm"].value == 124.0


@pytest.mark.parametrize("rb_mapped", [None, {"t1": True}])
def test_a_real_rekordbox_value_is_never_replaced_by_the_own_one(state, rb_mapped) -> None:
    """Control for the overshoot: rbx selected and present means rbx served."""
    _, conn = state
    _project(conn, "bpm", 132.5)
    _project(conn, "key", "8A")
    fields = selection.effective_fields(
        conn, ["t1"], selection.Selection.resolve(conn), rb_mapped=rb_mapped
    )
    assert fields["t1"]["bpm"].value == 124.0
    assert fields["t1"]["bpm"].source == "rekordbox"
    assert fields["t1"]["key"].value == "5A"
    assert fields["t1"]["key"].source == "rekordbox"


@pytest.mark.parametrize("rb_mapped", [None, {"t1": True}])
def test_a_missing_rekordbox_bpm_stays_as_it_is_without_an_ok_own_value(
    state, rb_mapped,
) -> None:
    """A failed own lane, or none, never invents a value."""
    _, conn = state
    _set_rbx(conn, "bpm", "0.0")
    resolved = selection.Selection.resolve(conn)
    none_yet = selection.effective_fields(conn, ["t1"], resolved, rb_mapped=rb_mapped)
    assert none_yet["t1"]["bpm"].value == 0.0
    assert none_yet["t1"]["bpm"].source == "rekordbox"
    _project(conn, "bpm", None, status="failed")
    failed = selection.effective_fields(
        conn, ["t1"], selection.Selection.resolve(conn), rb_mapped=rb_mapped
    )
    assert failed["t1"]["bpm"].value == 0.0
    assert failed["t1"]["bpm"].source == "rekordbox"


def test_the_listing_and_the_smartlist_both_serve_the_fallen_through_bpm(
    state, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The all-rbx listing skip must not hide the own value from a mapped track."""
    from apps.webui.server.rb_vendor_pkg import track_rows

    class _Meta:
        vendor_id = "v1"

    monkeypatch.setattr(
        track_rows, "bulk_rb_meta", lambda stable_ids, **_kwargs: {sid: _Meta() for sid in stable_ids}
    )
    path, conn = state
    _set_rbx(conn, "bpm", "0.0")
    _project(conn, "bpm", 132.5)
    conn.commit()

    assert sb.SqliteBackend(path).get_track("t1").bpm == 132.5
    assert evaluate({"field": "bpm", "op": ">", "value": 130}, conn) == ["t1"]
    assert evaluate({"field": "bpm", "op": "=", "value": 0}, conn) == []


def test_the_smartlist_keeps_a_present_or_unreplaceable_rekordbox_bpm(state) -> None:
    """Control: 124 stays 124 beside an own value, and 0 stays 0 with no own value."""
    _, conn = state
    _project(conn, "bpm", 132.5)
    assert evaluate({"field": "bpm", "op": "=", "value": 124}, conn) == ["t1"]
    conn.execute("DELETE FROM analysis_projection")
    _set_rbx(conn, "bpm", "0.0")
    assert evaluate({"field": "bpm", "op": "=", "value": 0}, conn) == ["t1"]


@pytest.mark.parametrize("rb_mapped", [None, {"t1": True}])
def test_an_explicit_rbx_toggle_shows_the_rekordbox_gap_not_the_own_value(
    state, rb_mapped,
) -> None:
    """PARITY-02 is a live A/B: pinned to rbx it must show what rekordbox has."""
    _, conn = state
    _set_rbx(conn, "bpm", "0.0")
    _project(conn, "bpm", 132.5)
    selection.set_toggle("beatgrid", "rbx")
    fields = selection.effective_fields(
        conn, ["t1"], selection.Selection.resolve(conn), rb_mapped=rb_mapped
    )
    assert fields["t1"]["bpm"].value == 0.0
    assert fields["t1"]["bpm"].source == "rekordbox"
    assert evaluate({"field": "bpm", "op": "=", "value": 0}, conn) == ["t1"]
    # The key lane is not pinned, so the probe may still be asked for it.
    selection.set_toggle("key", "rbx")
    assert selection.batch_has_missing_rbx_with_own(conn, ["t1"]) is False


@pytest.mark.parametrize(
    ("field_name", "value_json"),
    [
        ("bpm", "0.0"), ("bpm", "0"), ("bpm", "-1"), ("bpm", "null"), ("bpm", "124.0"),
        ("bpm", "false"), ("bpm", "true"), ("bpm", '"124"'), ("bpm", '""'),
        ("key", '""'), ("key", '"  "'), ("key", "null"), ("key", '"5A"'),
        ("key", r'"\t"'), ("key", r'"\n"'), ("key", r'"\u00a0"'), ("key", "0"),
    ],
)
def test_the_python_and_sql_definitions_of_missing_agree(
    state, field_name: str, value_json: str,
) -> None:
    """if the row and the smartlist disagree on what counts as missing, they serve different values -- broken."""
    import json

    _, conn = state
    _set_rbx(conn, field_name, value_json)
    column = (
        "(SELECT json_extract(value_json, '$') FROM track_fields "
        f"WHERE stable_id = 't1' AND field_name = '{field_name}')"
    )
    in_sql = bool(
        conn.execute(f"SELECT {selection._rbx_missing_sql(field_name, column)}").fetchone()[0]
    )
    assert selection.rbx_value_is_missing(field_name, json.loads(value_json)) is in_sql


def test_the_bpm_autolist_bucket_counts_the_fallen_through_tempo(state) -> None:
    """if the row says 132.5 and the BPM bucket files it under <60, the sidebar contradicts the row -- broken."""
    from apps.smartlists import autolist_groups

    _, conn = state
    _set_rbx(conn, "bpm", "0.0")
    before = autolist_groups.bucket_counts_for_group(conn, "bpm")
    _project(conn, "bpm", 132.5)
    after = autolist_groups.bucket_counts_for_group(conn, "bpm")
    assert sum(before.values()) == sum(after.values()) == 1
    assert before != after
    assert after == {autolist_groups.bpm_bucket_key(132.5): 1}
    assert autolist_groups.compact_index_rows(conn)[0]["bpm"] == 132.5
