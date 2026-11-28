"""LIBM-53: delete a track in two additive tiers; the file goes to the trash, never unlinked.

[if] a delete skips a lower tier, skips confirm, touches a file it should not, unlinks or ignores a stale etag [then] fail, [else stop].

Every file here lives under pytest's tmp_path, and the trash is a FreeDesktop.org bin under
tmp_path or a fake macOS Trash call: HOME and XDG_DATA_HOME point there too, so no test can
reach a real trash.

Regression one-liners:
  - if delete_file without remove_from_collection writes anything then broken
  - if remove_from_collection alone touches the file then broken
  - if delete_file unlinks instead of moving to the trash then broken
  - if a stale If-Match deletes anything then broken
  - if a rekordbox-mapped file is trashed then broken
  - if a delete without confirm true touches anything then broken
  - if a trash the OS refuses still removes the row or moves the file then broken
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.opendj_cli import track_cli
from apps.shared.file_trash import MacTrash, Trash, TrashBin, TrashRefused, trash_bin_for
from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server import rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.routes.track_delete_file import get_trash_bin
from apps.webui.server.sqlite_backend import SqliteBackend

TRACK = "/api/v1/tracks/{}"
DELETE = "/api/v1/tracks/{}:delete"
ALL_TIERS = {"remove_from_collection": True, "delete_file": True, "confirm": True}
REMOVE_ONLY = {"remove_from_collection": True, "confirm": True}

pytestmark = pytest.mark.requirement("LIBM-13926")


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Two tracks with real files under tmp_path/music; HOME and XDG_DATA_HOME moved into tmp_path."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home" / "xdg"))
    music = tmp_path / "music"
    music.mkdir()
    db = tmp_path / "state" / "state.db"
    db.parent.mkdir()
    conn = state_db.open_rw(db)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test-seed")
    try:
        for stable_id in ("t-a", "t-b"):
            (music / f"{stable_id}.mp3").write_bytes(stable_id.encode())
            writer.upsert_track(
                stable_id=stable_id,
                stable_id_tier="inferred",
                title=stable_id,
                artists=["Artist"],
                album=None,
                isrc=None,
                duration_ms=180_000,
                file_path=str(music / f"{stable_id}.mp3"),
            )
    finally:
        writer.close()
        conn.close()
    return tmp_path


@pytest.fixture
def trash(library: Path) -> TrashBin:
    bin_ = trash_bin_for("linux", library / "trash-home", None)
    assert isinstance(bin_, TrashBin)
    return bin_


@pytest.fixture
def trash_choice(trash: TrashBin) -> list[Trash]:
    """The trash the app is served; a test swaps item 0 for a fake macOS Trash."""
    return [trash]


@pytest.fixture
def client(library: Path, trash_choice: list[Trash]) -> Iterator[TestClient]:
    db = library / "state" / "state.db"
    app = create_app(
        backend=SqliteBackend(db),
        state_db_path=str(db),
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    app.dependency_overrides[get_trash_bin] = lambda: trash_choice[0]
    with TestClient(app) as c:
        yield c


def _etag(client: TestClient, stable_id: str) -> str:
    r = client.get(TRACK.format(stable_id))
    assert r.status_code == 200, r.text
    return r.headers["ETag"]


def _deleted_at(library: Path, stable_id: str) -> str | None:
    conn = sqlite3.connect(str(library / "state" / "state.db"))
    try:
        return conn.execute("SELECT deleted_at FROM tracks WHERE stable_id = ?", (stable_id,)).fetchone()[0]
    finally:
        conn.close()


def _trashed(trash: TrashBin) -> list[str]:
    return sorted(p.name for p in trash.files_dir.iterdir()) if trash.files_dir.exists() else []


def _delete(client: TestClient, stable_id: str, body: dict[str, object]) -> httpx.Response:
    return client.post(DELETE.format(stable_id), json=body, headers={"If-Match": _etag(client, stable_id)})


def test_delete_file_without_remove_from_collection_is_422_and_touches_nothing(
    client: TestClient, library: Path, trash: TrashBin
) -> None:
    """[if] delete_file is set without remove_from_collection [then] 422 and the row and file are untouched, [else stop]."""
    r = _delete(client, "t-a", {"remove_from_collection": False, "delete_file": True, "confirm": True})

    assert r.status_code == 422, r.text
    assert r.json()["detail"]["code"] == "TRACK_DELETE_TIER_ORDER"
    assert _deleted_at(library, "t-a") is None
    assert (library / "music" / "t-a.mp3").read_bytes() == b"t-a"
    assert _trashed(trash) == []


def test_remove_from_collection_alone_soft_deletes_and_keeps_the_file(
    client: TestClient, library: Path, trash: TrashBin
) -> None:
    """[if] only remove_from_collection is set [then] the row is soft-deleted and the file is untouched, [else stop]."""
    r = _delete(client, "t-a", REMOVE_ONLY)

    assert r.status_code == 200, r.text
    assert r.json()["trash_path"] is None
    assert _deleted_at(library, "t-a") is not None
    assert (library / "music" / "t-a.mp3").read_bytes() == b"t-a"
    assert _trashed(trash) == []


def test_delete_file_moves_the_file_to_the_trash_and_names_it(
    client: TestClient, library: Path, trash: TrashBin
) -> None:
    """[if] delete_file is set [then] the file is moved into the trash dir, not unlinked, and the response names it, [else stop]."""
    r = _delete(client, "t-a", ALL_TIERS)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["trash_path"] == str(trash.files_dir / "t-a.mp3")
    assert Path(body["trash_path"]).read_bytes() == b"t-a"
    assert not (library / "music" / "t-a.mp3").exists()
    assert "tags_stripped" not in body
    assert _deleted_at(library, "t-a") is not None


def test_same_name_already_in_the_trash_gets_a_unique_name(client: TestClient, trash: TrashBin) -> None:
    """[if] a file with the same name is already in the trash [then] the new one gets a unique name and neither is lost, [else stop]."""
    trash.files_dir.mkdir(parents=True)
    (trash.files_dir / "t-a.mp3").write_bytes(b"older")

    r = _delete(client, "t-a", ALL_TIERS)

    assert r.status_code == 200, r.text
    assert r.json()["trash_path"] == str(trash.files_dir / "t-a 2.mp3")
    assert (trash.files_dir / "t-a.mp3").read_bytes() == b"older"
    assert (trash.files_dir / "t-a 2.mp3").read_bytes() == b"t-a"


def test_stale_if_match_is_412_and_touches_nothing(client: TestClient, library: Path, trash: TrashBin) -> None:
    """[if] the If-Match etag is stale [then] 412 and nothing is touched; no If-Match is 428, [else stop]."""
    stale = _etag(client, "t-a")
    assert client.patch(TRACK.format("t-a"), json={"rating": 3}, headers={"If-Match": stale}).status_code == 200

    r = client.post(DELETE.format("t-a"), json=ALL_TIERS, headers={"If-Match": stale})

    assert r.status_code == 412, r.text
    assert client.post(DELETE.format("t-a"), json=ALL_TIERS).status_code == 428
    assert _deleted_at(library, "t-a") is None
    assert (library / "music" / "t-a.mp3").exists()
    assert _trashed(trash) == []


@pytest.mark.requirement("LIBM-14825")
def test_the_strip_tags_tier_is_gone(client: TestClient, library: Path, trash: TrashBin) -> None:
    """[if] a caller still sends strip_tags [then] 422 and nothing is touched; delete_file needs no strip tick, [else stop]."""
    with_strip = _delete(client, "t-a", {**ALL_TIERS, "strip_tags": True})

    assert with_strip.status_code == 422, with_strip.text
    assert _deleted_at(library, "t-a") is None
    assert (library / "music" / "t-a.mp3").exists()
    assert _trashed(trash) == []

    direct = _delete(client, "t-a", ALL_TIERS)

    assert direct.status_code == 200, direct.text
    assert _trashed(trash) == ["t-a.mp3"]


@pytest.mark.requirement("LIBM-14825")
@pytest.mark.parametrize("confirm", [False, None])
def test_a_delete_without_confirm_true_is_422_and_touches_nothing(
    client: TestClient, library: Path, trash: TrashBin, confirm: bool | None
) -> None:
    """[if] confirm is false or missing [then] 422 and the row and file are untouched, [else stop]."""
    body: dict[str, object] = {"remove_from_collection": True, "delete_file": True}
    if confirm is not None:
        body["confirm"] = confirm

    r = _delete(client, "t-a", body)

    assert r.status_code == 422, r.text
    if confirm is False:
        assert r.json()["detail"]["code"] == "CONFIRM_REQUIRED"
    assert _deleted_at(library, "t-a") is None
    assert (library / "music" / "t-a.mp3").read_bytes() == b"t-a"
    assert _trashed(trash) == []


@pytest.mark.requirement("LIBM-14825")
def test_a_rekordbox_mapped_track_is_refused_and_its_file_stays(
    client: TestClient, library: Path, trash: TrashBin, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] delete_file targets a rekordbox-mapped track [then] 409 TRACK_DELETE_REKORDBOX_MAPPED, file and row untouched, [else stop]."""
    asked: list[list[str]] = []

    def _rb_meta(stable_ids: list[str], *, state_db_path: Path | None = None) -> dict[str, object]:
        asked.append(list(stable_ids))
        return {sid: object() for sid in stable_ids if sid == "t-a"}

    etag = _etag(client, "t-a")
    # Patched after the read: the track GET also asks rekordbox for artwork facts.
    monkeypatch.setattr(rb_vendor, "bulk_rb_meta", _rb_meta)

    r = client.post(DELETE.format("t-a"), json=ALL_TIERS, headers={"If-Match": etag})

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "TRACK_DELETE_REKORDBOX_MAPPED"
    assert ["t-a"] in asked
    assert (library / "music" / "t-a.mp3").read_bytes() == b"t-a"
    assert _deleted_at(library, "t-a") is None
    assert _trashed(trash) == []
    # Control: a track rekordbox does not own goes to the trash through the same route.
    assert _delete(client, "t-b", ALL_TIERS).status_code == 200
    assert _trashed(trash) == ["t-b.mp3"]


@pytest.mark.requirement("LIBM-14825")
def test_delete_file_on_macos_goes_through_the_trash_api_with_the_original_path(
    client: TestClient, library: Path, trash_choice: list[Trash], tmp_path: Path
) -> None:
    """[if] delete_file runs on macOS [then] the Trash API gets the original path and its result is the trash_path, [else stop]."""
    calls: list[Path] = []
    put_back_from = tmp_path / "home" / ".Trash" / "t-a.mp3"

    def _trash_item(path: Path) -> Path:
        calls.append(path)
        put_back_from.parent.mkdir(parents=True, exist_ok=True)
        path.rename(put_back_from)
        return put_back_from

    trash_choice[0] = MacTrash(trash_item=_trash_item)

    r = _delete(client, "t-a", ALL_TIERS)

    assert r.status_code == 200, r.text
    assert calls == [library / "music" / "t-a.mp3"]
    assert r.json()["trash_path"] == str(put_back_from)
    assert put_back_from.read_bytes() == b"t-a"
    assert _deleted_at(library, "t-a") is not None


@pytest.mark.requirement("LIBM-14825")
def test_a_trash_the_os_refuses_is_409_and_leaves_row_and_file(
    client: TestClient, library: Path, trash_choice: list[Trash]
) -> None:
    """[if] the macOS Trash API fails [then] 409 TRACK_TRASH_REFUSED, the row stays live and the file stays put, [else stop]."""

    def _refusing(path: Path) -> Path:
        raise TrashRefused(f"the macOS Trash refused {path}: the volume has no trash")

    trash_choice[0] = MacTrash(trash_item=_refusing)

    r = _delete(client, "t-a", ALL_TIERS)

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "TRACK_TRASH_REFUSED"
    assert (library / "music" / "t-a.mp3").read_bytes() == b"t-a"
    assert _deleted_at(library, "t-a") is None


def test_cli_delete_needs_yes_and_trashes_the_file(
    client: TestClient,
    library: Path,
    trash: TrashBin,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """[if] opendj track delete <id> delete-file yes runs [then] the file is trashed; no yes or a strip-tags word sends nothing, [else stop]."""

    class _Target:
        base_url = "http://engine.test"

    def _handler(request: httpx.Request) -> httpx.Response:
        forwarded = {k: v for k, v in request.headers.items() if k.lower() in ("if-match", "content-type")}
        served = client.request(
            request.method, request.url.raw_path.decode(), content=request.content, headers=forwarded
        )
        return httpx.Response(served.status_code, content=served.content, headers=dict(served.headers))

    monkeypatch.setattr(track_cli.api_cli, "resolve_backend_base_url", _Target)
    monkeypatch.setattr(
        track_cli,
        "engine_client",
        lambda base_url: httpx.Client(base_url=base_url, transport=httpx.MockTransport(_handler)),
    )

    assert track_cli.run(["delete", "t-b", "delete-file"], as_json=True) != 0
    assert track_cli.run(["delete", "t-b", "strip-tags", "delete-file", "yes"], as_json=True) != 0
    assert _deleted_at(library, "t-b") is None
    capsys.readouterr()
    assert track_cli.run(["delete", "t-b", "delete-file", "yes"], as_json=True) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["trash_path"] == str(trash.files_dir / "t-b.mp3")
    assert not (library / "music" / "t-b.mp3").exists()
