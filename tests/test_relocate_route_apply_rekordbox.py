"""Relocate-files route contract tests (sibling of ``tests/test_relocate_route.py``)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.shared import paths as shared_paths
from apps.webui.server import rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.routes import relocate as relocate_routes
from tests.test_relocate_route_support import (
    _apply_body,
    _current_etag,
    _swap_candidate_after_mutation_guard_opens,
    _vendor_meta,
    pytestmark,  # noqa: F401 -- re-exported so this module carries the shared marks
)

pytest_plugins = ["tests.test_relocate_route_support"]


@pytest.mark.requirement("RECON-04")
def test_apply_rekordbox_verify_failure_restores_backup(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] post-commit verify fails [then] live db backup restores, [else stop]."""
    # A post-commit verify failure must restore the unique live-db backup.
    live_db = tmp_path / "master.db"
    original_db = b"original database bytes"
    live_db.write_bytes(original_db)
    content = SimpleNamespace(FolderPath=str(library["gone"]))

    class FakeRekordboxDatabase:
        opens = 0

        def __init__(self, path: str) -> None:
            assert path == str(live_db)
            type(self).opens += 1
            self._verify = type(self).opens > 1

        def get_content(self, ID: str):
            assert ID == "99"
            if self._verify:
                raise RuntimeError("forced verify read failure")
            return content

        def commit(self) -> None:
            live_db.write_bytes(b"mutated database bytes")

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda _: {"t-gone": _vendor_meta("99", library["gone"])},
    )
    monkeypatch.setattr(shared_paths, "REKORDBOX_LIVE_DB", live_db)
    monkeypatch.setattr(shared_paths, "DATA_DIR", tmp_path)
    monkeypatch.setitem(
        sys.modules,
        "pyrekordbox",
        SimpleNamespace(Rekordbox6Database=FakeRekordboxDatabase),
    )

    monkeypatch.setattr(relocate_routes, "_assert_rekordbox_not_running", lambda: None)
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=_apply_body(library, vendor_id="99"),
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 500
    assert r.json()["detail"]["code"] == "RELOCATE_WRITE_ROLLED_BACK"
    assert live_db.read_bytes() == original_db


@pytest.mark.requirement("RECON-04")
def test_apply_rekordbox_primary_close_failure_restores_committed_backup(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] primary close fails after commit [then] db backup restores, [else stop]."""
    # A successful commit followed by primary close failure must roll back.
    live_db = tmp_path / "master.db"
    original_db = b"original database bytes"
    live_db.write_bytes(original_db)
    content = SimpleNamespace(FolderPath=str(library["gone"]))

    class FakeRekordboxDatabase:
        opens = 0

        def __init__(self, path: str) -> None:
            assert path == str(live_db)
            type(self).opens += 1

        def get_content(self, ID: str):
            assert ID == "99"
            return content

        def commit(self) -> None:
            live_db.write_bytes(b"committed database bytes")

        def close(self) -> None:
            raise RuntimeError("forced primary close failure")

    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda _: {"t-gone": _vendor_meta("99", library["gone"])},
    )
    monkeypatch.setattr(shared_paths, "REKORDBOX_LIVE_DB", live_db)
    monkeypatch.setattr(shared_paths, "DATA_DIR", tmp_path)
    monkeypatch.setitem(
        sys.modules,
        "pyrekordbox",
        SimpleNamespace(Rekordbox6Database=FakeRekordboxDatabase),
    )

    monkeypatch.setattr(relocate_routes, "_assert_rekordbox_not_running", lambda: None)
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=_apply_body(library, vendor_id="99"),
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 500
    assert r.json()["detail"]["code"] == "RELOCATE_WRITE_ROLLED_BACK"
    assert FakeRekordboxDatabase.opens == 1
    assert live_db.read_bytes() == original_db


@pytest.mark.requirement("RECON-04")
def test_apply_rekordbox_postcommit_path_swap_restores_backup(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] candidate swaps during commit [then] db backup restores, [else stop]."""
    live_db = tmp_path / "master.db"
    live_db.write_bytes(b"original database bytes")
    committed = False
    content = SimpleNamespace(FolderPath=str(library["gone"]))

    class FakeRekordboxDatabase:
        def __init__(self, path: str) -> None:
            assert path == str(live_db)

        def get_content(self, ID: str):
            assert ID == "99"
            return content

        def commit(self) -> None:
            nonlocal committed
            committed = True
            live_db.write_bytes(b"mutated database bytes")
            replacement = library["candidate"].with_suffix(".commit-replacement")
            replacement.write_bytes(b"replacement during commit")
            replacement.replace(library["candidate"])

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda _: {"t-gone": _vendor_meta("99", library["gone"])},
    )
    monkeypatch.setattr(shared_paths, "REKORDBOX_LIVE_DB", live_db)
    monkeypatch.setattr(shared_paths, "DATA_DIR", tmp_path)
    monkeypatch.setitem(
        sys.modules,
        "pyrekordbox",
        SimpleNamespace(Rekordbox6Database=FakeRekordboxDatabase),
    )

    monkeypatch.setattr(relocate_routes, "_assert_rekordbox_not_running", lambda: None)
    body = _apply_body(library, vendor_id="99")
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=body,
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "RELOCATE_CANDIDATE_CHANGED"
    assert committed
    assert live_db.read_bytes() == b"original database bytes"


@pytest.mark.requirement("RECON-04")
def test_apply_rekordbox_rejects_swap_after_guard_open_without_commit(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] candidate swaps after guard open [then] rb apply 409s no commit, [else stop]."""
    live_db = tmp_path / "master.db"
    original_db = b"original database bytes"
    live_db.write_bytes(original_db)
    committed = False
    content = SimpleNamespace(FolderPath=str(library["gone"]))

    class FakeRekordboxDatabase:
        def __init__(self, path: str) -> None:
            assert path == str(live_db)

        def get_content(self, ID: str):
            assert ID == "99"
            return content

        def commit(self) -> None:
            nonlocal committed
            committed = True
            live_db.write_bytes(b"mutated database bytes")

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda _: {"t-gone": _vendor_meta("99", library["gone"])},
    )
    monkeypatch.setattr(shared_paths, "REKORDBOX_LIVE_DB", live_db)
    monkeypatch.setattr(shared_paths, "DATA_DIR", tmp_path)
    monkeypatch.setitem(
        sys.modules,
        "pyrekordbox",
        SimpleNamespace(Rekordbox6Database=FakeRekordboxDatabase),
    )

    monkeypatch.setattr(relocate_routes, "_assert_rekordbox_not_running", lambda: None)
    body = _apply_body(library, vendor_id="99")
    _swap_candidate_after_mutation_guard_opens(monkeypatch, library["candidate"])
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=body,
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "RELOCATE_CANDIDATE_CHANGED"
    assert not committed
    assert live_db.read_bytes() == original_db


@pytest.mark.requirement("RECON-04")
def test_apply_rekordbox_branch_503s_without_live_db(
    backend: InMemoryBackend,
    library: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """[if] vendor mapped but no live db [then] apply 503s cleanly, [else stop]."""
    # Vendor-mapped track: a cloud sandbox has no live rekordbox database,
    # so apply must 503 cleanly rather than silently no-op or crash.
    meta = rb_vendor.RbRowMeta(
        vendor_id="99",
        folder_path=str(library["gone"]),
        analysis_data_path=None,
        comment=None,
        genre=None,
        play_count=0,
    )
    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda stable_ids: {"t-gone": meta} if "t-gone" in stable_ids else {},
    )
    monkeypatch.setattr(shared_paths, "REKORDBOX_LIVE_DB", tmp_path / "no-such-master.db")
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as c:
        r = c.post(
            "/api/v1/relocate/t-gone/apply",
            json=_apply_body(library, vendor_id="99"),
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "REKORDBOX_DB_UNAVAILABLE"


# ----- rekordbox running-process guard (issue #12566) -------------------


class _RecordingRekordboxDatabase:
    """Fake live db that records every open and commit against one content row."""

    opens = 0
    commits = 0
    content: SimpleNamespace
    live_db: Path

    def __init__(self, path: str) -> None:
        """Count the open; the real class would lock the live db here."""
        assert path == str(type(self).live_db)
        type(self).opens += 1

    def get_content(self, ID: str) -> SimpleNamespace:
        """Return the single seeded djmdContent row."""
        assert ID == "99"
        return type(self).content

    def commit(self) -> None:
        """Mutate the on-disk bytes so a test can see a write happened."""
        type(self).commits += 1
        type(self).live_db.write_bytes(b"mutated database bytes")

    def close(self) -> None:
        """Nothing to release."""
        return


def _rekordbox_apply_env(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    probe: Any,
) -> tuple[TestClient, Path, type[_RecordingRekordboxDatabase]]:
    """Wire a vendor-mapped track, a tmp live db and a fake ``pgrep`` probe."""

    live_db = tmp_path / "master.db"
    live_db.write_bytes(b"original database bytes")
    db_cls = type(
        "FakeDb",
        (_RecordingRekordboxDatabase,),
        {
            "opens": 0,
            "commits": 0,
            "content": SimpleNamespace(FolderPath=str(library["gone"])),
            "live_db": live_db,
        },
    )
    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda _: {"t-gone": _vendor_meta("99", library["gone"])},
    )
    monkeypatch.setattr(shared_paths, "REKORDBOX_LIVE_DB", live_db)
    monkeypatch.setattr(shared_paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setitem(
        sys.modules,
        "pyrekordbox",
        SimpleNamespace(Rekordbox6Database=db_cls),
    )
    monkeypatch.setattr(relocate_routes.subprocess, "run", probe)
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    return TestClient(app), live_db, db_cls


def _pgrep(returncode: int, stdout: str = "") -> Any:
    """A ``subprocess.run`` stand-in answering the pgrep probe."""

    def _run(args: list[str], **_: Any) -> SimpleNamespace:
        assert args[0] == "pgrep"
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    return _run


def _assert_nothing_written(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    live_db: Path,
    db_cls: type[_RecordingRekordboxDatabase],
) -> None:
    """Neither the live rekordbox db nor the state layer changed; no backup made."""
    assert db_cls.opens == 0
    assert db_cls.commits == 0
    assert db_cls.content.FolderPath == str(library["gone"])
    assert live_db.read_bytes() == b"original database bytes"
    assert not (tmp_path / "data" / "reconcile" / "backups").exists()
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-04")
def test_apply_rekordbox_refuses_while_rekordbox_running(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] a rekordbox process is running [then] apply returns 409 REKORDBOX_RUNNING with zero writes, [else stop]."""
    client, live_db, db_cls = _rekordbox_apply_env(
        backend,
        library,
        tmp_path,
        monkeypatch,
        _pgrep(0, "4242 rekordbox\n"),
    )
    with client:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=_apply_body(library, vendor_id="99"),
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "REKORDBOX_RUNNING"
    _assert_nothing_written(backend, library, tmp_path, live_db, db_cls)


def _missing_pgrep(args: list[str], **_: Any) -> SimpleNamespace:
    """A probe whose binary is absent, as on a host without pgrep."""
    raise FileNotFoundError(args[0])


@pytest.mark.requirement("RECON-04")
@pytest.mark.parametrize(
    ("probe", "code"),
    [
        (_missing_pgrep, "REKORDBOX_PROCESS_CHECK_UNAVAILABLE"),
        (_pgrep(2), "REKORDBOX_PROCESS_CHECK_FAILED"),
    ],
    ids=["probe-missing", "probe-error-exit"],
)
def test_apply_rekordbox_fails_closed_when_process_probe_fails(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    probe: Any,
    code: str,
) -> None:
    """[if] the running-process probe fails [then] apply refuses with 503 and writes nothing, [else stop]."""
    client, live_db, db_cls = _rekordbox_apply_env(
        backend,
        library,
        tmp_path,
        monkeypatch,
        probe,
    )
    with client:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=_apply_body(library, vendor_id="99"),
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == code
    _assert_nothing_written(backend, library, tmp_path, live_db, db_cls)


@pytest.mark.requirement("RECON-04")
def test_apply_rekordbox_relocates_when_rekordbox_not_running(
    backend: InMemoryBackend,
    library: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] the probe finds no rekordbox [then] apply patches FolderPath and keeps a backup, [else stop]."""
    client, live_db, db_cls = _rekordbox_apply_env(
        backend,
        library,
        tmp_path,
        monkeypatch,
        _pgrep(1),
    )
    with client:
        r = client.post(
            "/api/v1/relocate/t-gone/apply",
            json=_apply_body(library, vendor_id="99"),
            headers={"If-Match": _current_etag(backend, "t-gone")},
        )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["target"] == "rekordbox"
    assert out["vendor_id"] == "99"
    assert db_cls.commits == 1
    assert db_cls.content.FolderPath == out["new_path"]
    assert Path(out["new_path"]) == library["candidate"].resolve()
    assert live_db.read_bytes() == b"mutated database bytes"
    assert Path(out["backup_path"]).read_bytes() == b"original database bytes"
