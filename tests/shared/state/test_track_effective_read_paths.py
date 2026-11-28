"""Every display, sort, search, playback and smartlist read goes through track_effective (issue #7880).

The quality proxy the issue names: an architecture test that finds no direct
read of ``track_fields`` (or ``tracks.title`` / ``artists_json`` as the value
shown) around ``track_effective`` in the read-path modules, plus behaviour
checks that a user value actually reaches each surface.

[if] any read path (display, sort, search, playback, smartlist) bypasses track_effective [then ⛔️]

[if] a user value exists [then] every reader serves it first, [else stop].
"""

from __future__ import annotations

import ast
import json
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from apps.analysis.selection import EffectiveField, Selection, field_column_sql
from apps.shared.state import db as state_db
from apps.shared.state import user_values
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter

pytestmark = pytest.mark.requirement("LIBM-16964")

REPO = Path(__file__).resolve().parents[3]

#: Modules that serve track field values to display, sort, search, playback,
#: smartlists and export. A new one belongs here.
READ_PATH_MODULES: tuple[str, ...] = (
    "apps/webui/server/sqlite_backend_rows.py",
    "apps/webui/server/search_index.py",
    "apps/webui/server/playlist_summary_stats.py",
    "apps/webui/server/semantic_search.py",
    "apps/smartlists/sql_fragments.py",
    "apps/smartlists/evaluator.py",
    "apps/smartlists/text_fields.py",
    "apps/library_wheel/query.py",
    "apps/adapters/rekordbox_xml/library_export.py",
    "apps/analysis/selection.py",
    "apps/genre_infer/jev_store.py",
    "apps/genre_infer/pipeline_context.py",
    "apps/lyrics/lookup_metadata.py",
    "apps/lyrics/service.py",
    "apps/webui/server/enrich_songs.py",
    "apps/webui/server/library_readiness.py",
    "apps/webui/server/routes/audio_quality.py",
    "apps/webui/server/routes/lyrics_words.py",
    "apps/webui/server/routes/reconcile.py",
    "apps/webui/server/routes/taglist.py",
    "apps/webui/server/coverage_drain_wiring.py",
    "apps/vocals/cli_library.py",
)

#: ``(module, snippet)`` -> why this direct read is not a value a user sees.
ALLOWED: dict[tuple[str, str], str] = {
    (
        "apps/webui/server/search_index.py",
        "SELECT stable_id, value_json FROM track_fields WHERE field_name = 'genre'",
    ): ("pre-soft-delete legacy schema branch, which has no track_effective view"),
    ("apps/analysis/selection.py", "FROM track_fields WHERE stable_id IN ("): (
        "the imported layer effective_fields chooses a lane from; the webui overlay puts the user value on top"
    ),
    ("apps/analysis/selection.py", "(SELECT json_extract(tf.value_json, '$') FROM track_fields tf "): (
        "the imported layer inside the lane choice and the gap probe; field_column_sql wraps it in the user value"
    ),
}

_DIRECT_READ = re.compile(r"\b(FROM|JOIN)\s+track_fields\b")


def _string_constants(path: Path) -> Iterator[str]:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def _allowed(module: str, text: str) -> bool:
    return any(owner == module and snippet in text for (owner, snippet) in ALLOWED)


@pytest.mark.parametrize("module", READ_PATH_MODULES)
def test_no_read_path_bypasses_track_effective(module: str) -> None:
    offenders = [
        text.strip()
        for text in _string_constants(REPO / module)
        if _DIRECT_READ.search(text) and not _allowed(module, text)
    ]
    assert offenders == [], (
        f"if any read path bypasses track_effective then broken: {module} reads track_fields directly in "
        f"{offenders}; read track_effective, or add an ALLOWED entry with the reason"
    )


def test_every_allowance_still_names_live_code() -> None:
    for (module, snippet), reason in ALLOWED.items():
        assert any(snippet in text for text in _string_constants(REPO / module)), (
            f"stale ALLOWED entry ({module}, {snippet!r}): {reason}"
        )


def _provision_analysis(conn: sqlite3.Connection) -> None:
    from apps.analysis.native_tables_sql import NATIVE_ANALYSIS_V1_SQL

    for statement in NATIVE_ANALYSIS_V1_SQL:
        conn.execute(statement)


# ----- behaviour: the user value reaches each surface --------------------------

TRACK = "track-1"
SESSION = "read-paths"


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[StateWriter, Path]]:
    from apps.adapters.rekordbox import config as rb_config

    path = tmp_path / "state.db"
    monkeypatch.setattr(rb_config, "STATE_DB", path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "no-master.db")
    conn = state_db.open_rw(path)
    (tmp_path / "machine-id").write_text("a" * 32, encoding="utf-8")
    writer = StateWriter(conn, FakeEventBus(), actor="test")
    writer.upsert_track(
        stable_id=TRACK,
        stable_id_tier="inferred",
        title="Imported Title",
        artists=["Imported Artist"],
        album=None,
        isrc=None,
        duration_ms=300_000,
        file_path=str(tmp_path / "track.mp3"),
    )
    stamp = "2026-11-25T10:00:00+00:00"
    writer.set_field(TRACK, "bpm", 124.0, source="rekordbox", modified_at=stamp)
    writer.set_field(TRACK, "genre", "House", source="rekordbox", modified_at=stamp)
    writer.set_field(TRACK, "comments", "imported", source="rekordbox", modified_at=stamp)
    for field, value in (("bpm", 130), ("genre", "Techno"), ("title", "My Title"), ("comment", "mine")):
        user_values.set_user_value(writer, SESSION, track_id=TRACK, field=field, value=value, set_by="test")
    yield writer, path
    writer.close()
    conn.close()


def test_the_webui_track_shows_the_user_values(state: tuple[StateWriter, Path]) -> None:
    from apps.webui.server.sqlite_backend_rows import _fetch_fields, _row_to_track

    writer, _path = state
    conn = writer.raw_conn
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM tracks WHERE stable_id = ?", (TRACK,)).fetchone()
    track = _row_to_track(row, _fetch_fields(conn, [TRACK])[TRACK])
    assert (track.bpm, track.genre, track.title, track.comments) == (130.0, "Techno", "My Title", "mine"), (
        "if the library row bypasses track_effective then broken"
    )
    assert track.artist == "Imported Artist"


def test_sort_and_filter_columns_serve_the_user_value(state: tuple[StateWriter, Path]) -> None:
    writer, _path = state
    conn = writer.raw_conn
    bpm = field_column_sql("bpm", Selection.resolve(conn))
    value = conn.execute(f"SELECT {bpm} FROM tracks WHERE stable_id = ?", (TRACK,)).fetchone()[0]
    assert value == 130.0, "if a smartlist or sort column ignores the user bpm then broken"


def test_a_smartlist_on_the_user_genre_and_title_matches(state: tuple[StateWriter, Path]) -> None:
    from apps.smartlists.sql_fragments import eav_scalar_subquery
    from apps.smartlists.text_fields import compile_text_predicate

    writer, _path = state
    conn = writer.raw_conn
    genre = conn.execute(
        f"SELECT 1 FROM tracks WHERE {eav_scalar_subquery('genre')} = 'Techno' AND stable_id = ?", (TRACK,)
    ).fetchone()
    assert genre is not None, "if a smartlist on genre misses the user value then broken"
    where, params = compile_text_predicate("title", "=", "my title")
    assert conn.execute(f"SELECT 1 FROM tracks WHERE {where}", params).fetchone() is not None
    where, params = compile_text_predicate("artist", "=", "imported artist")
    assert conn.execute(f"SELECT 1 FROM tracks WHERE {where}", params).fetchone() is not None


def test_the_search_index_finds_the_user_title(
    state: tuple[StateWriter, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from apps.webui.server import search_index

    monkeypatch.setattr(search_index.rb_config, "MASTER_PLAIN_DB", tmp_path / "no-master.db")
    _writer, path = state
    tracks, eav = search_index._read_source(path)
    assert [str(row["stable_id"]) for row in tracks] == [TRACK]
    assert json.loads(eav[TRACK]["title"]) == "My Title", "if search indexes the imported title then broken"
    assert eav[TRACK]["genre"] == "Techno"
    assert json.loads(eav[TRACK]["comments"]) == "mine"


def test_the_rekordbox_export_carries_the_user_values(state: tuple[StateWriter, Path]) -> None:
    from apps.adapters.rekordbox_xml import library_export

    writer, _path = state
    conn = writer.raw_conn
    row = conn.execute(library_export._SQL_ITER_EXPORTABLE_TRACKS).fetchone()
    track = library_export._xml_track(tuple(row), {})
    assert (track.name, track.bpm) == ("My Title", 130.0), "if export writes the imported value then broken"
    analysed = EffectiveField(value=128.0, source="own", confidence=None, modified_at="", status="ok", reason=None)
    over_analysis = library_export._xml_track(tuple(row), {"bpm": analysed})
    assert over_analysis.bpm == 130.0, "if an analysed bpm beats the user bpm in export then broken"


def test_an_unselected_own_analysis_never_reaches_the_rekordbox_export(state: tuple[StateWriter, Path]) -> None:
    """[if] rekordbox is the selected source and an ok own bpm exists [then] export writes the imported bpm, [else stop]."""
    from apps.adapters.rekordbox_xml import library_export

    writer, _path = state
    conn = writer.raw_conn
    user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="bpm")
    _provision_analysis(conn)
    conn.execute(
        "INSERT INTO analysis_projection(stable_id, field, value, status, backend, backend_version, updated_at) "
        "VALUES (?, 'bpm', 128.0, 'ok', 'own', '1', '2026-11-25T10:00:00+00:00')",
        (TRACK,),
    )
    # lane_fields returns {} when every track in the batch selects rekordbox.
    (track,) = library_export._iter_tracks(conn, lambda conn, ids: {}, library_export._SQL_ITER_EXPORTABLE_TRACKS, ())
    assert track.bpm == 124.0, "if export writes an analysed bpm the user did not select then broken"


def test_the_open_dj_projection_keeps_the_selected_source_and_the_user_value_wins(
    state: tuple[StateWriter, Path],
) -> None:
    """[if] own analysis beats the stored value in the open-dj document [then] broken."""
    from apps.shared.state.provenance import to_open_dj_track

    writer, _path = state
    conn = writer.raw_conn
    _provision_analysis(conn)
    conn.execute(
        "INSERT INTO analysis_projection(stable_id, field, value, status, backend, backend_version, updated_at) "
        "VALUES (?, 'bpm', 128.0, 'ok', 'own', '1', '2026-11-25T10:00:00+00:00')",
        (TRACK,),
    )
    assert to_open_dj_track(conn, TRACK)["bpm"]["value"] == 130.0
    user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="bpm")
    bpm = to_open_dj_track(conn, TRACK)["bpm"]
    assert (bpm["value"], bpm["source"]) == (124.0, "rekordbox")


def test_a_single_track_identity_read_never_scans_the_view(state: tuple[StateWriter, Path]) -> None:
    """[if] a one-track title read builds the whole effective view [then] broken."""
    writer, _path = state
    columns = f"{user_values.effective_identity_sql('title')}, {user_values.effective_identity_sql('artist')}"
    plan = writer.raw_conn.execute(
        f"EXPLAIN QUERY PLAN SELECT {columns} FROM tracks WHERE stable_id = ?", (TRACK,)
    ).fetchall()
    assert not [row[3] for row in plan if row[3].startswith("SCAN") or "track_effective" in row[3]]


def test_live_row_resolvers_serve_user_values_over_vendor_metadata(state: tuple[StateWriter, Path]) -> None:
    from types import SimpleNamespace

    from apps.genre_infer.display import RowGenres, read_for_rows
    from apps.shared.state import key_edit
    from apps.webui.server import models
    from apps.webui.server.rb_vendor_pkg import track_rows
    from apps.webui.server.sqlite_backend_rows import _fetch_fields, _row_to_track

    writer, _path = state
    for field, value in (("energy", 10), ("key", "8A"), ("composer", "My Composer")):
        user_values.set_user_value(writer, SESSION, track_id=TRACK, field=field, value=value, set_by="test")
    writer.set_field(TRACK, "key_edit", key_edit.blob("2B"), source="webui", modified_at="2026-11-25T10:00:00+00:00")
    conn = writer.raw_conn
    conn.row_factory = sqlite3.Row
    track = _row_to_track(
        conn.execute("SELECT * FROM tracks WHERE stable_id = ?", (TRACK,)).fetchone(),
        _fetch_fields(conn, [TRACK])[TRACK],
    )
    assert track.provenance["composer"].value == "My Composer"
    assert track_rows._editable_text(track, "comments", "vendor comment") == "mine"
    assert track_rows._genre_for_display(track, SimpleNamespace(genre="vendor"), RowGenres(precedence=())) == (
        "Techno",
        "user",
        None,
    )
    assert read_for_rows(conn, [TRACK]).chosen(TRACK, user_genre=None, library_genre="vendor").genre == "Techno"
    assert track_rows._energy_for_display(track)[:2] == (10, "user")
    from pydantic import TypeAdapter

    assert TypeAdapter(models.TrackRowOut.model_fields["energy_source"].annotation).validate_python("user") == "user"
    assert key_edit.read(conn, TRACK) == "8A"
    assert key_edit.read_many(conn, [TRACK]) == {TRACK: "8A"}
    assert (
        track_rows.key_chain_for_track(track, has_rb_mapping=True, mik=None, guess=None, key_edit="2B")["key"] == "8A"
    )


def test_playback_overlay_and_revert_keep_analysis_byte_identical(state: tuple[StateWriter, Path]) -> None:
    from copy import deepcopy

    from apps.webui.server.rb_vendor_pkg.user_value_overlay import apply_user_values

    writer, path = state
    user_values.set_user_value(writer, SESSION, track_id=TRACK, field="key", value="8A", set_by="test")
    user_values.set_user_value(writer, SESSION, track_id=TRACK, field="energy", value=10, set_by="test")
    measured = {
        "beatgrid": {"bpm": 124.0, "beats": [{"t": 0.0, "n": 1, "bpm": 124.0}]},
        "key": "2B",
        "energy_level": 4,
        "energy_source": "mik",
    }
    before = deepcopy(measured)
    served = apply_user_values(dict(measured), TRACK, path)
    assert (served["beatgrid"]["bpm"], served["key"], served["energy_level"], served["energy_source"]) == (
        130.0,
        "8A",
        10,
        "user",
    )
    assert served["beatgrid"]["beats"] == measured["beatgrid"]["beats"]
    assert measured == before
    for field in ("bpm", "key", "energy"):
        user_values.revert_user_value(writer, SESSION, track_id=TRACK, field=field)
    assert apply_user_values(dict(measured), TRACK, path) == measured


def test_optional_xml_fields_and_open_dj_export_carry_user_values(state: tuple[StateWriter, Path]) -> None:
    from apps.adapters.rekordbox_xml import library_export
    from apps.adapters.rekordbox_xml import writer as xml_writer
    from apps.shared.state.provenance import to_open_dj_track

    writer, _path = state
    for field, value in (("artist", ["My Artist"]), ("composer", "My Composer"), ("label", "My Label"), ("year", 2001)):
        user_values.set_user_value(writer, SESSION, track_id=TRACK, field=field, value=value, set_by="test")
    (track,) = library_export._iter_tracks(
        writer.raw_conn, lambda conn, ids: {}, library_export._SQL_ITER_EXPORTABLE_TRACKS, ()
    )
    assert (track.genre, track.comments, track.composer, track.label, track.year) == (
        "Techno",
        "mine",
        "My Composer",
        "My Label",
        2001,
    )
    import xml.etree.ElementTree as ET

    attrs = ET.fromstring(xml_writer._track_element(track)).attrib
    assert {name: attrs[name] for name in ("Genre", "Comments", "Composer", "Label", "Year")} == {
        "Genre": "Techno",
        "Comments": "mine",
        "Composer": "My Composer",
        "Label": "My Label",
        "Year": "2001",
    }
    doc = to_open_dj_track(writer.raw_conn, TRACK)
    assert (doc["title"], doc["artists"], doc["bpm"]["value"]) == ("My Title", ["My Artist"], 130.0)


def test_wheel_genre_and_identity_override_rekordbox(state: tuple[StateWriter, Path]) -> None:
    from apps.library_wheel import query

    writer, _path = state
    writer.raw_conn.row_factory = sqlite3.Row
    tracks = query._load_tracks(writer.raw_conn)
    library = query._LoadedLibrary(
        tracks, {TRACK: "vendor-1"}, {}, {"vendor-1": ("House", 2)}, {}, {TRACK: 3}, {TRACK: "Techno"}
    )
    assert query._resolve_genre(library, TRACK) == ("Techno", 5, "rekordbox")
    assert tracks[TRACK]["title"] == "My Title"


def test_search_rebuilds_after_set_and_revert(
    state: tuple[StateWriter, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from apps.webui.server import search_index

    writer, path = state
    monkeypatch.setattr(search_index.rb_config, "MASTER_PLAIN_DB", tmp_path / "no-master.db")
    assert search_index.search(path, "My Title", limit=10)[1] == 1
    user_values.set_user_value(writer, SESSION, track_id=TRACK, field="title", value="UniqueOverride", set_by="test")
    assert search_index.search(path, "UniqueOverride", limit=10)[1] == 1
    assert search_index.search(path, "My Title", limit=10)[1] == 0
    user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="title")
    assert search_index.search(path, "UniqueOverride", limit=10)[1] == 0
    assert search_index.search(path, "Imported Title", limit=10)[1] == 1


def test_source_selection_below_user_value_is_preserved(state: tuple[StateWriter, Path]) -> None:
    from apps.analysis import selection
    from apps.webui.server.sqlite_backend_rows import _fetch_fields

    writer, _path = state
    user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="bpm")
    _provision_analysis(writer.raw_conn)
    writer.raw_conn.execute(
        "INSERT INTO analysis_projection(stable_id, field, value, status, backend, backend_version, updated_at) "
        "VALUES (?, 'bpm', 132.0, 'ok', 'own_beatgrid.inapp', '1.0.0', '2026-11-25T12:00:00+00:00')",
        (TRACK,),
    )
    writer.raw_conn.row_factory = sqlite3.Row
    prior = selection.get_toggle("beatgrid")
    try:
        selection.set_toggle("beatgrid", "rbx")
        assert _fetch_fields(writer.raw_conn, [TRACK])[TRACK]["bpm"].value == 124.0
        user_values.set_user_value(writer, SESSION, track_id=TRACK, field="bpm", value=140, set_by="test")
        assert _fetch_fields(writer.raw_conn, [TRACK])[TRACK]["bpm"].value == 140.0
        selection.set_toggle("beatgrid", "own")
        assert _fetch_fields(writer.raw_conn, [TRACK])[TRACK]["bpm"].value == 140.0
        user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="bpm")
        assert _fetch_fields(writer.raw_conn, [TRACK])[TRACK]["bpm"].value == 132.0
    finally:
        selection.set_toggle("beatgrid", prior)


def test_library_revision_notices_user_writes_without_a_local_changelog(state: tuple[StateWriter, Path]) -> None:
    from apps.webui.server.sqlite_backend import SqliteBackend

    writer, path = state
    backend = SqliteBackend(path)
    before = backend.library_revision()
    # Incoming sync writes bypass local_changelog; the table's token still moves.
    writer.raw_conn.execute(
        "UPDATE track_user_value SET value_json = ? WHERE track_id = ? AND field = 'title'",
        (json.dumps("Remote title"), TRACK),
    )
    assert backend.library_revision() != before


def test_lyrics_and_genre_search_inputs_use_effective_identity(state: tuple[StateWriter, Path]) -> None:
    from apps.genre_infer.jev_store import track_facts
    from apps.lyrics.lookup_metadata import ids_without_lookup_metadata

    writer, _path = state
    # An absent imported identity is repaired by user values without rewriting it.
    writer.raw_conn.execute("UPDATE tracks SET title = NULL, artists_json = NULL WHERE stable_id = ?", (TRACK,))
    user_values.set_user_value(writer, SESSION, track_id=TRACK, field="artist", value=["My Artist"], set_by="test")
    facts = track_facts(writer.raw_conn, [TRACK])[TRACK]
    assert (facts["title"], facts["artist"]) == ("My Title", "My Artist")
    assert ids_without_lookup_metadata(writer.raw_conn, [TRACK]) == set()
    user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="title")
    assert ids_without_lookup_metadata(writer.raw_conn, [TRACK]) == {TRACK}
