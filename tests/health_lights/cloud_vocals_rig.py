"""Shared rig for cloud vocals drain regression tests (HEALTH-08)."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.cloud import stem_cache_budget
from apps.cloud.stem_cache_budget import GIB, DiskUsage
from apps.cloud.stem_source import STEM_HUB_UNREACHABLE, DirectR2Source, StemSourceError
from apps.lyrics.service import LyricsFetchService
from apps.webui.server import coverage_cloud_vocals as ccv
from apps.webui.server import coverage_drain as cd
from apps.webui.server import coverage_outcomes as co
from apps.webui.server.routes import ingest as ingest_mod
from tests.cloudsync.conftest import InMemoryAssetS3
from tests.health_lights import fixtures as fx
from tests.health_lights.conftest import Library
from tests.health_lights.test_coverage_drain import Clock, Lrclib

VOLUME: int = 460 * GIB
ROOMY: int = 200 * GIB


@pytest.fixture
def cfg():
    from apps.cloud.config import CloudConfig

    return CloudConfig(
        r2_account_id="acct1234",
        r2_access_key_id="AKIDEXAMPLE",
        r2_secret_access_key="secret-key",
        state_bucket="test-state",
        audio_bucket="test-audio",
        hostname="test-host",
        bind_host="127.0.0.1",
    )


class CountingSource(DirectR2Source):
    """The real direct-R2 source, recording which bundle each fetch was for."""

    def __init__(self, cfg, s3) -> None:
        super().__init__(cfg, s3)
        self.fetched: list[str] = []
        self.unreachable = False

    def fetch_bundle_files(self, *, stable_id, file_hashes, tmp_dir):
        if self.unreachable:
            raise StemSourceError(STEM_HUB_UNREACHABLE, "hub unreachable: connection refused")
        self.fetched.append(stable_id)
        return super().fetch_bundle_files(stable_id=stable_id, file_hashes=file_hashes, tmp_dir=tmp_dir)


class CloudRig:
    """A real drain + real CloudVocals over the in-memory R2 and a tmp library."""

    def __init__(
        self,
        library: Library,
        cfg,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        cloud_ids: tuple[str, ...],
        cap: int = 2,
        lrclib: Lrclib | None = None,
    ) -> None:
        self.library = library
        self.s3 = InMemoryAssetS3()
        self.free = ROOMY
        self.protected: set[str] = set()
        self.clock = Clock()
        self.vocals_runs: list[str] = []
        self.lyrics_runs: list[str] = []
        #: Bundle directories on disk at the moment each vocals job derived.
        self.on_disk_at_derive: list[int] = []
        self.audio: dict[str, Path] = {}
        self.index: dict[str, dict[str, str]] = {}
        for stable_id in cloud_ids:
            self.audio[stable_id] = fx.audio_file(library.music, f"{stable_id}.mp3")
            fx.seed_track(library.state_db, stable_id, str(self.audio[stable_id]))
            self.index[stable_id] = fx.put_in_cloud(self.s3, cfg, tmp_path / "scratch", stable_id)
            if lrclib is None:
                # Lyrics are not under test: already there, so green is reachable.
                fx.write_lyrics(library.lyrics_cache, stable_id)
        self.source = CountingSource(cfg, self.s3)
        fx.arm_cloud(library.app, library.data_dir, self.s3, cfg, self.index)
        library.app.state.stem_hydration_source = self.source
        # hydrate_one's own post-fetch enforce measures the volume too.
        monkeypatch.setattr(stem_cache_budget, "measure_disk", self._disk)
        self.outcomes = co.OutcomeStore(co.store_path(library.data_dir))
        self.config = cd.DrainConfig(cd.config_path(library.data_dir))
        self.config.update(transient_bundle_cap=cap)
        self.cloud = ccv.CloudVocals(
            data_dir=library.data_dir,
            inputs_fn=self._inputs,
            cap_fn=self.config.transient_bundle_cap,
            derive=self._derive,
            disk_fn=self._disk,
            clock=self.clock,
        )
        service = LyricsFetchService(library.data_dir, provider=lrclib or Lrclib({}))
        self.drain = cd.CoverageDrain(
            snapshot_fn=lambda: ingest_mod.build_snapshot(library.app),
            jobs={"vocals": self._derive, "lyrics": cd.lyrics_job(service, self.lyrics_runs)},
            playing_fn=lambda: False,
            outcomes=self.outcomes,
            config=self.config,
            clock=self.clock,
            cloud_vocals=self.cloud,
        )

    def _disk(self, _path: Path) -> DiskUsage:
        return DiskUsage(total_bytes=VOLUME, free_bytes=self.free)

    def _inputs(self) -> ccv.CloudInputs:
        return ccv.CloudInputs(
            stems_dir=self.library.stems,
            index=self.index,
            protected=frozenset(self.protected),
            source=self.source,
        )

    def _derive(self, stable_id: str, audio_path: str) -> None:
        # The real job reads the bundle; a derive with no bundle is a bug here.
        assert (self.library.stems / stable_id / "manifest.json").is_file(), stable_id
        self.on_disk_at_derive.append(len(self.bundles()))
        self.vocals_runs.append(stable_id)
        fx.write_vocals(self.library.vocal_cache, stable_id, Path(audio_path))

    def bundles(self) -> list[str]:
        if not self.library.stems.is_dir():
            return []
        return sorted(p.name for p in self.library.stems.iterdir() if p.is_dir())

    def evict_everything(self) -> None:
        """The real evictor at its most aggressive: a full disk, so every
        R2-confirmed bundle goes."""
        report = stem_cache_budget.enforce(
            self.library.stems,
            data_dir=self.library.data_dir,
            index=self.index,
            protected=frozenset(),
            can_rehydrate=True,
            disk=DiskUsage(total_bytes=VOLUME, free_bytes=0),
        )
        assert self.bundles() == [], report
