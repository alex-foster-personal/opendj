"""Indexed hydrate reports policy refusals and leaves no in-flight dirs (#15364).

[if] policy refuses hydrate [then] no .tmp-hydrate-* dir remains, [else stop].
[if] compliant MP3 hydrates [then] bytes are unchanged, [else stop].
[if] runner hits policy refusal [then] report counts it separately, [else stop].
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

import pytest

try:
    import soundfile as sf
except ImportError:
    sf = None  # type: ignore[assignment]

from apps.cloud import stem_hydration
from apps.cloud.config import CloudConfig
from apps.cloud.stem_bundles import is_hydrate_pinned
from apps.cloud.stem_hydrate_policy import (
    HYDRATE_REFUSED_NO_MP3_ENCODER,
    STEM_HYDRATE_POLICY_REFUSED,
)
from apps.cloud.stem_hydration import HydrationOutcome
from apps.stems import bundle_lock
from apps.stems.artifacts import StemBundleNotFoundError, load_stem_bundle
from apps.stems.bundle_publish import PRESETS, publish_stems_local
from apps.stems.hydrate_runner import HydrateRunnerError, HydrateRunReport, hydrate_stable_ids
from tests.cloudsync.conftest import InMemoryAssetS3
from tests.cloudsync.test_stem_hydration_policy import (
    AT_RULE_192,
    SID,
    _flac_set,
    _hydrate,
    _mp3_set,
    _seed,
    _source,
)
from tests.stems.stem_set_support import mp3_parts_at, publish_result

pytestmark = [pytest.mark.requirement("STEM-16325"), pytest.mark.requires_audio_stack]


@pytest.mark.requirement("STEM-16325")
def test_policy_refused_leaves_no_tmp_hydrate_markers(
    tmp_path: Path, fake_s3, cfg, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] policy refuse hydrates [then] no .tmp-hydrate-* dirs remain, [else stop]."""
    stems_dir = tmp_path / "stems"
    entry = _seed(fake_s3, cfg, _flac_set(tmp_path / "scratch", _source(tmp_path, "a")))
    real = sf.available_formats
    monkeypatch.setattr(sf, "available_formats", lambda: {k: v for k, v in real().items() if k != "MP3"})

    outcome = _hydrate(tmp_path, fake_s3, cfg, entry, stems_dir)

    assert outcome.status == "error", outcome
    assert outcome.code == STEM_HYDRATE_POLICY_REFUSED
    assert outcome.reason is not None and outcome.reason.startswith(HYDRATE_REFUSED_NO_MP3_ENCODER)
    assert not stems_dir.exists() or list(stems_dir.iterdir()) == []
    with pytest.raises(StemBundleNotFoundError):
        load_stem_bundle(SID, stems_dir=stems_dir)
    parent = stems_dir.parent
    if parent.exists():
        assert not any(".tmp-hydrate-" in p.name for p in parent.rglob("*"))


@pytest.mark.requirement("STEM-16325")
def test_compliant_mp3_bundle_unchanged_after_hydrate(tmp_path: Path, fake_s3, cfg: object) -> None:
    """[if] compliant MP3 hydrates [then] bytes are unchanged, [else stop]."""
    stems_dir = tmp_path / "stems"
    files = _mp3_set(tmp_path / "scratch", _source(tmp_path, "a"))
    entry = _seed(fake_s3, cfg, files)

    outcome = _hydrate(tmp_path, fake_s3, cfg, entry, stems_dir)

    assert outcome.status == "hydrated", outcome
    assert outcome.reason is None
    assert {p.name: p.read_bytes() for p in (stems_dir / SID).iterdir()} == files


@pytest.mark.requirement("STEM-16325")
def test_hydrate_runner_reports_policy_refused_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] one policy refusal in a run [then] report counts it, [else stop]."""
    from apps.cloud import stem_index

    class _Source:
        def refresh_index(self, data_dir: Path, *, force: bool = False) -> None:
            return

    monkeypatch.setattr(
        "apps.stems.hydrate_runner.resolve_stem_hydration_source",
        lambda _data_dir: _Source(),
    )
    monkeypatch.setattr(
        stem_index,
        "load_cached_index",
        lambda _data_dir: {"bad": {"manifest.json": "0" * 64}, "good": {"manifest.json": "0" * 64}},
    )

    def _fake_hydrate(stable_id: str, **kwargs: object) -> HydrationOutcome:
        if stable_id == "bad":
            return HydrationOutcome(
                stable_id,
                "error",
                reason=HYDRATE_REFUSED_NO_MP3_ENCODER,
                code=STEM_HYDRATE_POLICY_REFUSED,
            )
        return HydrationOutcome(stable_id, "hydrated")

    monkeypatch.setattr("apps.stems.hydrate_runner.stem_hydration.hydrate_one", _fake_hydrate)

    with pytest.raises(HydrateRunnerError) as exc_info:
        hydrate_stable_ids(["bad", "good"], tmp_path / "data", refresh_index=False)
    report = exc_info.value.report
    assert report is not None
    assert isinstance(report, HydrateRunReport)
    assert report.policy_refused == 1
    assert report.hydrated == 1
    assert "1 policy refused" in str(exc_info.value)


@pytest.mark.requirement("STEM-16325")
def test_stems_hydrate_worker_stderr_includes_policy_refused_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] hydrate worker hits policy refusal [then] stderr names count, [else stop]."""
    from scripts import stems_hydrate_worker

    report = HydrateRunReport(hydrated=0, already_local=0, policy_refused=2, other_errors=0)

    def _raise_runner(*_args: object, **_kwargs: object) -> HydrateRunReport:
        raise HydrateRunnerError(
            "hydration failed: 2 policy refused, 0 other errors",
            report=report,
        )

    monkeypatch.setattr(stems_hydrate_worker, "hydrate_stable_ids", _raise_runner)

    with pytest.raises(SystemExit):
        stems_hydrate_worker.main(["--stable-id", "x", "--data-dir", str(tmp_path)])

    err = capsys.readouterr().err
    assert "policy refused" in err
    assert "2" in err


def test_shared_store_hydrate_stamps_quality_from_real_mp3(tmp_path: Path, fake_s3, cfg: CloudConfig) -> None:
    """[if] CBR MP3 hydrates into the store [then] byte-derived evidence lands, [else stop]."""
    stems_dir = tmp_path / "data" / "state" / "stems"
    files = _mp3_set(tmp_path / "scratch", _source(tmp_path, "shared"))
    entry = _seed(fake_s3, cfg, files)

    outcome = _hydrate(tmp_path, fake_s3, cfg, entry, stems_dir)

    assert outcome.status == "hydrated", outcome
    bundle = stems_dir / SID
    for name, data in files.items():
        if name != "manifest.json":
            assert (bundle / name).read_bytes() == data
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert manifest["quality_policy"] == {"version": 1, "ceiling_kbps": 256, "verdict": "compliant"}
    assert manifest["source"]["quality"]
    assert set(manifest["stem_quality"]) == set(manifest["files"])


def test_shared_store_hydrate_refuses_missing_source_and_keeps_old_generation(
    tmp_path: Path, fake_s3, cfg: CloudConfig
) -> None:
    """[if] the fetched source is absent [then] admission keeps the old generation, [else stop]."""
    stems_dir = tmp_path / "data" / "state" / "stems"
    source = _source(tmp_path, "missing")
    files = _mp3_set(tmp_path / "scratch", source)
    source.unlink()
    entry = _seed(fake_s3, cfg, files)
    old = stems_dir / SID
    old.mkdir(parents=True)
    (old / "manifest.json").write_bytes(b"old invalid generation")

    outcome = _hydrate(tmp_path, fake_s3, cfg, entry, stems_dir)

    assert outcome.status == "error", outcome
    assert outcome.reason is not None and "source" in outcome.reason.lower()
    assert {p.name: p.read_bytes() for p in old.iterdir()} == {"manifest.json": b"old invalid generation"}
    assert not any(".tmp-hydrate-" in p.name for p in stems_dir.iterdir())


_T = TypeVar("_T")
_WORKER_TIMEOUT = 30.0


def _start_worker(action: Callable[[], _T]) -> tuple[threading.Thread, Future[_T]]:
    """Keep worker exceptions visible to the asserting thread."""
    result: Future[_T] = Future()

    def run() -> None:
        try:
            result.set_result(action())
        except BaseException as exc:  # noqa: BLE001 - propagate every worker failure through the Future
            result.set_exception(exc)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def _join_workers(workers: list[threading.Thread]) -> None:
    for worker in workers:
        worker.join(timeout=_WORKER_TIMEOUT)
    assert not any(worker.is_alive() for worker in workers), "publication worker did not finish"


def _bundle_hashes(bundle: Path) -> dict[str, str]:
    return {
        str(p.relative_to(bundle)): hashlib.sha256(p.read_bytes()).hexdigest() for p in bundle.rglob("*") if p.is_file()
    }


def _assert_hydration_clean(data_dir: Path, stems_dir: Path) -> None:
    assert not any(".tmp-hydrate-" in p.name for p in data_dir.rglob("*"))
    assert not is_hydrate_pinned(stems_dir / SID)
    assert stem_hydration.hydrate_owner_snapshot(data_dir, SID) == (False, frozenset())


@pytest.mark.parametrize("local_wins", [False, True], ids=["no-contender", "late-local-winner"])
def test_shared_store_hydrate_rechecks_winner_after_staging(
    tmp_path: Path,
    fake_s3: InMemoryAssetS3,
    cfg: CloudConfig,
    monkeypatch: pytest.MonkeyPatch,
    local_wins: bool,
) -> None:
    """[if] a local render arrives during staging [then] hydration preserves it, [else stop]."""
    data_dir = tmp_path / "data"
    stems_dir = data_dir / "state" / "stems"
    source = _source(tmp_path, "race")
    files = _mp3_set(tmp_path / "scratch", source)
    entry = _seed(fake_s3, cfg, files)
    local_parts = mp3_parts_at(AT_RULE_192, seed=73, tmp=tmp_path / "local")
    assert all(hashlib.sha256(local_parts[part]).hexdigest() != entry[f"{part}.mp3"] for part in local_parts)
    staged, release = threading.Event(), threading.Event()
    real_fsync = bundle_lock.fsync_tree
    hydration_thread: threading.Thread | None = None

    def hydrate() -> HydrationOutcome:
        nonlocal hydration_thread
        hydration_thread = threading.current_thread()
        return _hydrate(tmp_path, fake_s3, cfg, entry, stems_dir)

    def pause_staged(root: Path) -> None:
        real_fsync(root)
        if (
            threading.current_thread() is hydration_thread
            and root.parent.name.endswith(".verify")
            and not staged.is_set()
        ):
            staged.set()
            assert release.wait(_WORKER_TIMEOUT), "hydration staging gate timed out"

    monkeypatch.setattr(bundle_lock, "fsync_tree", pause_staged)
    worker, result = _start_worker(hydrate)
    workers = [worker]
    winner: dict[str, str] = {}
    try:
        assert staged.wait(_WORKER_TIMEOUT), "hydration never reached initial staging flush"
        assert not (stems_dir / SID).exists()
        assert is_hydrate_pinned(stems_dir / SID)
        assert stem_hydration.hydrate_owner_snapshot(data_dir, SID)[0]
        if local_wins:
            contender, publication = _start_worker(
                lambda: publish_stems_local(
                    SID,
                    source,
                    publish_result(local_parts, "mp3"),
                    PRESETS["htdemucs-ov0.25"],
                    data_dir,
                    requested_codec="mp3",
                )
            )
            workers.append(contender)
            publication.result(timeout=_WORKER_TIMEOUT)
            winner = _bundle_hashes(stems_dir / SID)
            assert winner["manifest.json"] != entry["manifest.json"]
            assert all(winner[f"{part}.mp3"] != entry[f"{part}.mp3"] for part in local_parts)
    finally:
        release.set()
        _join_workers(workers)
        outcome = result.result(timeout=_WORKER_TIMEOUT)

    assert outcome.status == ("already_local" if local_wins else "hydrated"), outcome
    assert outcome.reason is None and outcome.code is None
    load_stem_bundle(SID, stems_dir=stems_dir)
    if local_wins:
        assert _bundle_hashes(stems_dir / SID) == winner
    else:
        for name, body in files.items():
            if name != "manifest.json":
                assert (stems_dir / SID / name).read_bytes() == body
        manifest = json.loads((stems_dir / SID / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["quality_policy"]["verdict"] == "compliant"
        assert manifest["source"]["quality"]
        assert set(manifest["stem_quality"]) == set(manifest["files"])
    _assert_hydration_clean(data_dir, stems_dir)


def test_shared_store_hydrate_holds_winner_lock_through_commit(
    tmp_path: Path,
    fake_s3: InMemoryAssetS3,
    cfg: CloudConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] hydration rechecks the winner [then] its lock lasts through the swap, [else stop]."""
    data_dir = tmp_path / "data"
    stems_dir = data_dir / "state" / "stems"
    source = _source(tmp_path, "locked")
    files = _mp3_set(tmp_path / "scratch", source)
    entry = _seed(fake_s3, cfg, files)
    local_parts = mp3_parts_at(AT_RULE_192, seed=83, tmp=tmp_path / "local")
    checked, release = threading.Event(), threading.Event()
    attempted, acquired = threading.Event(), threading.Event()
    hydration_locked, committed = threading.Event(), threading.Event()
    real_publish = stem_hydration.publish_bundle
    real_lock = bundle_lock.store_writer_lock
    real_replace = bundle_lock._replace_bundle_dir
    hydration_thread: threading.Thread | None = None

    def hydrate() -> HydrationOutcome:
        nonlocal hydration_thread
        hydration_thread = threading.current_thread()
        return _hydrate(tmp_path, fake_s3, cfg, entry, stems_dir)

    def gate_publish(
        bundle: Path,
        *,
        replaced: Callable[[Path], bool],
        staged_dir: Path,
        before_commit: Callable[[], None],
    ) -> None:
        def after_check() -> None:
            before_commit()
            assert hydration_locked.is_set(), "winner check ran outside the writer lock"
            checked.set()
            assert release.wait(_WORKER_TIMEOUT), "hydration winner gate timed out"

        real_publish(bundle, replaced=replaced, staged_dir=staged_dir, before_commit=after_check)

    @contextmanager
    def observe_lock(bundle: Path) -> Iterator[None]:
        contender = threading.current_thread() is not hydration_thread
        if contender:
            attempted.set()
        with real_lock(bundle):
            if contender:
                acquired.set()
                assert committed.is_set(), "local publisher acquired before hydration committed"
                assert all(
                    (bundle / name).read_bytes() == body for name, body in files.items() if name != "manifest.json"
                )
            else:
                hydration_locked.set()
            try:
                yield
            finally:
                if not contender:
                    hydration_locked.clear()

    def observe_replace(staging: Path, bundle: Path) -> None:
        real_replace(staging, bundle)
        if threading.current_thread() is hydration_thread and staging.parent.name.endswith(".verify"):
            assert hydration_locked.is_set(), "writer lock was released before replacement"
            committed.set()

    monkeypatch.setattr(stem_hydration, "publish_bundle", gate_publish)
    monkeypatch.setattr(bundle_lock, "store_writer_lock", observe_lock)
    monkeypatch.setattr(bundle_lock, "_replace_bundle_dir", observe_replace)
    worker, result = _start_worker(hydrate)
    workers = [worker]
    try:
        assert checked.wait(_WORKER_TIMEOUT), "hydration never reached its final winner check"
        contender, publication = _start_worker(
            lambda: publish_stems_local(
                SID,
                source,
                publish_result(local_parts, "mp3"),
                PRESETS["htdemucs-ov0.25"],
                data_dir,
                requested_codec="mp3",
            )
        )
        workers.append(contender)
        assert attempted.wait(_WORKER_TIMEOUT), "local publisher never attempted the writer lock"
        assert not acquired.wait(0.25), "local publisher entered during hydration's final check"
    finally:
        release.set()
        _join_workers(workers)
        outcome = result.result(timeout=_WORKER_TIMEOUT)

    assert outcome.status == "hydrated", outcome
    publication.result(timeout=_WORKER_TIMEOUT)
    assert committed.is_set() and acquired.is_set()
    load_stem_bundle(SID, stems_dir=stems_dir)
    assert all((stems_dir / SID / f"{part}.mp3").read_bytes() == body for part, body in local_parts.items())
    manifest = json.loads((stems_dir / SID / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["model"]["name"] == "htdemucs"
    _assert_hydration_clean(data_dir, stems_dir)
