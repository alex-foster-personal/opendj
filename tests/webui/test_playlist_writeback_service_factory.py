"""[if] the production factory writes live [then] it opens the checked target and closes the bound mapping connection [else stop]."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest

from apps.smartlists.playlist_writeback import WritebackService, WritebackUnavailable
from tests.webui.playlist_writeback_service_support import _assert_connection_closed

# This module exercises live-write MECHANICS against tmp fixtures, so it runs
# with the one-way rekordbox import gate ON (root conftest reads the marker).
# It never touches a real rekordbox target.
pytestmark = [pytest.mark.rekordbox_writeback, pytest.mark.rb_parity]


def test_wrong_target_path_is_refused_by_production_factory(monkeypatch, tmp_path) -> None:
    from apps.smartlists import playlist_writeback as module

    monkeypatch.setattr(module.paths, "REKORDBOX_LIVE_DB", tmp_path / "live.db")
    with (
        pytest.raises(ValueError, match="refusing target"),
        module.default_writer_factory("rekordbox", "live", tmp_path / "working.db"),
    ):
        pass


def test_production_factory_refuses_unowned_mapping_state(monkeypatch, tmp_path) -> None:
    from apps.smartlists import playlist_writeback as module

    target_path = tmp_path / "MediaLibrary.db"
    target_path.touch()
    monkeypatch.setattr(module.paths, "DJAY_LIVE_DB", target_path)
    with (
        pytest.raises(WritebackUnavailable, match="mapping state database ownership"),
        module.default_writer_factory("djay", "live", target_path),
    ):
        pass


def test_production_factory_opens_the_checked_target_not_the_requested_link(
    monkeypatch,
    tmp_path,
) -> None:
    """A link to the live target passes the check; the writer must open what was checked,
    so retargeting the link after the check cannot redirect the write. The real
    build_djay_writer runs: the yielded writer's own path is the evidence."""
    from apps.shared.state import db as state_db
    from apps.smartlists import playlist_writeback as module
    from apps.smartlists.djay_writer import DjayPlaylistWriter

    state_path = tmp_path / "state.db"
    with state_db.connect_rw(state_path):
        pass
    target_path = tmp_path / "MediaLibrary.db"
    target_path.touch()
    link_path = tmp_path / "link.db"
    link_path.symlink_to(target_path)
    monkeypatch.setattr(module.paths, "DJAY_LIVE_DB", target_path)

    with module.default_writer_factory("djay", "live", link_path, state_db_path=state_path) as writer:
        assert isinstance(writer, DjayPlaylistWriter)
        assert writer.djay_db_path == target_path.resolve()
        assert writer.djay_db_path != link_path


def test_service_closes_real_bound_mapping_connection_after_success(
    monkeypatch,
    tmp_path,
) -> None:
    """A successful request releases its exact backend-owned mapping DB."""
    from apps.shared.state import db as state_db
    from apps.shared.state import paths as state_paths
    from apps.smartlists import playlist_writeback as module

    state_path = tmp_path / "custom-state.db"
    decoy_path = tmp_path / "default-state.db"
    for path, vendor_id in ((state_path, "custom-a"), (decoy_path, "decoy-a")):
        with state_db.connect_rw(path) as connection:
            connection.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, created_at, updated_at) "
                "VALUES ('a', 'inferred', 't', 't')"
            )
            connection.execute(
                "INSERT INTO track_vendor_ids (stable_id, vendor, vendor_id) VALUES ('a', 'djay', ?)",
                (vendor_id,),
            )

    target_path = tmp_path / "MediaLibrary.db"
    target_path.touch()
    monkeypatch.setattr(state_paths, "STATE_DB", decoy_path)
    monkeypatch.setattr(module.paths, "DJAY_LIVE_DB", target_path)

    opened_connections: list[sqlite3.Connection] = []
    mapping_paths: list[Path] = []
    bound_factory = module.bind_default_writer_factory(state_path)

    @contextmanager
    def observing_factory(vendor, target_mode, requested_target_path):
        with bound_factory(vendor, target_mode, requested_target_path) as writer:
            assert writer is not None
            opened_connections.append(writer.state_conn)
            mapping_path = writer.state_conn.execute("PRAGMA database_list").fetchone()[2]
            mapping_paths.append(Path(mapping_path).resolve())
            assert (
                writer.state_conn.execute("SELECT vendor_id FROM track_vendor_ids WHERE stable_id = 'a'").fetchone()[0]
                == "custom-a"
            )
            yield writer

    service = WritebackService(writer_factory=observing_factory)
    capability = service.capability("djay")

    assert capability.available
    assert mapping_paths == [state_path.resolve()]
    assert len(opened_connections) == 1
    _assert_connection_closed(opened_connections[0])


def test_service_closes_real_bound_mapping_connection_after_exception(
    monkeypatch,
    tmp_path,
) -> None:
    """A vendor read failure releases mapping state without relying on GC."""
    from apps.shared.state import db as state_db
    from apps.smartlists import playlist_writeback as module

    state_path = tmp_path / "state.db"
    with state_db.connect_rw(state_path):
        pass
    target_path = tmp_path / "MediaLibrary.db"
    target_path.touch()
    monkeypatch.setattr(module.paths, "DJAY_LIVE_DB", target_path)

    opened_connections: list[sqlite3.Connection] = []
    bound_factory = module.bind_default_writer_factory(state_path)

    @contextmanager
    def observing_factory(vendor, target_mode, requested_target_path):
        with bound_factory(vendor, target_mode, requested_target_path) as writer:
            assert writer is not None
            opened_connections.append(writer.state_conn)
            yield writer

    service = WritebackService(writer_factory=observing_factory)
    with pytest.raises(sqlite3.OperationalError, match="no such table: database2"):
        service.targets(
            vendor="djay",
            target_mode="live",
            target_path=str(target_path),
        )

    assert len(opened_connections) == 1
    _assert_connection_closed(opened_connections[0])
