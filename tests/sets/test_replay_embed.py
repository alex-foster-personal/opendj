"""SETREC-17116: the embeddable replay's bundle side (apps/sets/replay_embed.py, replay_share.stage_site).

Regression lines:
  - if the demo bundle uses audio outside tests/fixtures/app-acceptance then broken
  - if the demo crossfader never leaves 0 or the demo has no deck transport then broken
  - if a frozen engine answer keeps the owner's file path or a library-wide id list leaks unplayed ids then broken
  - if /sets/embed is not framable from any origin or is sent X-Frame-Options then broken
  - if replay.json is cached immutable or hashed assets are not then broken
  - if a frozen /api path has no 200 rewrite in _redirects then broken
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from apps.sets import replay_embed
from apps.sets.replay_share import ReplayShareError, api_rewrites, site_headers, stage_site

REQ = "SETREC-17116"


def _ffmpeg_or_skip() -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")


@pytest.mark.requirement(REQ)
def test_demo_bundle_is_fixture_only_and_moves_the_mixer(tmp_path: Path) -> None:
    """[if] the demo is built [then] it plays two fixture tracks with a crossfader sweep, [else stop]."""
    _ffmpeg_or_skip()
    out = replay_embed.build_demo_bundle(tmp_path / "demo", "aaa", "bbb")
    doc = json.loads((out / "replay.json").read_text(encoding="utf-8"))
    assert [p["stable_id"] for p in doc["plays"]] == ["aaa", "bbb"]
    xf = [c["value"] for c in doc["controls"] if c["control"] == "mixer.crossfader"]
    assert min(xf) == 0.0 and max(xf) == 1.0
    assert {"deck.1.play", "deck.2.play", "deck.1.eq.low", "deck.2.filter"} <= set(doc["captured_controls"])
    assert doc["audio"]["duration_s"] == pytest.approx(replay_embed.CFG.DEMO_LEN_S, abs=0.1)
    assert (out / "mix.m4a").stat().st_size > 10_000


@pytest.mark.requirement(REQ)
def test_demo_refuses_audio_outside_the_fixture_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a demo track path is not a repo fixture [then] the build refuses, [else stop]."""
    monkeypatch.setattr(replay_embed.CFG, "DEMO_A", tmp_path / "song.mp3")
    with pytest.raises(ReplayShareError, match="demo audio must come from"):
        replay_embed.build_demo_bundle(tmp_path / "demo", "aaa", "bbb")


@pytest.mark.requirement(REQ)
def test_snapshot_drops_private_fields_and_unplayed_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the engine answers carry file paths and library-wide ids [then] the frozen copies do not, [else stop]."""
    bundle = tmp_path / "b"
    bundle.mkdir()
    (bundle / "replay.json").write_text(json.dumps({"plays": [{"stable_id": "aaa"}]}), encoding="utf-8")

    def fake_get(url: str) -> Any:
        if url.endswith("/lyrics-cached-ids"):
            return {"stable_ids": ["aaa", "zzz-other-track"]}
        if url.endswith("/flags"):
            return {"path": "/Users/someone/data/feature-flags.json", "flags": []}
        if url.endswith("/tracks/aaa"):
            return {"title": "T", "artist": "A", "file_path": "/Users/someone/Music/t.mp3", "duration_ms": 1}
        if url.endswith("/stems"):
            return {"status": "unavailable", "message": "no stem bundle"}
        return {}

    monkeypatch.setattr(replay_embed, "_get_json", fake_get)
    replay_embed.write_embed_snapshot(bundle, "http://engine")
    blob = "".join(p.read_text(encoding="utf-8") for p in (bundle / "api").rglob("*.json"))
    assert "/Users/someone" not in blob
    assert "zzz-other-track" not in blob
    tracks = json.loads((bundle / "tracks.json").read_text(encoding="utf-8"))["tracks"]
    assert tracks["aaa"]["title"] == "T"
    assert tracks["aaa"]["stems"] == {"status": "unavailable", "message": "no stem bundle"}


@pytest.mark.requirement(REQ)
def test_site_headers_frame_and_cache() -> None:
    """[if] the site headers are written [then] the embed is framable and only hashed assets are immutable, [else stop]."""
    headers = site_headers()
    embed = headers.split("/sets/embed*\n", 1)[1].split("\n/", 1)[0]
    assert "frame-ancestors *" in embed
    assert "X-Frame-Options" not in headers
    replay = headers.split("/replay.json\n", 1)[1].split("\n/", 1)[0]
    assert "immutable" not in replay and "max-age=300" in replay
    assert "immutable" in headers.split("/_app/immutable/*\n", 1)[1]


@pytest.mark.requirement(REQ)
def test_stage_site_rewrites_every_frozen_api_path(tmp_path: Path) -> None:
    """[if] a bundle carries an api/ snapshot [then] the staged site rewrites each path to it, [else stop]."""
    bundle, player, site = tmp_path / "b", tmp_path / "p", tmp_path / "s"
    (bundle / "api" / "v1" / "tracks" / "aaa").mkdir(parents=True)
    (bundle / "api" / "v1" / "tracks" / "aaa" / "anlz.json").write_text("{}", encoding="utf-8")
    (bundle / "api" / "v1" / "flags.json").write_text("{}", encoding="utf-8")
    for name in ("replay.json", "mix.m4a", "tracks.json"):
        (bundle / name).write_text("{}", encoding="utf-8")
    player.mkdir()
    (player / "index.html").write_text("<!doctype html>", encoding="utf-8")
    stage_site(bundle, player, site)
    rewrites = (site / "_redirects").read_text(encoding="utf-8")
    assert "/api/v1/tracks/aaa/anlz /_api/v1/tracks/aaa/anlz.json 200" in rewrites
    assert "/api/v1/flags /_api/v1/flags.json 200" in rewrites
    assert (site / "_api" / "v1" / "flags.json").is_file()
    assert (site / "tracks.json").is_file() and (site / "_headers").is_file()
    assert api_rewrites(bundle / "api") == rewrites


@pytest.mark.requirement(REQ)
def test_iframe_snippet_resizes_only_from_its_own_origin() -> None:
    """[if] the snippet is printed [then] it frames the URL and trusts height messages from that origin only, [else stop]."""
    url = "https://abc.odj-replays.pages.dev/sets/embed"
    snippet = replay_embed.iframe_snippet(url)
    assert f'src="{url}"' in snippet
    assert "e.origin==='https://abc.odj-replays.pages.dev'" in snippet
    assert "odj-embed-height" in snippet
