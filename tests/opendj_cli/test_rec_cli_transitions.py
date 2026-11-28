"""``opendj rec transitions``: HTTP twin of GET /api/sets/{id}/transitions (issue #11826).

[if] lock points at a live engine [then] stdout matches GET /transitions, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from apps.sets.manifest import AudioSegment, Manifest, write_manifest
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)
from tests.opendj_cli.test_api_cli import _no_worktree_ports
from tests.sets.test_api import _seed_api_session

pytestmark = pytest.mark.requirement("SET-12826")


def _seed_manifest_only(sets_root: Path, session_id: str) -> None:
    sess = sets_root / session_id
    sess.mkdir(parents=True, exist_ok=True)
    mp3 = sess / "audio_2026-04-17T21-30-00.mp3"
    mp3.write_bytes(b"\xff\xfb" + b"\x00" * 1024)
    write_manifest(
        sess,
        Manifest(
            session_id=session_id,
            started_at="2026-04-17T21:30:00+00:00",
            ended_at="2026-04-17T23:00:00+00:00",
            capture_device="test",
            share_state="private",
            event_count=0,
            deck_sources=[],
            mp3_segments=[
                AudioSegment(
                    name=mp3.name,
                    start_t_s=0.0,
                    duration_s=300.0,
                    size_bytes=mp3.stat().st_size,
                )
            ],
        ),
    )


def test_opendj_rec_transitions_matches_http(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """[if] session has classified transitions [then ⛔️] opendj rec prints the same JSON."""
    _no_worktree_ports(monkeypatch, tmp_path)
    sets_root = tmp_path / "sets"
    sets_root.mkdir()
    engine.app.state.sets_root = sets_root
    session_id = "opendj-rec-t1"
    _seed_api_session(sets_root, session_id=session_id)
    expected = httpx.get(f"{engine.base_url}/api/sets/{session_id}/transitions", timeout=5).json()

    assert main(["--lock", str(engine.lock_path), "rec", "transitions", session_id]) == EXIT_CONFIRMED
    captured = capsys.readouterr()
    assert json.loads(captured.out) == expected
    assert captured.err == ""


def test_opendj_rec_transitions_empty_when_no_jsonl(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """[if] transitions.jsonl is absent [then ⛔️] stdout is [] and exit 0."""
    _no_worktree_ports(monkeypatch, tmp_path)
    sets_root = tmp_path / "sets"
    sets_root.mkdir()
    engine.app.state.sets_root = sets_root
    session_id = "opendj-rec-empty"
    _seed_manifest_only(sets_root, session_id)

    assert main(["--lock", str(engine.lock_path), "rec", "transitions", session_id]) == EXIT_CONFIRMED
    captured = capsys.readouterr()
    assert captured.out.strip() == "[]"
    assert captured.err == ""


def test_opendj_rec_transitions_missing_session(
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """[if] session id is unknown [then ⛔️] exit failed with 404 detail on stderr."""
    _no_worktree_ports(monkeypatch, tmp_path)
    sets_root = tmp_path / "sets"
    sets_root.mkdir()
    engine.app.state.sets_root = sets_root

    assert main(["--lock", str(engine.lock_path), "rec", "transitions", "nope"]) == EXIT_FAILED
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "404" in captured.err
    assert "session not found" in captured.err
