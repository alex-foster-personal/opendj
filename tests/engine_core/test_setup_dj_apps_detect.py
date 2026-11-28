"""GET /api/v1/setup/detect/dj-apps: which DJ-app libraries this machine holds.

Single-line intent:
  - [if] two app libraries under HOME do not read present with their counts, the rest absent [then] fail, [else stop].
  - [if] an unreadable Serato folder reads absent instead of denied with its path [then] fail, [else stop].
  - [if] a reader raising on a corrupt file touches any row but its own [then] fail, [else stop].
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.library_import import VENDORS
from apps.adapters.serato import SeratoAdapter
from apps.engine_core.setup.dj_apps import router
from apps.open_dj import OpenDjLibrary, Playlist, Track
from apps.shared import platform_paths
from tests.platform_capabilities import posix_permission_denial_supported

pytestmark = pytest.mark.requirement("DJIMPORT-15946")

_TRAKTOR = Path("Documents") / "Native Instruments" / "Traktor 4.0" / "collection.nml"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    target.mkdir()
    monkeypatch.setenv("HOME", str(target))
    # Composed from the real home at import time; point it into the temp home too.
    monkeypatch.setattr(platform_paths, "DJAY_LIVE_DB", target / "Music" / "djay" / "MediaLibrary.db")
    return target


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client


def _serato(home: Path) -> Path:
    tracks = tuple(
        Track(track_id=f"t{i}", file_path=f"Music/fixture/0{i}.mp3", title=f"Song {i}", artists=("A",))
        for i in (1, 2, 3)
    )
    library = OpenDjLibrary(
        version="0.1",
        tracks=tracks,
        playlists=(Playlist(name="warmup", track_ids=("t1", "t2")),),
    )
    target = home / "Music" / "_Serato_"
    SeratoAdapter().write(library, target)
    return target


def _traktor(home: Path, body: str | None = None) -> Path:
    nml = home / _TRAKTOR
    nml.parent.mkdir(parents=True)
    entries = "".join(
        f'<ENTRY TITLE="Song {i}" ARTIST="A"><LOCATION DIR="/:Music/:" FILE="{i}.mp3" '
        'VOLUME="Macintosh HD" VOLUMEID="abc"/></ENTRY>'
        for i in (1, 2)
    )
    playlists = (
        '<PLAYLISTS><NODE TYPE="FOLDER" NAME="$ROOT"><SUBNODES COUNT="2">'
        '<NODE TYPE="PLAYLIST" NAME="peak"><PLAYLIST ENTRIES="0" TYPE="LIST"></PLAYLIST></NODE>'
        '<NODE TYPE="PLAYLIST" NAME="close"><PLAYLIST ENTRIES="0" TYPE="LIST"></PLAYLIST></NODE>'
        "</SUBNODES></NODE></PLAYLISTS>"
    )
    nml.write_text(
        body
        if body is not None
        else '<?xml version="1.0" encoding="UTF-8"?><NML VERSION="19">'
        f'<COLLECTION ENTRIES="2">{entries}</COLLECTION>{playlists}</NML>',
        encoding="utf-8",
    )
    return nml


def _rows(client: TestClient) -> dict[str, dict]:
    response = client.get("/api/v1/setup/detect/dj-apps")
    assert response.status_code == 200, response.text
    rows = {row["vendor"]: row for row in response.json()["apps"]}
    assert sorted(rows) == sorted(VENDORS)
    return rows


def test_serato_and_traktor_present_with_counts_rest_absent(home: Path, client: TestClient) -> None:
    serato = _serato(home)
    nml = _traktor(home)

    rows = _rows(client)

    assert rows["serato"] == {
        "vendor": "serato",
        "path": str(serato),
        "status": "present",
        "tracks": 3,
        "playlists": 1,
        "error": None,
    }
    assert rows["traktor"] == {
        "vendor": "traktor",
        "path": str(nml),
        "status": "present",
        "tracks": 2,
        "playlists": 2,
        "error": None,
    }
    for vendor in set(VENDORS) - {"serato", "traktor"}:
        assert rows[vendor]["status"] == "absent", vendor
        assert rows[vendor]["tracks"] is None, vendor


@pytest.mark.skipif(
    not posix_permission_denial_supported(os.name, getattr(os, "geteuid", None)),
    reason="needs POSIX mode bits as non-root: Windows ignores chmod 000 and root reads it anyway",
)
def test_unreadable_serato_folder_is_denied_not_absent(home: Path, client: TestClient) -> None:
    serato = _serato(home)
    serato.chmod(0)
    try:
        rows = _rows(client)
    finally:
        serato.chmod(0o755)

    assert rows["serato"]["status"] == "denied"
    assert rows["serato"]["path"] is not None
    assert rows["serato"]["path"].startswith(str(serato))
    assert rows["serato"]["tracks"] is None


def test_corrupt_library_reports_error_on_its_row_only(home: Path, client: TestClient) -> None:
    serato = _serato(home)
    nml = _traktor(home, body="this is not an NML document")

    rows = _rows(client)

    traktor = rows["traktor"]
    assert traktor["status"] == "present"
    assert traktor["path"] == str(nml)
    assert traktor["error"]
    assert traktor["tracks"] is None
    assert traktor["playlists"] is None
    assert rows["serato"] == {
        "vendor": "serato",
        "path": str(serato),
        "status": "present",
        "tracks": 3,
        "playlists": 1,
        "error": None,
    }
