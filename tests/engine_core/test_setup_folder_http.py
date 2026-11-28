"""Setup folder detect/import HTTP endpoints."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.engine_core.setup import detect, importer
from apps.engine_core.setup.schemas import MAX_IMPORT_FOLDERS
from apps.shared import fs_access
from tests.engine_core.availability_test_support import data_dir  # noqa: F401
from tests.engine_core.setup_folder_test_support import (  # noqa: F401
    API,
    _CAN_TEST_PERMISSION_DENIAL,
    _emit_sink,
    _write_wav,
    client,
    library,
    unreadable,
)

# ----- the endpoints ------------------------------------------------------


def test_detect_folder_counts_what_is_there(client: TestClient, library: Path) -> None:
    body = client.get(f"{API}/detect/folder", params={"path": str(library)}).json()
    assert body["readable"] is True
    assert body["denied"] is False
    assert body["audio_files"] == 3
    assert len(body["sample"]) == 3


@pytest.mark.requirement("SETUP-17")
def test_detect_folder_strips_trailing_slash(client: TestClient, library: Path) -> None:
    """[if] detect gets a trailing slash [then] path is canonical, [else stop]."""
    body = client.get(f"{API}/detect/folder", params={"path": f"{library}/"}).json()
    assert body["path"] == str(library)


@pytest.fixture
def trailing_space_volume(tmp_path: Path) -> Path:
    """A folder named like a real stick, 'SSK Drive ' with its trailing space.

    macOS mounts that volume at '/Volumes/SSK Drive ', and the space is part
    of the path: without it the path names nothing.
    """
    root = tmp_path / "SSK Drive "
    _write_wav(root / "Contents" / "one.wav")
    return root


@pytest.mark.requirement("USBPLAY-6362")
def test_folder_import_keeps_a_trailing_space_in_a_volume_name(client: TestClient, trailing_space_volume: Path) -> None:
    """[if] a USB volume name ends in a space [then] import queues it verbatim, [else stop]."""
    assert not Path(str(trailing_space_volume).rstrip()).exists()  # the stripped name is a different, absent path
    response = client.post(f"{API}/import/folder", json={"folders": [str(trailing_space_volume)]})
    assert response.status_code == 202, response.text
    assert response.json()["payload"]["roots"] == [str(trailing_space_volume)]


@pytest.mark.requirement("USBPLAY-6362")
def test_detect_folder_keeps_a_trailing_space_in_a_volume_name(client: TestClient, trailing_space_volume: Path) -> None:
    """[if] detect gets a path ending in a space [then] it scans that exact folder, [else stop]."""
    body = client.get(f"{API}/detect/folder", params={"path": str(trailing_space_volume)}).json()
    assert body["path"] == str(trailing_space_volume)
    assert body["exists"] is True
    assert body["audio_files"] == 1


@pytest.mark.requirement("USBPLAY-6362")
def test_folder_import_still_strips_a_trailing_slash_after_a_trailing_space(
    client: TestClient, trailing_space_volume: Path
) -> None:
    """[if] '/Volumes/SSK Drive /' is posted [then] the slash goes, the space stays, [else stop]."""
    response = client.post(f"{API}/import/folder", json={"folders": [f"{trailing_space_volume}/"]})
    assert response.status_code == 202, response.text
    assert response.json()["payload"]["roots"] == [str(trailing_space_volume)]


@pytest.mark.requirement("SETUP-17")
def test_folder_import_rejects_duplicate_normalized_paths(client: TestClient, library: Path) -> None:
    """[if] folders differ only by trailing slash [then] 422 duplicate, [else stop]."""
    response = client.post(
        f"{API}/import/folder",
        json={"folders": [f"{library}/", str(library)]},
    )
    assert response.status_code == 422, response.text


@pytest.mark.requirement("SETUP-17")
def test_folder_import_accepts_multiple_roots(client: TestClient, tmp_path: Path, data_dir: Path) -> None:
    """[if] two library roots are posted [then] job carries both, [else stop]."""
    first = tmp_path / "library-a"
    second = tmp_path / "library-b"
    _write_wav(first / "one.wav")
    _write_wav(second / "two.wav")
    response = client.post(
        f"{API}/import/folder",
        json={"folders": [str(first), str(second)]},
    )
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["payload"]["mode"] == "folder"
    assert job["payload"]["roots"] == [str(first), str(second)]
    assert job["payload"]["data_dir"] == str(data_dir)


@pytest.mark.skipif(
    not _CAN_TEST_PERMISSION_DENIAL,
    reason="platform cannot create a real chmod-based permission denial",
)
def test_detect_folder_never_reports_a_count_for_a_denied_folder(client: TestClient, unreadable: Path) -> None:
    """0 here would be a fabrication; `denied` is what makes it readable as one."""
    body = client.get(f"{API}/detect/folder", params={"path": str(unreadable)}).json()
    assert body["denied"] is True
    assert body["readable"] is False
    assert body["audio_files"] == 0
    assert body["sample"] == []
    assert "System Settings" in body["how_to_grant"]


def test_detect_folder_on_a_missing_path_is_not_a_denial(client: TestClient, tmp_path: Path) -> None:
    body = client.get(f"{API}/detect/folder", params={"path": str(tmp_path / "gone")}).json()
    assert body["exists"] is False
    assert body["denied"] is False


def test_folder_import_enqueues_a_folder_mode_job(client: TestClient, library: Path, data_dir: Path) -> None:
    response = client.post(f"{API}/import/folder", json={"folders": [str(library)]})
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["payload"]["mode"] == "folder"
    assert job["payload"]["roots"] == [str(library)]
    assert job["payload"]["data_dir"] == str(data_dir)


def test_folder_import_starts_on_a_folder_still_on_its_consent_dialog(
    client: TestClient, library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The import waits for the dialog, so its preflight must not refuse it (Codex on #6825)."""
    release = threading.Event()
    real = fs_access.probe_readable

    def _held(path: Path) -> fs_access.AccessProbe:
        if path == library:
            release.wait(30)
        return real(path)

    monkeypatch.setattr(fs_access, "probe_readable", _held)
    try:
        response = client.post(f"{API}/import/folder", json={"folders": [str(library)]})
        assert response.status_code == 202, response.text
        assert response.json()["payload"]["roots"] == [str(library)]
    finally:
        release.set()
        with fs_access._IN_FLIGHT_LOCK:
            fs_access._IN_FLIGHT.clear()


@pytest.mark.skipif(
    not _CAN_TEST_PERMISSION_DENIAL,
    reason="platform cannot create a real chmod-based permission denial",
)
def test_folder_import_refuses_a_denied_folder_with_403_and_instructions(client: TestClient, unreadable: Path) -> None:
    response = client.post(f"{API}/import/folder", json={"folders": [str(unreadable)]})
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail["code"] == detect.CODE_ACCESS_DENIED
    assert "System Settings" in detail["message"]


def test_folder_import_refuses_a_missing_folder(client: TestClient, tmp_path: Path) -> None:
    response = client.post(f"{API}/import/folder", json={"folders": [str(tmp_path / "gone")]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == detect.CODE_REKORDBOX_NOT_FOUND


def test_folder_import_refuses_a_path_that_answered_with_an_error(client: TestClient, tmp_path: Path) -> None:
    """A root that answered (not a directory) is refused, not waited on as pending (#6825)."""
    not_a_folder = tmp_path / "notes.txt"
    not_a_folder.write_text("x")
    response = client.post(f"{API}/import/folder", json={"folders": [str(not_a_folder)]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == detect.CODE_REKORDBOX_NOT_FOUND


def test_folder_import_refuses_more_folders_than_it_will_probe(client: TestClient, tmp_path: Path) -> None:
    """Each named folder gets its own probe thread, so the request is bounded (Codex on #6825)."""
    too_many = [str(tmp_path / f"f{index}") for index in range(MAX_IMPORT_FOLDERS + 1)]
    assert client.post(f"{API}/import/folder", json={"folders": too_many}).status_code == 422
    # Control: exactly the cap passes validation and reaches the probe (all missing: 409).
    at_cap = too_many[:MAX_IMPORT_FOLDERS]
    assert client.post(f"{API}/import/folder", json={"folders": at_cap}).status_code == 409


def test_folder_import_needs_at_least_one_folder(client: TestClient) -> None:
    assert client.post(f"{API}/import/folder", json={"folders": []}).status_code == 422


def test_folder_import_rejects_an_empty_string_at_the_input_layer(
    client: TestClient,
) -> None:
    """A blank entry is malformed input, not a folder that happens to be
    absent -- it must be refused at the schema boundary, before any probe
    or job-payload code runs."""
    response = client.post(f"{API}/import/folder", json={"folders": [""]})
    assert response.status_code == 422, response.text


def test_folder_import_rejects_a_relative_path_at_the_input_layer(
    client: TestClient,
) -> None:
    """A relative path is malformed input; it must not fall through to the
    'folder not found' access check, which answers a different question."""
    response = client.post(f"{API}/import/folder", json={"folders": ["relative/path"]})
    assert response.status_code == 422, response.text


def test_folder_import_refuses_the_filesystem_root(client: TestClient) -> None:
    """A root walk is unbounded, so it must fail before a job is enqueued."""
    response = client.post(f"{API}/import/folder", json={"folders": ["/"]})
    assert response.status_code == 400
    assert "filesystem root" in response.json()["detail"]["message"]


def test_status_carries_the_folder_stage_list(client: TestClient) -> None:
    """The wizard renders whichever stage list applies, never a hardcoded one."""
    assert client.get(f"{API}/status").json()["folder_stages"] == [
        "detect",
        "scan",
        "ingest",
    ]


def test_status_renders_a_folder_outcome_as_a_folder_outcome(client: TestClient, library: Path, data_dir: Path) -> None:
    """Dispatched on `kind`, so a folder import is not read as a rekordbox one."""
    _sink, emit = _emit_sink()
    importer.run_folder_import(data_dir, emit=emit, roots=[library])
    last = client.get(f"{API}/status").json()["last_import"]
    assert last["kind"] == "folder"
    assert last["tracks_without_analysis"] == 3


def test_folder_import_reports_unplayable_files_in_last_import(
    client: TestClient, data_dir: Path, tmp_path: Path
) -> None:
    """[if] valid wav and zero-byte wav [then] one track and rejected counter [else stop]."""
    root = tmp_path / "mixed"
    root.mkdir()
    _write_wav(root / "valid.wav")
    (root / "zero-bytes.wav").write_bytes(b"")
    _sink, emit = _emit_sink()
    outcome = importer.run_folder_import(data_dir, emit=emit, roots=[root])
    assert outcome.tracks_written == 1
    assert outcome.files_rejected_unplayable >= 1
    last = client.get(f"{API}/status").json()["last_import"]
    assert last["files_rejected_unplayable"] >= 1
    assert last["tracks_written"] == 1
    assert any(
        row["reason"] == "empty file" and row["path"].endswith("zero-bytes.wav")
        for row in last.get("unplayable_rejections", [])
    )


def test_permissions_reports_every_probed_root(client: TestClient) -> None:
    body = client.get(f"{API}/permissions").json()
    assert isinstance(body["all_readable"], bool)
    assert len(body["roots"]) >= 1
    assert "System Settings" in body["how_to_grant"]
    for probe in body["roots"]:
        assert set(probe) == {
            "path",
            "exists",
            "readable",
            "denied",
            "detail",
            "pending",
        }
