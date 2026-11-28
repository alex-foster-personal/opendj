"""Relocate-files route contract tests (sibling of ``tests/test_relocate_route.py``)."""

from __future__ import annotations

import os
import sys
from os import PathLike
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from apps.webui.server import rb_vendor
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.routes import relocate as relocate_routes
from apps.webui.server.routes.relocate import CandidateFile

from tests.test_relocate_route_support import (
    TRACK_SECONDS,
    _apply_body,
    _candidate_identity,
    _current_etag,
    _swap_candidate_after_mutation_guard_opens,
    _swap_candidate_after_scan,
    _vendor_meta,
    _write_wav,
    pytestmark,
)

pytest_plugins = ["tests.test_relocate_route_support"]

# ------------------------------------------------------------------ apply


@pytest.mark.requirement("RECON-04")
def test_apply_requires_confirm(client: TestClient, library: dict[str, Path]) -> None:
    """[if] confirm is false [then] apply 422s CONFIRM_REQUIRED, [else stop]."""
    r = client.post("/api/v1/relocate/t-gone/apply", json=_apply_body(library, confirm=False))
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "CONFIRM_REQUIRED"


@pytest.mark.requirement("RECON-04")
def test_apply_rejects_nonexistent_candidate_path(
    client: TestClient,
    library: dict[str, Path],
    tmp_path: Path,
) -> None:
    """[if] new_path missing on disk [then] apply 422s without write, [else stop]."""
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json={
            "new_path": str(tmp_path / "nope.mp3"),
            "expected_candidate_identity": "stale",
            "expected_original_path": str(library["gone"]),
            "expected_vendor_id": None,
            "confirm": True,
        },
        headers={"If-Match": _current_etag(client.app.state.backend, "t-gone")},
    )
    assert r.status_code == 422


@pytest.mark.requirement("RECON-04")
def test_apply_unknown_track_404(client: TestClient, library: dict[str, Path]) -> None:
    """[if] stable id unknown [then] apply 404s, [else stop]."""
    r = client.post(
        "/api/v1/relocate/nope/apply",
        json=_apply_body(library),
        headers={"If-Match": '"anything"'},
    )
    assert r.status_code == 404


@pytest.mark.requirement("RECON-04")
def test_apply_state_layer_requires_if_match(
    client: TestClient,
    library: dict[str, Path],
) -> None:
    """[if] If-Match missing [then] state apply 428s, [else stop]."""
    r = client.post("/api/v1/relocate/t-gone/apply", json=_apply_body(library))
    assert r.status_code == 428


@pytest.mark.requirement("RECON-04")
def test_apply_state_layer_patches_file_path(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] etag matches and path valid [then] state file_path updates, [else stop]."""
    etag = _current_etag(backend, "t-gone")
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=_apply_body(library),
        headers={"If-Match": etag},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["target"] == "state"
    assert body["new_path"] == str(library["candidate"])
    assert backend.get_track("t-gone").file_path == str(library["candidate"])


@pytest.mark.requirement("RECON-04")
def test_apply_state_layer_stale_etag_conflicts(
    client: TestClient,
    library: dict[str, Path],
) -> None:
    """[if] If-Match stale [then] state apply 409s, [else stop]."""
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=_apply_body(library),
        headers={"If-Match": '"stale-etag"'},
    )
    assert r.status_code == 409


@pytest.mark.requirement("RECON-04")
def test_apply_rejects_path_outside_music_roots(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
) -> None:
    """[if] candidate outside roots [then] apply 422s and no write, [else stop]."""
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"x")
    body = _apply_body(library)
    body["new_path"] = str(outside)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "CANDIDATE_PATH_OUTSIDE_MUSIC_ROOTS"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_rejects_dataless_stub_candidate(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] candidate is a dataless stub [then] apply 422s on Darwin, [else stop]."""
    # iCloud-style sparse stubs must not become the new FolderPath.
    import os
    import sys

    stub = library["candidate"].with_name("dataless-stub.mp3")
    with open(stub, "wb") as handle:
        handle.truncate(1_048_576)
    if os.stat(stub).st_blocks != 0:
        pytest.skip("filesystem does not support sparse files; cannot mimic a placeholder")
    if sys.platform != "darwin":
        pytest.skip("dataless gate is Darwin-scoped")
    body = _apply_body(library)
    body["new_path"] = str(stub)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "CANDIDATE_PATH_NOT_MATERIALISED"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_rejects_final_component_symlink(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] candidate path is a symlink [then] apply 422s unsafe, [else stop]."""
    symlink = library["candidate"].with_name("linked-track.mp3")
    symlink.symlink_to(library["candidate"])
    body = _apply_body(library)
    body["new_path"] = str(symlink)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "CANDIDATE_PATH_UNSAFE"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_candidate_guard_closes_fd_when_music_root_resolution_is_denied(
    library: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] root resolve denies [then] guard closes opened fd, [else stop]."""
    from apps.webui.server.routes import relocate as relocate_routes

    music_root = library["candidate"].parent
    original_resolve = Path.resolve
    original_open = relocate_routes.os.open
    original_close = relocate_routes.os.close
    opened: list[int] = []
    closed: list[int] = []

    def _resolve(self: Path, strict: bool = False) -> Path:
        if self == music_root:
            raise PermissionError("forced root resolution denial")
        return original_resolve(self, strict=strict)

    def _open(
        path: str | bytes | PathLike[str] | PathLike[bytes],
        flags: int,
        mode: int = 0o777,
    ) -> int:
        descriptor = original_open(path, flags, mode)
        opened.append(descriptor)
        return descriptor

    def _close(descriptor: int) -> None:
        closed.append(descriptor)
        original_close(descriptor)

    monkeypatch.setattr(Path, "resolve", _resolve)
    monkeypatch.setattr(relocate_routes.os, "open", _open)
    monkeypatch.setattr(relocate_routes.os, "close", _close)
    with pytest.raises(HTTPException) as raised:
        relocate_routes._open_candidate_file(str(library["candidate"]))
    assert raised.value.detail["code"] == "CANDIDATE_PATH_UNSAFE"
    assert opened
    assert closed == opened


@pytest.mark.requirement("RECON-04")
def test_apply_rejects_stale_recorded_path(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] expected original path stale [then] apply 409s unchanged, [else stop]."""
    body = _apply_body(library)
    body["expected_original_path"] = "/stale/path.mp3"
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "RELOCATE_TARGET_CHANGED"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_rejects_changed_vendor_mapping(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] vendor mapping changed [then] apply 409s unchanged, [else stop]."""
    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda _: {"t-gone": _vendor_meta("new-vendor", library["gone"])},
    )
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=_apply_body(library, vendor_id="old-vendor"),
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "RELOCATE_VENDOR_MAPPING_CHANGED"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_state_rejects_candidate_swap_before_mutation(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] candidate swaps after scan [then] apply 409s unchanged, [else stop]."""
    body = _apply_body(library)
    _swap_candidate_after_scan(monkeypatch, library["candidate"])
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "RELOCATE_CANDIDATE_CHANGED"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_state_rejects_swap_after_guard_open_without_persisting(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] candidate swaps after guard open [then] apply 409s unchanged, [else stop]."""
    body = _apply_body(library)
    _swap_candidate_after_mutation_guard_opens(monkeypatch, library["candidate"])
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "RELOCATE_CANDIDATE_CHANGED"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_state_postcheck_mismatch_rolls_back_published_update(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] candidate swaps after precheck [then] state write rolls back, [else stop]."""
    # A swap after the precheck must undo the state mutation on postcheck.
    from apps.webui.server.routes import relocate as relocate_routes
    from apps.webui.server.routes.relocate import CandidateFile

    body = _apply_body(library)
    original_assert = relocate_routes._assert_candidate_path_identity
    checks = 0

    def _check_then_swap(candidate: CandidateFile, descriptor: int, expected_identity: str) -> None:
        nonlocal checks
        original_assert(candidate, descriptor, expected_identity)
        checks += 1
        if checks == 1:
            replacement = library["candidate"].with_suffix(".postcheck-replacement")
            replacement.write_bytes(b"replacement before postcheck")
            replacement.replace(library["candidate"])

    monkeypatch.setattr(
        relocate_routes,
        "_assert_candidate_path_identity",
        _check_then_swap,
    )
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 409
    assert checks == 1
    assert backend.get_track("t-gone").file_path == str(library["gone"])


# ------------------------------------------------- listed candidate identity


def _listed_apply_body(client: TestClient) -> dict[str, object]:
    """Build an apply body from the GET candidates listing, as the UI does."""
    listing = client.get("/api/v1/relocate/candidates/t-gone").json()
    candidate = listing["candidates"][0]
    return {
        "new_path": candidate["path"],
        "expected_candidate_identity": candidate["identity_token"],
        "expected_original_path": listing["original_path"],
        "expected_vendor_id": listing["vendor_id"],
        "confirm": True,
    }


@pytest.mark.requirement("RECON-04")
def test_apply_rejects_listed_candidate_rewritten_before_apply(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] a listed candidate is rewritten before apply [then] apply 409s RELOCATE_CANDIDATE_CHANGED unpersisted, [else stop]."""
    body = _listed_apply_body(client)
    _write_wav(library["candidate"], TRACK_SECONDS * 2)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 409, "if a changed identity applies then a different file is adopted"
    assert r.json()["detail"]["code"] == "RELOCATE_CANDIDATE_CHANGED"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
@pytest.mark.parametrize("make_unreadable", ["deleted", "no_read_permission"])
def test_apply_rejects_listed_candidate_unreadable_before_apply(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
    make_unreadable: str,
) -> None:
    """[if] a listed candidate is gone or unreadable at apply [then] apply 422s unpersisted, [else stop]."""
    if make_unreadable == "no_read_permission" and hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root ignores file read permissions")
    body = _listed_apply_body(client)
    candidate = library["candidate"]
    if make_unreadable == "deleted":
        candidate.unlink()
    else:
        candidate.chmod(0)
    try:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=body,
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    finally:
        if candidate.exists():
            candidate.chmod(0o644)
    assert r.status_code == 422, "if an unreadable candidate applies then a dead path is recorded"
    assert r.json()["detail"]["code"] in {
        "CANDIDATE_PATH_NOT_MATERIALISED",
        "CANDIDATE_PATH_NOT_FOUND",
        "CANDIDATE_PATH_UNSAFE",
    }
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_adopts_listed_candidate_when_identity_still_matches(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] the listed identity still matches at apply [then] the stored path changes, [else stop]."""
    body = _listed_apply_body(client)
    assert body["expected_candidate_identity"] == _candidate_identity(library["candidate"])
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=body,
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 200, "if a matching identity is refused then relocate never succeeds"
    assert r.json()["new_path"] == str(library["candidate"])
    assert backend.get_track("t-gone").file_path == str(library["candidate"])
