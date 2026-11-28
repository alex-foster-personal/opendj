"""Edge sampler pre-render: saving a loop hot cue renders its clip to disk in the background (issue 15145).

[if] a loop hot cue save does not leave its clip on disk, or the first press still renders [then] these fail, [else stop].

Regression one-liners:
  - if saving a loop hot cue leaves no rendered clip in the on-disk cache then broken
  - if the first press of a pre-rendered pad runs ffmpeg again then broken
  - if saving a point cue renders a clip then broken
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.webui.server import sampler_clips
from apps.webui.server.routes import rb_hot_cues, sampler
from tests.webui.sampler_support import GRID, make_env

pytestmark = [pytest.mark.requires_ffmpeg]

REQ = "EDGESAMP-15173"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    renders: list[int] = []
    real = sampler_clips.render_clip

    def counted(source: Path, in_ms: int, out_ms: int, dest: Path, *, low_priority: bool) -> None:
        renders.append(in_ms)
        real(source, in_ms, out_ms, dest, low_priority=low_priority)

    monkeypatch.setattr(sampler_clips, "render_clip", counted)  # a spy: the real ffmpeg render still runs
    for base in make_env(tmp_path, monkeypatch):
        monkeypatch.setattr(rb_config, "STATE_DB", base.state)  # the write-state dependency reads it
        monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")  # own cue store only
        base.app.include_router(sampler.router, prefix="/api/v1")
        base.app.include_router(rb_hot_cues.router, prefix="/api/v1")
        with TestClient(base.app) as client:
            yield SimpleNamespace(**vars(base), client=client, renders=renders)


def _cache_files(env: SimpleNamespace) -> set[Path]:
    return set((env.state.parent / sampler_clips.CLIP_CACHE_DIRNAME).rglob("*.flac"))


def _save(env: SimpleNamespace, slot: str, body: dict[str, int]) -> None:
    rows = env.client.get(f"/api/v1/tracks/{GRID}/hot-cues").json()
    revision = next(row["revision"] for row in rows if row["slot"] == slot)
    r = env.client.put(f"/api/v1/tracks/{GRID}/hot-cues/{slot}", json=body, headers={"If-Match": revision})
    assert r.status_code == 200, r.text


def _slot_at(env: SimpleNamespace, in_ms: int) -> dict[str, object]:
    slots = env.client.get("/api/v1/sampler/slots", params={"limit": 5000}).json()["slots"]
    return next(s for s in slots if s["stable_id"] == GRID and s["in_ms"] == in_ms)


@pytest.mark.requirement(REQ)
def test_if_a_loop_hot_cue_is_saved_then_its_clip_is_rendered_to_disk(env: SimpleNamespace) -> None:
    """[if] a loop hot cue is saved [then] its clip is rendered onto the disk cache by the save's background task, [else stop]."""
    _save(env, "D", {"in_ms": 1000, "out_ms": 3000})  # TestClient runs background tasks before it returns
    assert 1000 in env.renders, env.renders
    assert any(p.parent.name == GRID for p in _cache_files(env))


@pytest.mark.requirement(REQ)
def test_if_a_pad_was_prerendered_then_its_first_press_is_served_from_disk(env: SimpleNamespace) -> None:
    """[if] a saved loop hot cue's pad is pressed [then] the clip is served from disk and ffmpeg does not run again, [else stop]."""
    _save(env, "D", {"in_ms": 1000, "out_ms": 3000})
    before = len(env.renders)
    r = env.client.get(f"/api/v1/sampler/clips/{_slot_at(env, 1000)['slot_id']}")
    assert (r.status_code, r.content[:4], len(env.renders)) == (200, b"fLaC", before), r.text


@pytest.mark.requirement(REQ)
def test_if_a_point_cue_is_saved_then_nothing_is_rendered(env: SimpleNamespace) -> None:
    """[if] a point hot cue is saved [then] no clip is rendered, [else stop]."""
    _save(env, "D", {"in_ms": 1000})
    assert (env.renders, _cache_files(env)) == ([], set())
