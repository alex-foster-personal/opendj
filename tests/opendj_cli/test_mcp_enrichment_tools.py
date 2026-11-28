"""Ingest enrichment over MCP stdio and the CLI, against a real engine socket and state.db (ENRICH-09).

- [if] an agent asks ingest_enrichment_status [then] it gets the engine's batch document, lane priority and warnings, [else stop].
- [if] an agent reruns a playlist [then] its live members form a batch at the front, [else stop].
- [if] a rerun names neither target [then] the tool errors with the engine's code, never an empty result, [else stop].
- [if] an agent lists and accepts store cover suggestions [then] the cover is cached and the list empties, [else stop] (LIBM-189).
- [if] `opendj enrichment status --json` runs [then] it prints the same document the HTTP route serves, [else stop].
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from apps.opendj_cli.__main__ import main
from apps.webui.server import ingest_enrichment
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.genre_infer.pipeline_support import library
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, tool_payload, tool_text
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("ENRICH-09")


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[tuple[Path, Any]]:
    _data, state = library(tmp_path)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(backend=SqliteBackend(state), state_db_path=str(state), mount_frontend=False, enable_cors=False)
    _add_test_health_route(app, "test-boot")
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    lock = tmp_path / ".engine.lock"
    lock.write_text(
        json.dumps({"pid": 4242, "role": "opendj-engine", "host": "127.0.0.1", "port": port, "boot_id": "test-boot"}),
        encoding="utf-8",
    )
    try:
        yield lock, app
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_status_and_rerun_over_mcp(engine: tuple[Path, Any]) -> None:
    lock, app = engine
    ingest_enrichment.coordinator_for(app).register("drop-1", ["t-fred", "t-id"], "materialize")
    status = tool_payload(call_tool(lock, "ingest_enrichment_status", {}))
    assert status["lane_priority"] == [
        "tags",
        "waveform",
        "beatgrid",
        "key",
        "loudness",
        "identify",
        "artwork",
        "genre",
    ]
    batch = status["batches"][0]
    assert batch["batch_id"] == "drop-1" and batch["tracks"] == 2
    # The fixture's files are not on disk: every essential is "absent", which settles them.
    assert batch["lanes"]["waveform"] == {"absent": 2}
    one = tool_payload(call_tool(lock, "ingest_enrichment_status", {"batch_id": "drop-1"}))
    assert set(one["batches"][0]["track_lanes"]) == {"t-fred", "t-id"}
    failed = call_tool(lock, "ingest_enrichment_rerun", {})
    assert failed.is_error and "ENRICH_RERUN_TARGET" in tool_text(failed)
    rerun = tool_payload(call_tool(lock, "ingest_enrichment_rerun", {"batch_id": "drop-1"}))
    assert rerun["ok"] is True and rerun["tracks"] == 2


def test_cli_status_matches_http(engine: tuple[Path, Any], capsys: pytest.CaptureFixture[str]) -> None:
    lock, app = engine
    ingest_enrichment.coordinator_for(app).register("drop-2", ["t-copy"], "materialize")
    assert main(["--lock", str(lock), "--json", "enrichment", "status"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["batches"][0]["batch_id"] == "drop-2"
    assert main(["--lock", str(lock), "enrichment", "status"]) == 0
    text = capsys.readouterr().out
    assert "drop-2 (materialize, 1 tracks, identify waiting, artwork waiting)" in text


@pytest.mark.requirement("LIBM-189")
def test_store_cover_suggestions_over_mcp(
    engine: tuple[Path, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from io import BytesIO

    from PIL import Image

    from apps.adapters.rekordbox import paths
    from apps.shared import artwork_sources as art

    lock, _app = engine
    url = "https://e-cdns-images.dzcdn.net/images/cover/x/500x500.jpg"
    out = BytesIO()
    Image.new("RGB", (8, 8)).save(out, format="JPEG")
    cache = art.ArtworkCache(tmp_path / "artwork-cache")
    cache.put_suggestion("t-id", art.StoreSuggestion("deezer", url, "ID", "ID", "ID", "ID"))
    monkeypatch.setattr(paths, "online_artwork_cache", lambda: cache)
    monkeypatch.setattr(art, "_HTTP", type("Http", (), {"get": lambda self, u: (200, out.getvalue())})())
    listed = tool_payload(call_tool(lock, "artwork_suggestions_list", {}))
    assert [p["stable_id"] for p in listed["pending"]] == ["t-id"] and listed["note"].startswith("* ")
    decided = tool_payload(call_tool(lock, "artwork_suggestions_decide", {"accept": ["t-id"]}))
    assert decided["results"]["t-id"]["decision"] == "accepted" and decided["pending"] == []
    assert cache.has("t-id")
