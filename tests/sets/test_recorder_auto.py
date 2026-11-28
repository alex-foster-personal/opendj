"""Auto-REC settings behind GET and PUT /api/sets/recorder/auto (issue #10375).

[if] the auto-stop setting reads as defaults from a corrupt file, takes an out-of-range value, or does not persist under the sets root [then] a recording can run on silence for hours or stop when the DJ never asked, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.sets.recorder_auto import RECORDER_AUTO_FILE
from apps.sets.recorder_service import RecorderService
from tests.sets.conftest import mount_sets_router

pytestmark = pytest.mark.requirement("SETREC-15861")

URL = "/api/sets/recorder/auto"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    service = RecorderService(
        sets_root=tmp_path / "sets",
        db_path=tmp_path / "sets" / "sets.db",
        capture_enabled=False,
    )
    app = FastAPI()
    app.state.sets_recorder_service = service
    mount_sets_router(app)
    with TestClient(app) as test_client:
        yield test_client, service.sets_root


def test_with_no_file_get_returns_auto_stop_off(client: tuple[TestClient, Path]) -> None:
    """[if] no recorder-auto.json exists [then] GET returns silence_stop_min null, [else stop]."""
    http, root = client
    assert not (root / RECORDER_AUTO_FILE).exists()
    resp = http.get(URL)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"silence_stop_min": None}


def test_put_persists_under_the_sets_root_and_refuses_out_of_range(client: tuple[TestClient, Path]) -> None:
    """[if] PUT sends 10 [then] a later GET returns 10 and the file exists, and 0 or 241 answers 422 with the file unchanged, [else stop]."""
    http, root = client
    resp = http.put(URL, json={"silence_stop_min": 10})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"silence_stop_min": 10}
    path = root / RECORDER_AUTO_FILE
    assert json.loads(path.read_text(encoding="utf-8")) == {"silence_stop_min": 10}
    assert http.get(URL).json() == {"silence_stop_min": 10}

    stored = path.read_bytes()
    for bad in (0, 241):
        refused = http.put(URL, json={"silence_stop_min": bad})
        assert refused.status_code == 422, refused.text
        assert path.read_bytes() == stored
    assert http.get(URL).json() == {"silence_stop_min": 10}

    assert http.put(URL, json={"silence_stop_min": None}).json() == {"silence_stop_min": None}
    assert http.get(URL).json() == {"silence_stop_min": None}


def test_a_corrupt_file_answers_500_naming_it_never_the_defaults(client: tuple[TestClient, Path]) -> None:
    """[if] recorder-auto.json holds invalid JSON [then] GET answers 500 naming the file, never the defaults, [else stop]."""
    http, root = client
    root.mkdir(parents=True, exist_ok=True)
    (root / RECORDER_AUTO_FILE).write_text("{not json", encoding="utf-8")
    resp = http.get(URL)
    assert resp.status_code == 500, resp.text
    assert RECORDER_AUTO_FILE in resp.json()["detail"]
