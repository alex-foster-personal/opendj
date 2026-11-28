"""OJ's stems_state, stems_generate and stems_job against a real engine on loopback.

[if] stems_generate posts an unrunnable tier or runs ungated, or stems_state hides a bundle [then] OJ wastes GPU or lies, [else stop].

The shared ``oj_tool_rig`` engine reads stems from the real ``data/`` stems dir,
so this file serves its own engine over temp stems and data dirs, and reuses the
rig's seed and :class:`OjRig` caller. No test here starts a separation: a valid
tier would make ``POST /api/v1/stems/generate`` spawn a real worker, so only
refused tiers are sent, and the request log proves nothing was posted.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import Request, Response

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.webui.server.app import create_app
from apps.webui.server.routes import stem_tiers
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, seed_library
from tests.waits import start_uvicorn_in_thread
from tests.webui.test_stems_hydration import _manifest_bytes, _wav_bytes

#: The seeded track that has a valid stem bundle on disk; the others have none.
BUNDLED_ID = "oj-001"


@dataclass
class StemsRig:
    """The OJ caller plus every request the engine saw, as ``METHOD path``."""

    oj: OjRig
    seen: list[str] = field(default_factory=list)


def _write_bundle(stems_dir: Path, stable_id: str) -> None:
    bundle = stems_dir / stable_id
    bundle.mkdir(parents=True)
    (bundle / "manifest.json").write_bytes(_manifest_bytes(stable_id))
    for part in ("vocals", "drums", "bass", "other"):
        (bundle / f"{part}.wav").write_bytes(_wav_bytes())


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[StemsRig]:
    root = tmp_path_factory.mktemp("oj-stems")
    data_dir = root / "data"
    stems_dir = root / "stems"
    db = data_dir / "state" / "state.db"
    db.parent.mkdir(parents=True)
    seed_library(db, SEED_TRACKS)
    _write_bundle(stems_dir, BUNDLED_ID)
    app = create_app(
        backend=SqliteBackend(db),
        hostname="test-host",
        state_db_path=str(db),
        mount_frontend=False,
        client_error_log_dir=root / "client-errors",
        client_event_log_dir=root / "client-events",
        stem_roots=[stems_dir],
    )
    app.state.data_dir = data_dir
    app.state.stems_dir = stems_dir
    seen: list[str] = []

    @app.middleware("http")
    async def _record(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        seen.append(f"{request.method} {request.url.path}")
        return await call_next(request)

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server, thread = start_uvicorn_in_thread(config, what="the OJ stems tool engine")
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield StemsRig(oj=OjRig(base_url=f"http://127.0.0.1:{port}"), seen=seen)
    finally:
        server.should_exit = True
        thread.join(timeout=15.0)


def _runnable_tiers(rig: StemsRig) -> list[str]:
    response = httpx.get(f"{rig.oj.base_url}/api/v1/stems/tiers")
    response.raise_for_status()
    return [row["key"] for row in response.json() if row["availability"] == "AVAILABLE" and row["runnable_here"]]


def _refused(rig: StemsRig, tier: str) -> ToolFailure:
    """Run stems_generate with ``tier`` and return its failure; asserts nothing was posted or started."""
    rig.seen.clear()
    with pytest.raises(ToolFailure) as caught:
        rig.oj.run_tool("stems_generate", {"stable_id": "oj-002", "tier": tier})
    assert rig.seen == ["GET /api/v1/stems/tiers"]
    assert stem_tiers._JOBS == {}
    return caught.value


def test_a_tier_the_engine_does_not_list_is_refused_naming_the_allowed_tiers(rig: StemsRig) -> None:
    """[if] stems_generate gets tier XL [then] it fails invalid_arguments naming every runnable tier and posts nothing, [else stop]."""
    allowed = _runnable_tiers(rig)
    assert allowed, "this engine lists no runnable tier, so the refusal names nothing"
    failure = _refused(rig, "XL")
    assert failure.code == "invalid_arguments"
    assert f"Allowed tiers: {', '.join(allowed)}" in failure.message


def test_a_listed_tier_that_is_not_available_is_refused_with_its_reason(rig: StemsRig) -> None:
    """[if] stems_generate gets a listed but not AVAILABLE tier [then] it fails invalid_arguments with why, posts nothing, [else stop]."""
    response = httpx.get(f"{rig.oj.base_url}/api/v1/stems/tiers")
    unavailable = [row for row in response.json() if row["availability"] != "AVAILABLE"]
    assert unavailable, "the ladder has no unavailable rung to refuse"
    failure = _refused(rig, unavailable[0]["key"].lower())
    assert failure.code == "invalid_arguments"
    assert unavailable[0]["availability"] in failure.message


def test_stems_state_of_a_bundled_track_is_the_engine_state_body(rig: StemsRig) -> None:
    """[if] stems_state reads a track with a bundle on disk [then] it returns the engine's state body, local, [else stop]."""
    result = rig.oj.run_tool("stems_state", {"stable_id": BUNDLED_ID})
    direct = httpx.get(f"{rig.oj.base_url}/api/v1/tracks/{BUNDLED_ID}/stems/state").json()
    assert result == direct
    assert result["stable_id"] == BUNDLED_ID
    assert result["state"] == "local"


def test_stems_state_of_a_track_without_stems_is_none(rig: StemsRig) -> None:
    """[if] stems_state reads a seeded track with no bundle and no cloud [then] its state is none, [else stop]."""
    assert rig.oj.run_tool("stems_state", {"stable_id": "oj-003"})["state"] == "none"


def test_stems_job_of_an_unknown_id_fails_engine_error_naming_404(rig: StemsRig) -> None:
    """[if] stems_job gets an id no job has [then] it fails engine_error naming 404 (the contract's not_found), [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.oj.run_tool("stems_job", {"job_id": "no-such-job"})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


@pytest.mark.requirement("OJ-17088")
@pytest.mark.parametrize(("returncode", "state"), [(0, "done"), (7, "failed")])
def test_stems_job_reads_a_real_owned_process_until_it_exits(
    rig: StemsRig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returncode: int, state: str
) -> None:
    """[if] a stems process exits [then] its real read route reports the exit state, [else stop]."""
    # Synthesized registry metadata provides coverage of the real status route;
    # this harmless process is not a separation or evidence of generation.
    command = [sys.executable, "-c", "import sys; sys.exit(int(sys.stdin.readline()))"]
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, text=True)
    job_id = f"check-owned-process-{returncode}"
    monkeypatch.setitem(
        stem_tiers._JOBS,
        job_id,
        {
            "job_id": job_id,
            "stable_id": "oj-002",
            "tier": "M",
            "where": "local",
            "command": command,
            "log": str(tmp_path / "owned-process.log"),
            "proc": proc,
        },
    )
    try:
        rig.seen.clear()
        running = rig.oj.run_tool("stems_job", {"job_id": job_id})
        assert (running["job_id"], running["state"], running["returncode"]) == (job_id, "running", None)
        assert proc.stdin is not None
        proc.stdin.write(f"{returncode}\n")
        proc.stdin.close()
        assert proc.wait(timeout=5.0) == returncode
        finished = rig.oj.run_tool("stems_job", {"job_id": job_id})
        assert (finished["job_id"], finished["state"], finished["returncode"]) == (job_id, state, returncode)
        assert rig.seen == [f"GET /api/v1/stems/jobs/{job_id}"] * 2
    finally:
        if proc.poll() is None:
            proc.terminate()
        if proc.stdin is not None:
            proc.stdin.close()
        proc.wait(timeout=5.0)


@pytest.mark.parametrize(
    "args", [{"stable_id": "oj-001"}, {"stable_id": " ", "tier": "M"}, {"stable_id": "oj-001", "tier": 3}]
)
def test_stems_generate_bad_arguments_fail_before_any_request(rig: StemsRig, args: dict[str, object]) -> None:
    """[if] stems_generate lacks a tier or gets a blank id or a number tier [then] it fails invalid_arguments, sends nothing, [else stop]."""
    rig.seen.clear()
    with pytest.raises(ToolFailure) as caught:
        rig.oj.run_tool("stems_generate", args)
    assert caught.value.code == "invalid_arguments"
    assert rig.seen == []


def test_generate_is_confirm_gated_and_the_reads_are_not(rig: StemsRig) -> None:
    """[if] the stems tools are registered [then] stems_generate is confirm and stems_state and stems_job are read, [else stop]."""
    assert {name: rig.oj.tool(name).gate for name in ("stems_generate", "stems_job", "stems_state")} == {
        "stems_generate": "confirm",
        "stems_job": "read",
        "stems_state": "read",
    }
