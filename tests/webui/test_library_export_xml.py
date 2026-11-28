"""GET /library/export.xml and ``opendj library export`` write the same rekordbox XML (LIBORG-10051)."""

from __future__ import annotations

import json
import tracemalloc
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox_xml.reader import read_rekordbox_xml
from apps.opendj_cli import __main__ as opendj_main
from apps.opendj_cli import library_cli
from apps.webui.server.routes import library
from tests.adapters.rekordbox_xml.export_fixtures import (
    add_members,
    add_node,
    add_projection,
    add_raw_track,
    add_set,
    add_tracks,
    make_db,
    make_set_library,
    make_tree_library,
)


def _client(db: Path) -> TestClient:
    app = FastAPI()
    app.state.state_db_path = db
    app.include_router(library.router)
    return TestClient(app)


def test_route_streams_a_document_the_reader_reads_back(tmp_path: Path) -> None:
    db, _ = make_tree_library(tmp_path)
    response = _client(db).get("/library/export.xml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["x-export-tracks"] == "5"
    assert response.headers["x-export-skipped-orphaned-sets"] == "0"
    assert response.headers["x-export-skipped-streaming"] == "0", "if the route lacks the streaming header then broken"
    out = tmp_path / "route.xml"
    out.write_bytes(response.content)
    parsed = read_rekordbox_xml(out)
    assert len(parsed.library.tracks) == 5
    assert parsed.library.playlists[0].children[0].name == "House"


def test_route_10k_tracks_peak_memory_under_100mb(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    ids = add_tracks(db, 10_000)
    add_node(db, "p", "All", "playlist", None, 0)
    add_members(db, "p", ids)
    client = _client(db)
    out = tmp_path / "big.xml"
    tracemalloc.start()
    try:
        with client.stream("GET", "/library/export.xml") as response, out.open("wb") as fh:
            assert response.status_code == 200
            for chunk in response.iter_bytes():
                fh.write(chunk)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    print(f"route 10k export peak traced memory: {peak / 1e6:.1f} MB")
    assert peak < 100e6
    assert len(read_rekordbox_xml(out).library.tracks) == 10_000


def test_route_refuses_duplicate_sibling_names_with_409(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    add_node(db, "a", "Same", "playlist", None, 0)
    add_node(db, "b", "Same", "playlist", None, 1)
    response = _client(db).get("/library/export.xml")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "LIBRARY_EXPORT_REFUSED"


def test_cli_writes_the_same_bytes_as_the_route(tmp_path: Path) -> None:
    db, _ = make_tree_library(tmp_path)
    body = _client(db).get("/library/export.xml").content
    out = tmp_path / "cli.xml"
    code = library_cli.run(["export", "--format", "rekordbox-xml", "--out", str(out)], as_json=False, state_db=db)
    assert code == 0 and out.read_bytes() == body, "if CLI and route bytes differ then broken"
    via_main = tmp_path / "main.xml"
    argv = ["--state-db", str(db), "library", "export", "--format", "rekordbox-xml", "--out", str(via_main)]
    assert opendj_main.main(argv) == 0
    assert via_main.read_bytes() == body


def test_library_split_ignores_a_later_argument_spelled_library(monkeypatch: pytest.MonkeyPatch) -> None:
    def _hijacked(*_args: object, **_kwargs: object) -> int:
        raise AssertionError("if a later 'library' argument reaches library_cli then broken")

    monkeypatch.setattr(library_cli, "run", _hijacked)
    assert opendj_main._run_library(["track", "search", "library"]) is None
    assert opendj_main._run_library(["--json", "track", "search", "library"]) is None


def test_cli_refuses_unknown_format_and_writes_nothing(tmp_path: Path) -> None:
    db, _ = make_tree_library(tmp_path)
    out = tmp_path / "x.m3u"
    code = library_cli.run(["export", "--format", "m3u", "--out", str(out)], as_json=True, state_db=db)
    assert code == 1
    assert not out.exists() and not out.with_name("x.m3u.partial").exists()


def test_cli_and_route_agree_with_streaming_and_own_analysis(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db, ids = make_tree_library(tmp_path)
    add_raw_track(db, "sp", "tidal:track:1")
    add_node(db, "p3", "Stream", "playlist", None, 1)
    add_members(db, "p3", ["sp", ids[0]])
    add_projection(db, ids[0], "bpm", 131.0, "ok")
    response = _client(db).get("/library/export.xml")
    assert response.headers["x-export-skipped-streaming"] == "1"
    out = tmp_path / "cli.xml"
    code = library_cli.run(["export", "--format", "rekordbox-xml", "--out", str(out)], as_json=True, state_db=db)
    summary = json.loads(capsys.readouterr().out)
    assert code == 0 and summary["skipped_streaming"] == 1, "if the CLI summary lacks skipped_streaming then broken"
    assert out.read_bytes() == response.content, "if CLI and route bytes differ then broken"
    assert b'AverageBpm="131.00"' in response.content


def test_openapi_snapshot_has_the_export_route() -> None:
    spec = json.loads((Path(__file__).parents[2] / "apps/webui/openapi.json").read_text())
    assert "/api/v1/library/export.xml" in spec["paths"], "if openapi.json lacks the export route then broken"


@pytest.mark.requirement("LIBM-17077")
def test_sets_cli_http_parity_and_skip_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] export includes sets [then] HTTP and CLI share bytes and counts, [else stop]."""
    db, _ = make_set_library(tmp_path)
    add_set(db, "gone", "Orphan", [])
    add_node(db, "orphan", "Legacy orphan", "set", None, 0)
    response = _client(db).get("/library/export.xml")
    assert response.status_code == 200
    assert response.headers["x-export-skipped-orphaned-sets"] == "2"
    out = tmp_path / "cli.xml"
    args = ["export", "--format", "rekordbox-xml", "--out", str(out)]
    assert library_cli.run(args, as_json=True, state_db=db) == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["playlists"], summary["skipped_orphaned_sets"]) == (4, 2)
    assert out.read_bytes() == response.content
    assert opendj_main.main(["--state-db", str(db), "library", *args]) == 0
    assert "2 orphaned sets" in capsys.readouterr().out
    assert out.read_bytes() == response.content
