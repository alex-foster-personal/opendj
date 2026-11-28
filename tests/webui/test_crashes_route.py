"""CRASH-16130: the crashes route.

[if] crashes are on disk [then] GET lists them newest first and POST /seen hides them from unseen, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes.crashes import router

pytestmark = pytest.mark.requirement("CRASH-16130")


def _client(data_dir: Path) -> TestClient:
    app = FastAPI()
    app.state.data_dir = data_dir
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


def _write(data_dir: Path, *records: dict) -> None:
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    (data_dir / "logs" / "crashes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))


def test_list_and_mark_seen(tmp_path: Path) -> None:
    """[if] two crashes exist and one is marked seen [then] unseen returns one and unseen_count is 1, [else stop]."""
    _write(
        tmp_path,
        {"id": "a1", "at": "2026-11-18T09:00:00.000Z", "kind": "engine-exit"},
        {"id": "b2", "at": "2026-11-18T10:00:00.000Z", "kind": "renderer-gone"},
    )
    client = _client(tmp_path)
    body = client.get("/api/v1/crashes").json()
    assert [c["id"] for c in body["crashes"]] == ["b2", "a1"]
    assert body["unseen_count"] == 2
    assert client.post("/api/v1/crashes/seen", json={"ids": ["b2"]}).json() == {"newly_seen": 1}
    unseen = client.get("/api/v1/crashes", params={"unseen": "true"}).json()
    assert [c["id"] for c in unseen["crashes"]] == ["a1"] and unseen["unseen_count"] == 1


def test_no_crash_file_is_an_empty_list(tmp_path: Path) -> None:
    """[if] nothing ever crashed [then] the list is empty, not an error, [else stop]."""
    body = _client(tmp_path).get("/api/v1/crashes").json()
    assert body["total"] == 0 and body["crashes"] == []


def test_seen_needs_ids(tmp_path: Path) -> None:
    """[if] POST /seen has no ids [then] it is refused with 422, [else stop]."""
    assert _client(tmp_path).post("/api/v1/crashes/seen", json={"ids": []}).status_code == 422
