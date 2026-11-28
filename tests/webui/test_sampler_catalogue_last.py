"""Edge sampler catalogue across launches: the last run's catalogue answers at once, the real build replaces it.

Regression one-liners:
  - if a new process's first listing builds rows or waits for the boot grace while a kept catalogue exists then broken
  - if the first real build differs from the kept answer and no library.changed kind sampler names the ids then broken
  - if a slot rename leaves the kept answer in use for a later listing then broken
  - if a kept file of another row shape is answered then broken
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.shared.state import cue_store
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter
from apps.webui.server import boot_grace, sampler_catalogue
from apps.webui.server.routes import sampler as sampler_routes
from apps.webui.server.sampler_catalogue import SLOT_ROW_KEYS, build_catalogue, last_file, revalidate
from tests.webui.sampler_support import GRID, make_env

REQ = "PERF-15705"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    yield from make_env(tmp_path, monkeypatch)


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Background revalidations the catalogue asked for (recorded, not run: each test drives it)."""
    calls: list[Any] = []
    monkeypatch.setattr(sampler_catalogue, "_start_revalidation", lambda app, backend: calls.append(app))
    return calls


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(sampler_catalogue, "publish", lambda topic, payload: events.append((topic, payload)))
    return events


def _list(env: SimpleNamespace) -> sampler_catalogue.Catalogue:
    return build_catalogue(env.request, env.app.state.backend)


def _add_loop_c(env: SimpleNamespace) -> None:
    blob = {
        "v": 1,
        "generations": {},
        "reversals": {},
        "cues": [
            {"kind": "hot_cue", "slot": s, "in_ms": a, "out_ms": b, "active_loop": False}
            for s, a, b in [("A", 4030, 12000), ("B", 20000, 22010), ("C", 30000, 32000)]
        ],
    }
    conn = state_db.open_rw(env.state)
    try:
        with StateWriter(conn, actor="test") as writer, writer.transaction():
            writer.set_field(GRID, cue_store.CUE_FIELD, blob, source="webui", modified_at="2026-01-02T00:00:00Z")
    finally:
        conn.close()


def _never_wait(monkeypatch: pytest.MonkeyPatch, env: SimpleNamespace) -> None:
    grace = boot_grace.arm(env.app)

    def refuse(*_: object) -> None:
        raise AssertionError("the kept answer waited for the boot grace")

    monkeypatch.setattr(grace, "wait", refuse)


@pytest.mark.requirement(REQ)
def test_if_a_run_kept_a_catalogue_then_a_new_process_answers_it_unbuilt_and_unwaited(
    env: SimpleNamespace, started: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a catalogue was built in an earlier run [then] the first listing answers it, no grace wait, [else stop]."""
    first = _list(env)
    assert last_file(env.request).is_file()
    sampler_catalogue.reset_caches(as_new_process=True)
    derived = len(env.sources.analysis_calls)
    _never_wait(monkeypatch, env)
    again = _list(env)
    assert again.slots == json.loads(json.dumps(first.slots))
    assert len(env.sources.analysis_calls) == derived, "if the kept answer analysed a track then broken"
    assert len(started) == 1, "if serving a kept answer starts no revalidation then broken"
    _list(env)
    assert len(started) == 1, "if every kept answer starts another revalidation then broken"


@pytest.mark.requirement(REQ)
def test_if_the_real_build_differs_then_library_changed_names_the_moved_ids(
    env: SimpleNamespace, started: list[Any], published: list[tuple[str, dict[str, Any]]]
) -> None:
    """[if] the first real build differs from the answer given [then] library.changed names the ids, [else stop]."""
    _list(env)
    sampler_catalogue.reset_caches(as_new_process=True)
    kept = _list(env)
    _add_loop_c(env)
    built = revalidate(env.request, env.app.state.backend)
    assert "C" in {s["cue_letter"] for s in built.slots} and "C" not in {s["cue_letter"] for s in kept.slots}
    assert published == [("library.changed", {"kind": "sampler", "ids": [GRID]})]
    assert _list(env) is built, "if a listing after the real build still answers the kept catalogue then broken"


@pytest.mark.requirement(REQ)
def test_if_the_real_build_matches_then_nothing_is_published(
    env: SimpleNamespace, started: list[Any], published: list[tuple[str, dict[str, Any]]]
) -> None:
    """[if] the real build equals the kept answer [then] no library.changed is sent, [else stop]."""
    _list(env)
    sampler_catalogue.reset_caches(as_new_process=True)
    _list(env)
    revalidate(env.request, env.app.state.backend)
    assert published == []


@pytest.mark.requirement(REQ)
def test_if_a_slot_is_renamed_then_no_later_listing_answers_the_kept_catalogue(
    env: SimpleNamespace, started: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a slot is renamed, captured or deleted [then] the next listing builds, [else stop]."""
    _list(env)
    sampler_catalogue.reset_caches(as_new_process=True)
    kept = _list(env)
    monkeypatch.setattr(sampler_routes, "publish", lambda *_: None)
    sampler_routes._published(GRID)
    assert _list(env) is not kept


@pytest.mark.requirement(REQ)
def test_if_the_kept_file_has_another_row_shape_then_it_is_not_answered(
    env: SimpleNamespace, started: list[Any]
) -> None:
    """[if] the kept file's slot rows lack a key [then] the listing builds instead, [else stop]."""
    first = _list(env)
    assert {frozenset(s) for s in first.slots} == {SLOT_ROW_KEYS}, "if SLOT_ROW_KEYS drifts from _slot_row then broken"
    path = last_file(env.request)
    body = json.loads(path.read_text())
    for slot in body["slots"]:
        slot.pop("peaks")
    path.write_text(json.dumps(body))
    sampler_catalogue.reset_caches(as_new_process=True)
    _list(env)
    assert started == [], "if a kept file of another shape is answered then broken"


@pytest.mark.requirement(REQ)
def test_if_a_kept_answer_is_served_then_the_background_build_replaces_it(
    env: SimpleNamespace, published: list[tuple[str, dict[str, Any]]]
) -> None:
    """[if] a kept answer is served [then] its own background thread builds, keeps and publishes, [else stop]."""
    _list(env)
    sampler_catalogue.reset_caches(as_new_process=True)
    grace = boot_grace.arm(env.app)  # a launch: the background build waits for the index
    kept = _list(env)
    _add_loop_c(env)
    grace.end()
    for thread in [t for t in threading.enumerate() if t.name == "sampler-catalogue-revalidate"]:
        thread.join(30)
    assert published == [("library.changed", {"kind": "sampler", "ids": [GRID]})]
    assert _list(env) is not kept
