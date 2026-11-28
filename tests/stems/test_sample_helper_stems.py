"""Real-path HTTP coverage for sample-helper stem selection.

Generated WAV files exercise the validated bundle and streaming contracts;
they are not evidence that a Demucs model ran. Queue tests use the production
engine adapter and a real JobStore, so a queued response is only reported as
the stored job hand-off it actually is.
"""

from __future__ import annotations

import json
import wave
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.app_jobs import _register_job_kinds
from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.runner import JobRunner
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.sample_helper_stems import enqueue_sample_helper_stems
from apps.shared.state.db import open_rw
from apps.stems.artifacts import STEM_PARTS, load_stem_bundle
from apps.webui.server.routes import sample_helper_stems, stems
from tests.health_lights.fixtures import seed_track


STABLE_ID = "sample-track"


def _write_wav(path: Path, *, frames: int = 24) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(44_100)
        output.writeframes(b"\x00\x00\x10\x00" * frames)


def _write_demucs_bundle(
    root: Path,
    stable_id: str = STABLE_ID,
    *,
    frames: int = 24,
    manifest_only: bool = False,
) -> Path:
    bundle = root / stable_id
    bundle.mkdir(parents=True)
    manifest = {
        "schema_version": 1,
        "stable_id": stable_id,
        "model": {"name": "hdemucs", "version": "4.0.1"},
        "source": {"path": "source.wav", "sha256": "a" * 64},
        "layout": "demucs4",
        "files": {part: f"{part}.wav" for part in STEM_PARTS},
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    if not manifest_only:
        for part in STEM_PARTS:
            _write_wav(bundle / f"{part}.wav", frames=frames)
    return bundle


def _app(
    tmp_path: Path,
    *,
    roots: tuple[Path, ...] | None = None,
    with_enqueue: bool = False,
) -> tuple[FastAPI, Path]:
    data_dir = tmp_path / "data"
    state_db = data_dir / "state" / "state.db"
    open_rw(state_db).close()
    audio = tmp_path / "music" / "sample.wav"
    _write_wav(audio)
    seed_track(state_db, STABLE_ID, str(audio))

    stems_root = data_dir / "state" / "stems"
    app = FastAPI()
    app.include_router(sample_helper_stems.router, prefix="/api/v1")
    app.include_router(stems.router, prefix="/api/v1")
    app.state.state_db_path = state_db
    app.state.stems_dir = stems_root
    app.state.stem_roots = roots or (stems_root,)
    if with_enqueue:
        app.state.sample_helper_stems_enqueue = enqueue_sample_helper_stems
    return app, audio


def test_existing_valid_bundle_streams_only_its_real_part(tmp_path: Path) -> None:
    """[if] a complete validated bundle exists [then] only its selected bytes are playable, [else stop]."""
    app, _audio = _app(tmp_path)
    bundle_dir = _write_demucs_bundle(app.state.stems_dir)
    expected = (bundle_dir / "vocals.wav").read_bytes()

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/sample-helper/stems",
            json={"stable_id": STABLE_ID, "part": "vocals"},
        )
        streamed = client.get(response.json()["preview_url"])

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "ready",
        "stable_id": STABLE_ID,
        "part": "vocals",
        "preview_url": f"/api/v1/tracks/{STABLE_ID}/stems/vocals",
    }
    assert streamed.status_code == 200, streamed.text
    assert streamed.content == expected
    loaded = load_stem_bundle(STABLE_ID, stems_dir=app.state.stems_dir, roots=app.state.stem_roots)
    assert loaded.files["vocals"].read_bytes() == streamed.content


def test_existing_bundle_wins_without_source_audio_or_enqueue_facility(tmp_path: Path) -> None:
    """[if] a validated bundle exists [then] source and separation availability do not block reuse, [else stop]."""
    app, audio = _app(tmp_path)
    _write_demucs_bundle(app.state.stems_dir)
    audio.unlink()

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/sample-helper/stems",
            json={"stable_id": STABLE_ID, "part": "drums"},
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"


def test_secondary_valid_bundle_survives_corrupt_primary(tmp_path: Path) -> None:
    """[if] the primary candidate is corrupt and a lower root is valid [then] the valid root is used, [else stop]."""
    primary = tmp_path / "primary"
    secondary = tmp_path / "secondary"
    app, _audio = _app(tmp_path, roots=(primary, secondary))
    _write_demucs_bundle(primary, manifest_only=True)
    secondary_bundle = _write_demucs_bundle(secondary)

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/sample-helper/stems",
            json={"stable_id": STABLE_ID, "part": "bass"},
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"
    assert (secondary_bundle / "bass.wav").is_file()


def test_invalid_or_incomplete_bundle_never_reports_ready(tmp_path: Path) -> None:
    """[if] a candidate has no valid complete layout [then] the route refuses explicitly, [else stop]."""
    app, _audio = _app(tmp_path)
    _write_demucs_bundle(app.state.stems_dir, manifest_only=True)

    with TestClient(app) as client:
        manifest_only = client.post(
            "/api/v1/sample-helper/stems",
            json={"stable_id": STABLE_ID, "part": "vocals"},
        )

    assert manifest_only.status_code == 422
    assert manifest_only.json()["detail"]["code"] == "STEM_ARTIFACT_INVALID"

    app, _audio = _app(tmp_path / "misaligned")
    _write_demucs_bundle(app.state.stems_dir, frames=24)
    _write_wav(app.state.stems_dir / STABLE_ID / "drums.wav", frames=200)
    with TestClient(app) as client:
        misaligned = client.post(
            "/api/v1/sample-helper/stems",
            json={"stable_id": STABLE_ID, "part": "drums"},
        )
    assert misaligned.status_code == 422
    assert misaligned.json()["detail"]["code"] == "STEM_ARTIFACT_INVALID"


def test_missing_part_and_resolution_only_refuse_without_enqueue(tmp_path: Path) -> None:
    """[if] the requested part is absent or resolution-only has no bundle [then] no job is created, [else stop]."""
    app, _audio = _app(tmp_path, with_enqueue=True)
    roformer = app.state.stems_dir / STABLE_ID
    roformer.mkdir(parents=True)
    (roformer / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 3,
                "stable_id": STABLE_ID,
                "layout": "roformer2",
                "model": {"name": "roformer", "version": "1"},
                "source": {"path": "source.wav", "sha256": "b" * 64},
                "audio": {"sample_rate": 44_100, "frame_count": 24, "channels": 2},
                "files": {"vocals": "vocals.wav", "instrumental": "instrumental.wav"},
            }
        ),
        encoding="utf-8",
    )
    _write_wav(roformer / "vocals.wav")
    _write_wav(roformer / "instrumental.wav")

    with TestClient(app) as client:
        missing_part = client.post(
            "/api/v1/sample-helper/stems",
            json={"stable_id": STABLE_ID, "part": "drums"},
        )
        resolution = client.post(
            "/api/v1/sample-helper/stems",
            json={
                "stable_id": "not-yet-separated",
                "part": "vocals",
                "enqueue_if_missing": False,
            },
        )

    assert missing_part.status_code == 503
    assert missing_part.json()["detail"]["code"] == "STEMS_UNAVAILABLE"
    assert resolution.status_code == 503
    assert resolution.json()["detail"]["code"] == "STEMS_UNAVAILABLE"


def test_real_engine_adapter_enqueues_and_adopts_one_job_row(tmp_path: Path) -> None:
    """[if] the registered engine has real job facilities [then] repeated picks adopt one stored stems row, [else stop]."""
    app, _audio = _app(tmp_path)
    cfg = EngineConfig(data_dir=tmp_path / "data")
    store = JobStore(cfg.jobs_db, boot_id="sample-helper-test", owner_pid=1)
    runner = JobRunner(store)
    _register_job_kinds(app)
    app.state.engine_cfg = cfg
    app.state.jobs_store = store
    app.state.jobs_runner = runner
    app.state.sample_helper_stems_enqueue = enqueue_sample_helper_stems

    try:
        with TestClient(app) as client:
            first = client.post(
                "/api/v1/sample-helper/stems",
                json={"stable_id": STABLE_ID, "part": "drums"},
            )
            adopted = client.post(
                "/api/v1/sample-helper/stems",
                json={"stable_id": STABLE_ID, "part": "vocals"},
            )

        assert first.status_code == 202, first.text
        assert adopted.status_code == 202, adopted.text
        assert adopted.json()["job_id"] == first.json()["job_id"]
        rows = store.list()
        assert len(rows) == 1
        assert rows[0]["kind"] == "stems.separate"
        assert rows[0]["status"] == "queued"
        assert rows[0]["payload"]["stable_ids"] == [STABLE_ID]
        assert rows[0]["payload"]["data_dir"] == str(cfg.data_dir)
    finally:
        store.close()


def test_missing_engine_facilities_refuse_as_unavailable(tmp_path: Path) -> None:
    """[if] any required engine facility is absent [then] the route refuses before enqueueing, [else stop]."""
    app, _audio = _app(tmp_path)
    app.state.sample_helper_stems_enqueue = enqueue_sample_helper_stems

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/sample-helper/stems",
            json={"stable_id": STABLE_ID, "part": "vocals"},
        )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "STEMS_UNAVAILABLE"
