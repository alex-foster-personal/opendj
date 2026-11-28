"""Edge sampler catalogue, warm path: an unchanged library answers the last build, any change shows next.

[if] a warm listing rebuilds rows or misses a change [then] these tests fail, [else stop].

Regression one-liners:
  - if two listings in a row with nothing changed read a stem manifest or build a row then broken
  - if a stem-set that lands, a new loop cue or a slot rename does not show on the next listing then broken
  - if a slot lookup on a warm catalogue rebuilds it then broken
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.shared.state import cue_store, sampler_store
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter
from apps.webui.server import sampler_catalogue
from apps.webui.server.routes.sampler import _find_slot
from apps.webui.server.sampler_catalogue import Catalogue, build_catalogue
from tests.webui.sampler_support import GRID, make_env

REQ = "EDGESAMP-15348"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    yield from make_env(tmp_path, monkeypatch)


@pytest.fixture
def rows_built(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every slot row the catalogue builds, by slot_id."""
    built: list[str] = []
    real = sampler_catalogue._slot_row

    def counting(slot_id: str, *args: Any) -> dict[str, Any]:
        built.append(slot_id)
        return real(slot_id, *args)

    monkeypatch.setattr(sampler_catalogue, "_slot_row", counting)
    return built


def _build(env: SimpleNamespace) -> Catalogue:
    return build_catalogue(env.request, env.app.state.backend)


def _set_loops(env: SimpleNamespace, cues: list[tuple[str, int, int]], modified_at: str) -> None:
    blob = {
        "v": 1,
        "generations": {},
        "reversals": {},
        "cues": [{"kind": "hot_cue", "slot": s, "in_ms": a, "out_ms": b, "active_loop": False} for s, a, b in cues],
    }
    conn = state_db.open_rw(env.state)
    try:
        with StateWriter(conn, actor="test") as writer, writer.transaction():
            writer.set_field(GRID, cue_store.CUE_FIELD, blob, source="webui", modified_at=modified_at)
    finally:
        conn.close()


@pytest.mark.requirement(REQ)
def test_if_nothing_changed_then_the_second_listing_reads_no_manifest_and_builds_no_row(
    env: SimpleNamespace, rows_built: list[str]
) -> None:
    """[if] two listings run with nothing changed [then] the second reads no stem manifest and builds no row, [else stop]."""
    first = _build(env)
    reads, built, derived = len(env.sources.stem_parts_calls), len(rows_built), len(env.sources.analysis_calls)
    assert reads and built and derived
    assert _build(env) is first
    assert (len(env.sources.stem_parts_calls), len(rows_built), len(env.sources.analysis_calls)) == (
        reads,
        built,
        derived,
    )


@pytest.mark.requirement(REQ)
def test_if_a_slot_is_looked_up_on_a_warm_catalogue_then_nothing_is_rebuilt(
    env: SimpleNamespace, rows_built: list[str]
) -> None:
    """[if] a slot is looked up by id on a warm catalogue [then] it is found and no row is built, [else stop]."""
    slot_id = _build(env).slots[0]["slot_id"]
    built = len(rows_built)
    assert _find_slot(env.request, env.app.state.backend, slot_id)["slot_id"] == slot_id
    assert len(rows_built) == built


@pytest.mark.requirement(REQ)
def test_if_a_stem_set_lands_then_the_next_listing_shows_it(env: SimpleNamespace) -> None:
    """[if] a stem-set lands for a listed track [then] the next listing marks its slots stems_ready, [else stop]."""
    assert not any(s["stems_ready"] for s in _build(env).slots)
    env.sources.stems[GRID] = {"vocals": env.tmp / "v.wav", "inst": env.tmp / "i.wav"}
    slots = [s for s in _build(env).slots if s["stable_id"] == GRID]
    assert slots and all(s["stem_parts"] == ["vocals", "inst"] for s in slots)


@pytest.mark.requirement(REQ)
def test_if_a_loop_cue_is_added_then_the_next_listing_shows_it(env: SimpleNamespace) -> None:
    """[if] a loop hot cue is added to a listed track [then] the next listing carries its slot, [else stop]."""
    assert "C" not in {s["cue_letter"] for s in _build(env).slots}
    _set_loops(env, [("A", 4030, 12000), ("B", 20000, 22010), ("C", 30000, 32000)], "2026-01-02T00:00:00Z")
    assert "C" in {s["cue_letter"] for s in _build(env).slots}


@pytest.mark.requirement(REQ)
def test_if_a_slot_is_renamed_then_the_next_listing_and_lookup_show_the_name(env: SimpleNamespace) -> None:
    """[if] a slot is renamed in sampler.db [then] the next listing and lookup carry the new name, [else stop]."""
    slot = _build(env).slots[0]
    sampler_store.upsert_meta(
        env.state,
        slot["slot_id"],
        GRID,
        name="Riser",
        description="",
        settings=None,
        vector=None,
        updated_at="2026-01-02T00:00:00Z",
    )
    assert _find_slot(env.request, env.app.state.backend, slot["slot_id"])["name"] == "Riser"


@pytest.mark.requirement(REQ)
def test_if_caches_are_reset_then_the_next_listing_rebuilds(env: SimpleNamespace, rows_built: list[str]) -> None:
    """[if] reset_caches runs after a warm listing [then] the next listing builds its rows again, [else stop]."""
    first = _build(env)
    built = len(rows_built)
    sampler_catalogue.reset_caches()
    assert _build(env) is not first
    assert len(rows_built) == 2 * built
