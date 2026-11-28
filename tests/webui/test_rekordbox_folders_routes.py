"""LIBORG-16489: rekordbox folders come into a library that was ingested flat.

[if] a flat library whose rekordbox has a folder is planned and applied [then] the folder row becomes kind folder and its lists sit under it, [else stop].
[if] a second plan after apply is not a no-op [then] the import would journal moves forever, [else stop].
[if] a rekordbox list with no Open DJ row, a parent that is not a folder, or a list already filed in Open DJ is moved [then] fail, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.shared.state.events import EventBus
from apps.shared.state.ingest.rekordbox_folders import RbTreeRow
from apps.shared.state.writer import StateWriter, compute_playlist_id
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write, rekordbox_folders
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("LIBORG-16489")

HEADERS = {"X-Undo-Session": "rb-folders-test"}
TREE = [
    RbTreeRow("10", "GET", None, True),
    RbTreeRow("11", "GET - warmup", "10", False),
    RbTreeRow("12", "GET - peak", "10", False),
    RbTreeRow("13", "Old Skool Classics", None, False),
    RbTreeRow("14", "Under a list", "13", False),
    RbTreeRow("15", "Filed elsewhere in Open DJ", "10", False),
    RbTreeRow("99", "Only in rekordbox", "10", False),
]


def _id(rb_id: str) -> str:
    return compute_playlist_id("rekordbox", rb_id)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    path = tmp_path / "state" / "state.db"
    path.parent.mkdir(parents=True)
    conn = state_db.open_rw(path)
    bus = EventBus()
    try:
        writer = StateWriter(conn, bus=bus, actor="test-seed")
        for row in TREE[:6]:
            writer.insert_playlist(
                playlist_id=_id(row.rb_id), name=row.name, vendor="rekordbox", vendor_pl_id=row.rb_id
            )
        writer.insert_playlist(playlist_id="mine", name="Mine", vendor="webui", vendor_pl_id="mine")
        writer.raw_conn.execute("UPDATE playlists SET kind = 'folder' WHERE playlist_id = 'mine'")
        writer.raw_conn.execute("UPDATE playlists SET parent_id = 'mine' WHERE playlist_id = ?", (_id("15"),))
        writer.raw_conn.commit()
        writer.close()
    finally:
        bus.close()
        conn.close()
    monkeypatch.setattr(rekordbox_folders, "_read_live_tree", lambda: list(TREE))
    app = create_app(
        backend=SqliteBackend(path),
        state_db_path=str(path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
    )
    with TestClient(app) as c:
        yield c
    playlist_write.close_store(app)


def _org(client: TestClient) -> dict[str, dict]:
    r = client.get("/api/v1/playlist-tree/organization")
    assert r.status_code == 200, r.text
    return {row["playlist_id"]: row for row in r.json()["rows"]}


def test_plan_then_apply_nests_the_folder_and_then_plans_nothing(client: TestClient) -> None:
    plan = client.get("/api/v1/rekordbox/folders/plan")
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["rekordbox_folders"] == 1
    assert [(m["playlist_id"], m["changes"]) for m in body["moves"]] == [
        (_id("10"), {"kind": "folder"}),
        (_id("11"), {"parent_id": _id("10")}),
        (_id("12"), {"parent_id": _id("10")}),
    ], "only the folder mark and its two lists; no row for a list missing in Open DJ or under a plain list"

    applied = client.post("/api/v1/rekordbox/folders/apply", headers=HEADERS)
    assert applied.status_code == 200, applied.text
    assert applied.json() == {"applied": [_id("10"), _id("11"), _id("12")], "skipped": []}

    org = _org(client)
    assert org[_id("10")]["kind"] == "folder"
    assert org[_id("11")]["parent_id"] == _id("10")
    assert org[_id("12")]["parent_id"] == _id("10")
    assert org[_id("14")]["parent_id"] is None
    assert org[_id("15")]["parent_id"] == "mine", "a list the owner filed in Open DJ stays where he put it"
    assert client.get("/api/v1/rekordbox/folders/plan").json()["is_noop"] is True


def test_apply_needs_an_undo_session(client: TestClient) -> None:
    assert client.post("/api/v1/rekordbox/folders/apply").status_code == 422
