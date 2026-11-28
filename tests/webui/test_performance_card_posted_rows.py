"""The performance card serves the rows the page posted (issue #15760).

``GET /api/v1/performance/telemetry/card`` used to rebuild its rows from the raw
client sample even when the sample carried the ``readout_rows`` the page drew,
so the card (and ``opendj perf-card``) printed ``W--`` for a waveform the page
showed as ``W3``. The posted rows now win, unchanged and in posted order; the
rebuild is the fallback when none were posted.

[if] the card's rows disagree with the readout_rows the page posted with the last sample [then] fail, [else stop].
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.performance_card import PERF_READOUT_EXPLAINERS, perf_card_rows
from apps.webui.server.routes import performance_telemetry

pytestmark = pytest.mark.requirement("PLATFORM-16936")

CARD = "/api/v1/performance/telemetry/card"
SAMPLES = "/api/v1/performance/telemetry/client-samples"


def _app(tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.include_router(performance_telemetry.router, prefix="/api/v1")
    app.state.performance_log_dir = tmp_path
    return app


def _posted(key: str, value: str, detail: str) -> dict[str, str]:
    name, explainer = PERF_READOUT_EXPLAINERS[key]  # type: ignore[index]
    return {"key": key, "name": name, "value": value, "explainer": explainer, "detail": detail}


POSTED_ROWS = [
    _posted("hz", "58", "57.9 Hz publish rate, level ok"),
    _posted("cache", "2", "2 tracks prefetched, ~14 MB"),
    _posted("waveform", "W3", "3 late paint frames in the last 10 s"),
    _posted("memory", "512M", "this page ~370 MB + engine 142 MB"),
]


def _sample(**overrides: Any) -> dict[str, Any]:
    sample: dict[str, Any] = {
        "client_sample_id": "s-1",
        "client_session_id": "sess-1",
        "client_timestamp": "2026-11-25T06:00:00.000Z",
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


def _without_available(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in row.items() if k != "available"} for row in rows]


def test_posted_rows_are_served_unchanged_by_the_read_model() -> None:
    """[if] the sample carries readout_rows with waveform W3 [then] perf_card_rows returns them unchanged, [else stop]."""
    rows = perf_card_rows(_sample(readout_rows=POSTED_ROWS))
    assert _without_available(rows) == POSTED_ROWS
    assert next(row for row in rows if row["key"] == "waveform")["value"] == "W3"
    assert all(row["available"] is True for row in rows)


def test_posted_rows_are_served_unchanged_by_the_card_route(tmp_path: Path) -> None:
    """[if] the page posted readout_rows with the last sample [then] GET /card serves them unchanged, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        posted = client.post(SAMPLES, json=_sample(readout_rows=POSTED_ROWS))
        assert posted.status_code == 202, posted.text
        body = client.get(CARD).json()
    assert body["available"] is True
    assert body["event_id"] == posted.json()["event_id"]
    assert _without_available(body["rows"]) == POSTED_ROWS


def test_posted_rows_keep_the_posted_order() -> None:
    """[if] the page posted its rows in another order [then] the card keeps that order, [else stop]."""
    reordered = [POSTED_ROWS[2], POSTED_ROWS[0], POSTED_ROWS[3], POSTED_ROWS[1]]
    rows = perf_card_rows(_sample(readout_rows=reordered))
    assert [row["key"] for row in rows] == ["waveform", "hz", "memory", "cache"]


def test_posted_placeholder_row_is_unavailable() -> None:
    """[if] a posted row prints the -- placeholder [then] it is available false, like a rebuilt one, [else stop]."""
    idle = [*POSTED_ROWS[:2], _posted("waveform", "W--", "no waveform drawn yet"), POSTED_ROWS[3]]
    rows = {row["key"]: row for row in perf_card_rows(_sample(readout_rows=idle))}
    assert rows["waveform"]["value"] == "W--"
    assert rows["waveform"]["available"] is False
    assert rows["hz"]["available"] is True


@pytest.mark.parametrize("readout_rows", [None, []], ids=["absent", "empty"])
def test_without_posted_rows_the_rows_are_rebuilt_as_before(readout_rows: list[Any] | None) -> None:
    """[if] the sample has no readout_rows or an empty list [then] the rows are the rebuilt ones, [else stop]."""
    plain = _sample()
    with_field = _sample(readout_rows=readout_rows)
    assert perf_card_rows(with_field) == perf_card_rows(plain)
    rows = {row["key"]: row for row in perf_card_rows(with_field)}
    assert rows["hz"]["value"] == "60"
    assert rows["waveform"]["value"] == "W--"
    assert rows["memory"]["value"] == "370M"


def test_malformed_posted_rows_fall_back_to_the_rebuild() -> None:
    """[if] a posted row is not in the card row shape [then] the rows are rebuilt, never half served, [else stop]."""
    broken = [*POSTED_ROWS[:3], {"key": "memory", "value": 512}]
    assert perf_card_rows(_sample(readout_rows=broken)) == perf_card_rows(_sample())


def test_no_sample_still_answers_unavailable(tmp_path: Path) -> None:
    """[if] no sample was posted [then] /card answers available false with every row unavailable, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        body = client.get(CARD).json()
    assert body["available"] is False
    assert [row["value"] for row in body["rows"]] == ["--", "--", "W--", "--"]
    assert all(row["available"] is False for row in body["rows"])
