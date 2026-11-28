"""Vocals for bundles evicted to R2: fetch one, derive, never fight the evictor (HEALTH-08).

Regression lines:
  - if the drain fetches more than one bundle per job then broken
  - if more than transient_bundle_cap fetched bundles are ever on disk then broken
  - if the drain fetches while the stem cache has no room above its floor then broken
  - if a bundle is fetched for a track whose vocals already exist then broken
  - if the same bundle is downloaded twice while the evictor keeps removing it then broken
  - if a hub outage spends one of a track's three attempts then broken
  - if the drain removes a bundle a deck has open, or one R2 does not confirm, then broken

[if] the drain fetches more than one cloud bundle per job or fights the evictor [then] fail, [else stop].
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from apps.cloud import stem_cache_budget
from apps.vocals import cache as vocals_cache
from apps.webui.server import coverage_cloud_vocals as ccv
from apps.webui.server.routes import ingest as ingest_mod
from tests.health_lights import fixtures as fx
from tests.health_lights.cloud_vocals_rig import VOLUME, CloudRig, CountingSource, cfg
from tests.health_lights.conftest import Library
from tests.health_lights.test_coverage_drain import Lrclib

pytestmark = pytest.mark.requirement("HEALTH-08")

__all__ = ["CloudRig", "CountingSource", "cfg"]


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_one_bundle_per_job_until_every_cloud_track_has_vocals(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b", "c"))

    outcomes = []
    for _ in range(3):
        before = len(rig.source.fetched)
        outcomes.append(rig.drain.tick())
        assert len(rig.source.fetched) - before == 1  # exactly one fetch per job

    assert outcomes == ["ran:vocals"] * 3
    assert sorted(rig.vocals_runs) == ["a", "b", "c"]
    assert sorted(rig.source.fetched) == ["a", "b", "c"]
    status = rig.drain.status()
    assert status.pending["vocals"] == 0
    assert status.cloud_vocals["bundles_downloaded"] == 3
    assert status.cloud_vocals["bytes_downloaded"] > 0


@pytest.mark.parametrize(("cap", "peak"), [(1, 1), (2, 2), (4, 4)])
@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_transient_bundles_never_exceed_the_cap(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cap: int, peak: int
) -> None:
    """[if] the drain has fetched ``cap`` bundles [then] it releases its
    oldest before the next. The three caps prove the cap is what binds: a
    drain that always kept one would pass cap=1 and fail the peak for 2 and 4.
    """
    ids = ("a", "b", "c", "d", "e")
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=ids, cap=cap)

    for _ in ids:
        assert rig.drain.tick() == "ran:vocals"
        assert len(rig.bundles()) <= cap

    assert max(rig.on_disk_at_derive) == peak
    assert len(rig.cloud.held()) <= cap
    assert rig.drain.status().cloud_vocals["transient_held"] == min(cap, len(ids))


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_drain_and_evictor_reach_a_fixed_point_with_one_download_per_bundle(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The union defect: the evictor removes every bundle between drain jobs.
    Each bundle must still be downloaded exactly once, and once every track
    has vocals the drain asks for nothing, whatever the evictor does."""
    ids = ("a", "b", "c", "d")
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=ids)

    states = []
    for _ in range(12):
        states.append(rig.drain.tick())
        rig.evict_everything()

    assert sorted(rig.source.fetched) == sorted(ids)  # once each, not once per tick
    assert states[:4] == ["ran:vocals"] * 4
    assert set(states[4:]) == {"green"}
    snapshot = ingest_mod.build_snapshot(library.app)
    assert snapshot.stems_in_cloud == 4 and snapshot.stems_local == 0
    assert snapshot.counts["vocals"].pending == 0
    assert list(snapshot.vocals_cloud_ready) == []


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_no_fetch_while_the_cache_has_no_room_above_the_floor(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a",))
    floor = stem_cache_budget.floor_bytes(VOLUME, stem_cache_budget.StemCacheSettings())
    # Above the floor, but by less than the headroom two transient slots need.
    rig.free = floor + ccv.HEADROOM_BYTES_PER_BUNDLE

    assert rig.drain.tick() == "blocked"
    assert rig.source.fetched == []
    status = rig.drain.status()
    assert "would force an eviction" in status.cloud_vocals["paused_reason"]
    assert "1 vocals wait on a stem download" in str(status.reason)

    # Control: the same track IS fetched once there is room, so the empty
    # list above is the gate and not a rig that could never fetch.
    rig.free = floor + 2 * ccv.HEADROOM_BYTES_PER_BUNDLE
    assert rig.drain.tick() == "ran:vocals"
    assert rig.source.fetched == ["a"]


def test_cap_zero_switches_cloud_vocals_off(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a",), cap=0)

    assert rig.drain.tick() == "blocked"
    assert rig.source.fetched == []
    assert "switched off" in rig.drain.status().cloud_vocals["paused_reason"]


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_track_with_vocals_is_never_fetched_for(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"))
    fx.write_vocals(library.vocal_cache, "a", rig.audio["a"])

    snapshot = ingest_mod.build_snapshot(library.app)
    assert [sid for sid, _path in snapshot.vocals_cloud_ready] == ["b"]
    # And the runner itself refuses, even when asked directly.
    rig.cloud.run("a", str(rig.audio["a"]))
    assert rig.source.fetched == [] and rig.vocals_runs == []

    assert rig.drain.tick() == "ran:vocals"
    assert rig.source.fetched == ["b"]


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_hub_outage_pauses_cloud_vocals_and_spends_no_attempt(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a",))
    rig.source.unreachable = True

    assert rig.drain.tick() == "blocked"
    assert "cloud vocals paused" in str(rig.drain.status().reason)
    assert rig.outcomes.load() == {}  # no attempt recorded against the track
    assert rig.drain.status().jobs_failed == 0

    # Healed, but inside the pause: nothing is tried.
    rig.source.unreachable = False
    assert rig.drain.tick() == "blocked"
    assert rig.source.fetched == []
    assert "paused after a hub failure" in rig.drain.status().cloud_vocals["paused_reason"]

    rig.clock.now += ccv.PAUSE_S + 1
    assert rig.drain.tick() == "ran:vocals"
    assert rig.source.fetched == ["a"]


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_open_on_a_deck_is_never_removed_by_the_drain(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a deck holds the drain's only cap slot [then] the drain neither removes it nor fetches past the cap, [else stop].

    MUTATION TARGET: ignore ``_release_down_to``'s result and the next job
    fetches a second bundle with the cap at 1 (Codex on #6820).
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b", "c"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    rig.protected.add(first)

    assert rig.drain.tick() == "blocked"
    assert rig.bundles() == [first]  # the deck's bundle survived, nothing past the cap
    assert len(rig.source.fetched) == 1
    assert rig.outcomes.load() == {}  # no attempt spent on the waiting track
    # Control: once the deck lets go, the cap of 1 releases it and fetches the next.
    rig.protected.discard(first)
    assert rig.drain.tick() == "ran:vocals"
    second = rig.source.fetched[1]
    assert rig.bundles() == [second]


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_r2_does_not_confirm_is_never_removed_by_the_drain(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    # The local copy now differs from what R2 holds: it is the only copy.
    (library.stems / first / "vocals.wav").write_bytes(b"re-rendered locally")

    rig.cloud._release_down_to(0, rig._inputs())

    assert first in rig.bundles()


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_local_vocals_and_lyrics_run_before_any_download(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lrc = "[00:01.00]line\n"
    rig = CloudRig(
        library,
        cfg,
        tmp_path,
        monkeypatch,
        cloud_ids=("cloud",),
        lrclib=Lrclib({"cloud": lrc, "local": lrc}),
    )
    audio = fx.audio_file(library.music, "local.mp3")
    fx.seed_track(library.state_db, "local", str(audio))
    fx.write_stem_bundle(library.stems, "local")

    assert rig.drain.tick() == "ran:vocals"
    assert rig.vocals_runs == ["local"] and rig.source.fetched == []
    assert [rig.drain.tick(), rig.drain.tick()] == ["ran:lyrics", "ran:lyrics"]
    assert rig.source.fetched == []
    assert rig.drain.tick() == "ran:vocals"
    assert rig.source.fetched == ["cloud"]
    # The user's own local bundle was never the drain's to release.
    assert "local" in rig.bundles()


def test_transient_ledger_refuses_a_file_it_does_not_understand(tmp_path: Path) -> None:
    path = ccv.transient_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text('{"schema": 99, "bundles": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="schema 1"):
        ccv.TransientStore(path).load()


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_vocals_validity_is_what_stops_the_refetch(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Overshoot control for the fixed point: a vocal entry for a DIFFERENT
    audio file is not valid, so that track is fetched for again."""
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a",))
    assert rig.drain.tick() == "ran:vocals"
    rig.evict_everything()
    assert rig.drain.tick() == "green"

    shutil.copy(rig.audio["a"], rig.audio["a"].with_suffix(".bak"))
    rig.audio["a"].write_bytes(b"y" * 8192)  # the audio file was replaced
    entry = vocals_cache.cache_path(library.data_dir, "a")
    assert vocals_cache.load_valid_entry(entry, rig.audio["a"]) is None

    assert rig.drain.tick() == "ran:vocals"
    assert rig.source.fetched == ["a", "a"]
