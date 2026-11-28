"""HTTP summaries for cached own-fast sidecars (issue #15209).

[if] this module tests the route [then] its requirement intent is explicit, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.analysis_structure import fast_sidecar, pipeline
from apps.analysis_structure.fast_segment import PRODUCER, PRODUCER_VERSION, segment
from apps.webui.server.routes import library_structure
from apps.webui.server.routes.library_structure import router

pytestmark = pytest.mark.requirement("STRUCTUI-16242")


def _app(root: Path) -> FastAPI:
    app = FastAPI()
    app.state.state_db_path = root / "state" / "state.db"
    app.include_router(router, prefix="/api/v1")
    return app


def _write(root: Path, stable_id: str) -> None:
    path = fast_sidecar.fast_path(root, stable_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Synthesized JSON input: this is the current own-fast sidecar shape.
    path.write_text(
        json.dumps(
            {
                "schema": fast_sidecar.SCHEMA,
                "stable_id": stable_id,
                "grid_digest": "grid",
                "producer": PRODUCER,
                "producer_version": PRODUCER_VERSION,
                "audio_rev": "audio",
                "status": "ok",
                "sections": [
                    {
                        "start_s": 0.0,
                        "end_s": 16.0,
                        "label": "model",
                        "dj_label": "intro",
                        "start_bar": 0,
                        "bars": 16,
                    },
                    {
                        "start_s": 16.0,
                        "end_s": 32.0,
                        "label": "model chorus",
                        "dj_label": "chorus",
                        "start_bar": 16,
                        "bars": 16,
                        "confidence": 0.8,
                        "energy": {"score_db": -4.0},
                    },
                ],
                "moments": [],
            }
        ),
        encoding="utf-8",
        newline="\n",
    )


@pytest.mark.requirement("STRUCTUI-16242")
def test_route_returns_sections_and_null_for_missing_id(tmp_path: Path):
    """[if] one requested sidecar is missing [then] only that id is null [else stop]."""
    _write(tmp_path, "s1")
    with TestClient(_app(tmp_path)) as client:
        response = client.get("/api/v1/library/structure?ids=s1,missing,s1")
    assert response.status_code == 200
    assert response.json() == {
        "structures": {
            "s1": {
                "source": "own-fast",
                "sections": [
                    {"label": "intro", "family": "edge", "start_bar": 0, "confidence": None, "uncertain": False},
                    {"label": "chorus", "family": "drop", "start_bar": 16, "confidence": 0.8, "uncertain": False},
                ],
                "bars_to_first_drop": None,
            },
            "missing": None,
        }
    }


@pytest.mark.requirement("STRUCTUI-16242")
def test_real_segment_writer_and_http_route_report_first_drop(tmp_path: Path):
    """[if] the real producer writes a sidecar [then] HTTP reports its measured drop [else stop]."""
    from tests.analysis_structure.test_fast_segment import CLASSIC, FPS, _grid, _peaks

    peaks = _peaks(CLASSIC)
    result = segment(peaks, _grid(peaks), peaks.shape[0] / FPS)
    assert result["status"] == "ok"
    stable_id = "producer-path"
    fast_sidecar._write(
        tmp_path,
        {
            **fast_sidecar._base(stable_id, "synthetic-grid"),
            **result,
            "audio_rev": "synthetic-audio",
        },
    )
    with TestClient(_app(tmp_path)) as client:
        response = client.get(f"/api/v1/library/structure?ids={stable_id},missing")
    assert response.status_code == 200
    body = response.json()["structures"]
    assert body["producer-path"]["sections"]
    assert [section["start_bar"] for section in body["producer-path"]["sections"]] == [0, 16, 32, 64, 80, 96, 128]
    assert body["producer-path"]["bars_to_first_drop"] == 32
    assert body["missing"] is None


@pytest.mark.requirement("STRUCTUI-16242")
def test_all_in_one_only_sidecar_is_not_an_own_fast_summary(tmp_path: Path):
    """[if] only the other producer has a sidecar [then] own-fast is null [else stop]."""
    pipeline.write_sidecar(
        tmp_path,
        pipeline.build_sidecar(
            "allinone-only",
            {"status": "ok", "segments": [{"start": 0.0, "end": 16.0, "label": "intro"}]},
            [0.0, 8.0],
            {"backend": "synthetic", "backend_version": "1"},
        ),
    )
    with TestClient(_app(tmp_path)) as client:
        response = client.get("/api/v1/library/structure?ids=allinone-only")
    assert response.status_code == 200
    assert response.json() == {"structures": {"allinone-only": None}}


@pytest.mark.requirement("STRUCTUI-16242")
def test_route_rejects_invalid_and_oversized_id_batches(tmp_path: Path):
    """[if] ids exceed route bounds [then] HTTP returns 422 before reads [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        assert client.get("/api/v1/library/structure").status_code == 422
        assert client.get("/api/v1/library/structure?ids=../bad").status_code == 422
        assert client.get("/api/v1/library/structure?ids=" + ",".join(f"s{i}" for i in range(201))).status_code == 422
        assert client.get("/api/v1/library/structure?ids=" + ("x" * 257)).status_code == 422
        assert client.get("/api/v1/library/structure?ids=%20%20").status_code == 422
        assert client.get("/api/v1/library/structure?ids=,,,").status_code == 422
        assert client.get("/api/v1/library/structure?ids=" + ",".join("same" for _ in range(201))).status_code == 422


@pytest.mark.requirement("STRUCTUI-16242")
def test_invalid_request_never_reaches_cache_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[if] ids are invalid [then] the route rejects before any cache read [else stop]."""

    def fail_read(*args: object, **kwargs: object) -> None:
        raise AssertionError("invalid request reached cache reader")

    class FailingService:
        read_cached_own_fast = fail_read

    def fail_service() -> FailingService:
        return FailingService()

    monkeypatch.setattr(library_structure, "build_service", fail_service)
    with TestClient(_app(tmp_path)) as client:
        for value in ("../bad", "a/b", "a\\b", "C:track", "bad%00id", ",,,"):
            assert client.get(f"/api/v1/library/structure?ids={value}").status_code == 422


def test_production_router_discovery_finds_library_structure():
    """[if] production routers are discovered [then] library structure is mounted [else stop]."""
    from apps.webui.server import app_wiring
    from apps.webui.server import routes as routes_package

    routers = app_wiring._routers_under(routes_package)
    assert router in routers
