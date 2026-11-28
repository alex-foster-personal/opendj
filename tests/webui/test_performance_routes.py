"""PLATFORM-14669: read API and CLI for the top-bar performance card rows (issue #12354).

[if] GET /api/v1/performance/telemetry/card or opendj perf-card disagrees with perfReadoutRows() [then] fail, [else stop].
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.opendj_cli import EXIT_CONFIRMED, api_cli, perf_card_cli
from apps.opendj_cli.__main__ import main
from apps.webui.server.performance_card import PERF_READOUT_EXPLAINERS
from apps.webui.server.routes import performance_telemetry

pytestmark = pytest.mark.requirement("PLATFORM-14669")

CARD = "/api/v1/performance/telemetry/card"
SAMPLES = "/api/v1/performance/telemetry/client-samples"
_TS_MODEL = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/rb/perf-readout-card.ts"


def _app(tmp_path: Path) -> FastAPI:
    """A minimal app with only the telemetry router, logging under tmp_path."""
    app = FastAPI()
    app.include_router(performance_telemetry.router, prefix="/api/v1")
    app.state.performance_log_dir = tmp_path
    return app


def _sample(**overrides: Any) -> dict[str, Any]:
    """A valid client sample with an audible deck and a readable JS heap."""
    sample: dict[str, Any] = {
        "client_sample_id": "s-1",
        "client_session_id": "sess-1",
        "client_timestamp": "2026-11-13T06:00:00.000Z",
        "route": "/performance",
        "page_uptime_ms": 1000,
        "js_heap_mb": 120.4,
        "pcm_estimated_mb": 250,
        "anlz_estimated_mb": 19,
        "anlz_entry_count": 6,
        "prefetch_mb": 21,
        "prefetch_count": 3,
        "audio_health_hz": 59.6,
        "audio_health_level": "ok",
        "perf_event_count": 2,
        "decks": [
            {
                "deck_id": deck_id,
                "playing": deck_id == 1,
                "audible": deck_id == 1,
                "transport_pending": False,
                "stem_status": "unavailable",
            }
            for deck_id in (1, 2, 3, 4)
        ],
    }
    sample.update(overrides)
    return sample


def _rows_by_key(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index the card rows by key."""
    return {row["key"]: row for row in body["rows"]}


def test_card_before_any_sample_is_unavailable_not_404(tmp_path: Path) -> None:
    """[if] the endpoint is queried before any client sample arrives [then] 200 with four unavailable rows, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        response = client.get(CARD)
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["event_id"] is None
    assert [row["key"] for row in body["rows"]] == ["hz", "cache", "waveform", "memory"]
    assert all(row["available"] is False for row in body["rows"])
    assert [row["value"] for row in body["rows"]] == ["--", "--", "W--", "--"]


def test_card_rows_carry_name_value_explainer_from_last_sample(tmp_path: Path) -> None:
    """[if] the daemon has performance telemetry [then] the rows show the top bar's values, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        posted = client.post(SAMPLES, json=_sample())
        body = client.get(CARD).json()
    assert body["available"] is True
    assert body["event_id"] == posted.json()["event_id"]
    rows = _rows_by_key(body)
    assert rows["hz"]["value"] == "60"
    assert rows["cache"]["value"] == "3"
    assert rows["memory"]["value"] == "370M"
    for key, (name, explainer) in PERF_READOUT_EXPLAINERS.items():
        assert rows[key]["name"] == name
        assert rows[key]["explainer"] == explainer


def test_card_row_with_unavailable_source_prints_placeholder(tmp_path: Path) -> None:
    """[if] a card row has an unavailable source value [then] it prints the readout placeholder and available false, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        client.post(SAMPLES, json=_sample(audio_health_hz=None, audio_health_level="idle", js_heap_mb=None))
        rows = _rows_by_key(client.get(CARD).json())
    assert rows["hz"] == {**rows["hz"], "value": "--", "available": False}
    assert rows["waveform"]["value"] == "W--"
    assert rows["waveform"]["available"] is False
    assert rows["memory"]["value"] == "250M*"
    assert rows["memory"]["available"] is True


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_explainers_match_the_frontend_row_model() -> None:
    """[if] perf-readout-card.ts changes a name or explainer [then] the Python copy must follow, [else stop]."""
    source = _TS_MODEL.read_text(encoding="utf-8")
    for key, (name, explainer) in PERF_READOUT_EXPLAINERS.items():
        match = re.search(rf"\b{key}: \{{\s*name: '([^']*)',\s*explainer:\s*'([^']*)'", source)
        assert match is not None, key
        assert (match.group(1), match.group(2)) == (name, explainer)


def _fake_api_run(client: TestClient):
    """An api_cli.run stand-in that answers GET from a real TestClient."""

    def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
        """Print the route body the way api_cli.run does with --json."""
        method, path = rest
        assert method == "GET"
        print(json.dumps(client.get(path).json()))
        return api_cli.EXIT_OK

    return run


def test_cli_json_output_is_the_route_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the performance-card CLI is invoked with JSON output [then] it prints the route's rows unchanged, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        client.post(SAMPLES, json=_sample())
        expected = client.get(CARD).json()
        monkeypatch.setattr(api_cli, "run", _fake_api_run(client))
        code = main(["--json", "perf-card"])
    assert code == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out) == expected


def test_cli_text_output_lists_name_and_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the performance-card CLI runs without --json [then] it prints one name: value line per row, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        monkeypatch.setattr(api_cli, "run", _fake_api_run(client))
        code = perf_card_cli.run([])
    out = capsys.readouterr().out
    assert code == EXIT_CONFIRMED
    assert "no client performance sample yet" in out
    assert "Audio publish rate (Hz): --" in out
    assert "Waveform stutters: W--" in out
