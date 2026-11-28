"""Edge sampler save-time render: one track's clips, no catalogue rebuild, normal priority (issue 15145).

[if] a loop hot cue save rebuilds the whole catalogue, renders at background priority, or renders a clip the
press does not read [then] these fail, [else stop].

Regression one-liners:
  - if saving a loop hot cue calls build_catalogue then broken
  - if the clip the save renders is not the file the first press reads (press renders again) then broken
  - if the save-time render asks for low priority then broken
  - if track_slots derives a slot id the catalogue does not list then broken

No ffmpeg: the render seam (``sampler_clips.render_clip``) writes a stub FLAC file.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.webui.server import sampler_catalogue, sampler_clips
from apps.webui.server.routes import rb_hot_cues, sampler
from tests.webui.sampler_support import GRID, make_env

REQ = "EDGESAMP-15419"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    renders: list[tuple[int, bool]] = []

    def stub(source: Path, in_ms: int, out_ms: int, dest: Path, *, low_priority: bool) -> None:
        renders.append((in_ms, low_priority))
        dest.write_bytes(b"fLaC stub")

    monkeypatch.setattr(sampler_clips, "render_clip", stub)
    for base in make_env(tmp_path, monkeypatch):
        monkeypatch.setattr(rb_config, "STATE_DB", base.state)
        monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")  # own cue store only
        base.app.include_router(sampler.router, prefix="/api/v1")
        base.app.include_router(rb_hot_cues.router, prefix="/api/v1")
        with TestClient(base.app) as client:
            yield SimpleNamespace(**vars(base), client=client, renders=renders)


def _save_loop(env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, builds: list[int]) -> None:
    rows = env.client.get(f"/api/v1/tracks/{GRID}/hot-cues").json()
    revision = next(row["revision"] for row in rows if row["slot"] == "D")
    real = sampler_catalogue._fingerprints  # every catalogue build reads the whole library's fingerprints

    def counted(conn: object, sids: set[str]) -> dict[str, str]:
        builds.append(1)
        return real(conn, sids)  # type: ignore[arg-type]

    monkeypatch.setattr(sampler_catalogue, "_fingerprints", counted)
    r = env.client.put(
        f"/api/v1/tracks/{GRID}/hot-cues/D", json={"in_ms": 1000, "out_ms": 3000}, headers={"If-Match": revision}
    )
    assert r.status_code == 200, r.text  # TestClient runs the background task before it returns
    monkeypatch.setattr(sampler_catalogue, "_fingerprints", real)


@pytest.mark.requirement(REQ)
def test_if_a_loop_hot_cue_is_saved_then_no_catalogue_is_built(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a loop hot cue is saved [then] its clip renders without a library-wide catalogue build, [else stop]."""
    builds: list[int] = []
    _save_loop(env, monkeypatch, builds)
    assert (builds, 1000 in [in_ms for in_ms, _ in env.renders]) == ([], True), env.renders


@pytest.mark.requirement(REQ)
def test_if_the_saved_pad_is_pressed_then_it_reads_the_save_time_clip(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the saved pad is pressed [then] the press serves the clip the save rendered and renders nothing, [else stop]."""
    _save_loop(env, monkeypatch, [])
    before = len(env.renders)
    slots = env.client.get("/api/v1/sampler/slots", params={"limit": 5000}).json()["slots"]
    slot_id = next(s["slot_id"] for s in slots if s["stable_id"] == GRID and s["in_ms"] == 1000)
    r = env.client.get(f"/api/v1/sampler/clips/{slot_id}")
    assert (r.status_code, r.content, len(env.renders)) == (200, b"fLaC stub", before), r.text


@pytest.mark.requirement(REQ)
def test_if_a_loop_hot_cue_is_saved_then_its_render_is_normal_priority(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a loop hot cue is saved and no deck plays [then] every save-time render is normal priority, [else stop]."""
    _save_loop(env, monkeypatch, [])
    assert env.renders and not any(low for _, low in env.renders), env.renders


@pytest.mark.requirement(REQ)
def test_if_track_slots_derives_a_track_then_it_matches_the_catalogue(env: SimpleNamespace) -> None:
    """[if] one track's slots are derived directly [then] they equal that track's catalogue slots, [else stop]."""
    direct = {(s["slot_id"], s["in_ms"], s["out_ms"]) for s in sampler_clips.track_slots(env.request, GRID)}
    built = sampler_catalogue.build_catalogue(env.request, env.app.state.backend).slots
    assert direct == {(s["slot_id"], s["in_ms"], s["out_ms"]) for s in built if s["stable_id"] == GRID}
    assert direct
