"""POST /ingest/upload stages a multi-file request all-or-nothing (issue #12295).

Hermetic: the inbox and the state.db reader point at tmp paths, the state.db
is made by the real state-layer migrations, and every upload is a real WAV.

Regression lines:
  - if a later colliding file leaves an earlier file of the request staged then broken
  - if a later empty or rejected file leaves an earlier file or a new folder behind then broken
  - if a valid multi-file request does not stage every file then broken
"""

from __future__ import annotations

import hashlib
import io
import sqlite3
import struct
import wave
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state.db import open_rw as open_state_rw
from apps.webui.server.routes import ingest as ingest_mod
from apps.webui.server.routes import ingest_upload as ingest_upload_mod

UPLOAD = "/api/v1/ingest/upload"


def _wav_bytes(seconds: float = 1.0, rate: int = 8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack("<h", 0) * int(seconds * rate))
    return buffer.getvalue()


@pytest.fixture
def inbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state_db = tmp_path / "data" / "state" / "state.db"
    open_state_rw(state_db).close()
    monkeypatch.setattr(ingest_mod, "INGEST_INBOX", tmp_path / "_ingest")
    monkeypatch.setattr(ingest_mod, "open_ro", lambda: sqlite3.connect(state_db))
    return tmp_path / "_ingest"


@pytest.fixture
def client(inbox: Path) -> TestClient:
    app = FastAPI()
    app.include_router(ingest_upload_mod.router, prefix="/api/v1")
    return TestClient(app)


def _snapshot(root: Path) -> dict[str, str]:
    """Every path under ``root`` with a hash of its bytes (directories map to '/')."""
    if not root.exists():
        return {}
    return {
        path.relative_to(root).as_posix(): ("/" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest())
        for path in sorted(root.rglob("*"))
    }


def _post(client: TestClient, batch: str, files: list[tuple[str, bytes]]):
    return client.post(
        UPLOAD,
        files=[("files", (name, payload, "audio/wav")) for name, payload in files],
        data={"batch": batch},
    )


@pytest.mark.requirement("LIBM-14698")
@pytest.mark.parametrize("already", ["staged by an earlier request", "named twice in this request"])
def test_a_later_colliding_file_leaves_nothing_of_the_request_staged(
    client: TestClient, inbox: Path, already: str
) -> None:
    """[if] a later file of one upload collides with a staged name [then] 409 and the batch is byte-identical to before, [else stop]."""
    files = [("first.wav", _wav_bytes(1.0)), ("sub/second.wav", _wav_bytes(1.5)), ("taken.wav", _wav_bytes(2.0))]
    if already == "staged by an earlier request":
        assert _post(client, "b1", [("taken.wav", _wav_bytes(0.5))]).status_code == 200
    elif already == "named twice in this request":
        files.insert(1, ("taken.wav", _wav_bytes(0.5)))
    before = _snapshot(inbox)

    response = _post(client, "b1", files)

    assert response.status_code == 409, response.text
    assert _snapshot(inbox) == before, "if an earlier file of a refused upload stays staged then broken"


@pytest.mark.requirement("LIBM-14698")
@pytest.mark.parametrize(
    ("bad_name", "bad_bytes", "status"),
    [
        ("empty.wav", b"", 422),
        ("notes.txt", b"not audio", 422),
        ("damaged.wav", b"RIFF" + b"\x00" * 64, 422),
    ],
)
def test_a_later_empty_or_rejected_file_leaves_the_destination_as_it_was(
    client: TestClient, inbox: Path, bad_name: str, bad_bytes: bytes, status: int
) -> None:
    """[if] a later file of one upload is empty or rejected [then] the batch, its folders included, is as before, [else stop]."""
    assert _post(client, "b2", [("kept.wav", _wav_bytes(0.5))]).status_code == 200
    before = _snapshot(inbox)

    response = _post(
        client, "b2", [("first.wav", _wav_bytes(1.0)), ("new-dir/second.wav", _wav_bytes(1.5)), (bad_name, bad_bytes)]
    )

    assert response.status_code == status, response.text
    assert _snapshot(inbox) == before, "if a refused upload leaves a file or a folder behind then broken"
    first = _post(client, "b3", [("first.wav", _wav_bytes(1.0)), (bad_name, bad_bytes)])
    assert first.status_code == status
    assert not (inbox / "b3").exists(), "if a refused upload leaves a new batch folder behind then broken"


@pytest.mark.requirement("LIBM-14698")
def test_a_valid_multi_file_upload_stages_every_file(client: TestClient, inbox: Path) -> None:
    """[if] every file of one upload is valid and unique [then] each is staged under its name and no temp is left, [else stop]."""
    payloads = {"first.wav": _wav_bytes(1.0), "sub/second.wav": _wav_bytes(1.5), "third.wav": _wav_bytes(2.0)}

    response = _post(client, "b4", list(payloads.items()))

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [r["filename"] for r in results] == list(payloads)
    assert [r["verdict"] for r in results] == ["new", "new", "new"]
    for result in results:
        assert Path(result["staged_path"]).read_bytes() == payloads[result["filename"]]
    assert sorted(_snapshot(inbox / "b4")) == ["first.wav", "sub", "sub/second.wav", "third.wav"]
