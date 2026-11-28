"""Enrich-on-open: one card, its every state, and the HTTP face of each answer.

Regression lines:
  - if a fully enriched library still shows the card then broken
  - if missing, failed or unavailable analysis does not show the card then broken
  - if stems are pending with no decision and are not asked then broken
  - if a stored "never" is asked again then broken
  - if stems with no source on this host are asked then broken
  - if the decision is written anywhere but the app's data dir then broken

[if] the library has missing analysis or undecided stems [then] the enrich card shows, [else stop]
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.webui.server import enrich_prompt as ep
from apps.webui.server.routes import enrich as enrich_routes
from tests.health_lights import fixtures as fx
from tests.health_lights.conftest import Library

pytestmark = pytest.mark.requirement("ENRICH-01")


def _analysis(**lane_over: dict[str, Any]) -> dict[str, Any]:
    full = {"total": 2, "done": 2, "missing": 0, "failed": 0, "declined": 0, "unavailable": None}
    return {"lanes": {lane: {**full, **lane_over.get(lane, {})} for lane in ep.ANALYSIS_LANES}}


def _coverage(
    stems_pending: int = 0,
    lyrics_pending: int = 0,
    refusal: str | None = None,
    stems_failed: int = 0,
    stems_terminal: int = 0,
) -> dict[str, Any]:
    return {
        "on_disk": 2 + stems_failed + stems_terminal,
        "done": {"stems": 2 - stems_pending, "lyrics": 2 - lyrics_pending},
        "terminal": {"stems": stems_terminal, "lyrics": 0},
        "failed": {"stems": stems_failed, "lyrics": 0},
        "pending": {"stems": stems_pending, "lyrics": lyrics_pending},
        "stems_source_refusal": refusal,
    }


def _summary(analysis: Any = None, coverage: Any = None, decisions: Any = None) -> dict[str, Any]:
    return ep.build_summary(
        analysis=analysis if analysis is not None else _analysis(),
        analysis_error=None,
        coverage=coverage if coverage is not None else _coverage(),
        coverage_error=None,
        decisions=decisions or {},
    )


def test_a_fully_enriched_library_shows_nothing() -> None:
    assert _summary()["show"] is False


@pytest.mark.parametrize(
    "lane_state",
    [{"missing": 1}, {"failed": 1}, {"unavailable": "ffmpeg lacks soxr"}],
    ids=["missing", "failed", "unavailable"],
)
def test_unfinished_analysis_shows_the_card(lane_state: dict[str, Any]) -> None:
    assert _summary(analysis=_analysis(key=lane_state))["show"] is True


def test_declined_analysis_alone_does_not_nag() -> None:
    """A low-confidence key is an answer, not unfinished work."""
    assert _summary(analysis=_analysis(key={"done": 1, "declined": 1}))["show"] is False


def test_pending_lyrics_show_the_card() -> None:
    assert _summary(coverage=_coverage(lyrics_pending=1))["show"] is True


def test_pending_stems_with_no_decision_are_asked() -> None:
    out = _summary(coverage=_coverage(stems_pending=2))
    assert out["show"] is True and out["stems"] == {"state": "ask", "pending": 2, "failed": 0, "reason": None}


def test_a_never_is_not_asked_again() -> None:
    out = _summary(coverage=_coverage(stems_pending=2), decisions={"stems": "never"})
    assert out["stems"]["state"] == "user_declined"
    assert out["show"] is False, "if a stored never still raises the card then broken"


def test_stems_with_no_source_are_not_asked() -> None:
    out = _summary(coverage=_coverage(stems_pending=2, refusal="no stems farm configured"))
    assert out["stems"] == {
        "state": "no_source",
        "pending": 2,
        "failed": 0,
        "missing": 0,
        "reason": "no stems farm configured",
    }
    # ENRICH-04: not asked, but said: a lane this computer cannot make raises the card.
    assert out["show"] is True


@pytest.mark.requirement("ENRICH-04")
def test_a_refusal_that_files_every_missing_stem_as_terminal_is_no_source_not_done() -> None:
    """With a refusal the coverage reading puts missing stems in ``terminal`` and
    leaves ``pending`` at 0; reading pending alone said "done" on a library with no stems."""
    out = _summary(coverage=_coverage(stems_terminal=1150, refusal="no stems farm configured"))
    assert out["stems"] == {
        "state": "no_source",
        "pending": 0,
        "failed": 0,
        "missing": 1150,
        "reason": "no stems farm configured",
    }, "if refused stems read as done then broken"
    assert out["show"] is True, "if refused stems leave the card hidden then broken"


@pytest.mark.requirement("ENRICH-04")
def test_refused_count_is_over_songs_when_the_song_view_is_there() -> None:
    cov = _coverage(stems_terminal=1300, refusal="no stems farm configured")
    cov["songs"] = {"steps": {"stems": {"done": 62, "terminal": 1150, "pending": 0, "failed": 0, "red": False}}}
    out = _summary(coverage=cov)
    assert out["stems"]["state"] == "no_source"
    assert (out["stems"]["missing"], out["stems"]["separated"], out["stems"]["not_yet"]) == (1150, 62, 0)


@pytest.mark.requirement("ENRICH-04")
def test_control_ledger_nothing_to_separate_verdicts_without_a_refusal_stay_done() -> None:
    """Without a refusal, terminal stems are the ledger's own "nothing to separate"
    verdicts (a vocal stem file, an unreadable or too-short file): finished work."""
    out = _summary(coverage=_coverage(stems_terminal=40))
    assert out["stems"] == {"state": "done", "pending": 0, "failed": 0, "reason": None}
    assert out["show"] is False


@pytest.mark.requirement("ENRICH-04")
def test_a_never_still_keeps_a_refusal_quiet() -> None:
    out = _summary(
        coverage=_coverage(stems_terminal=1150, refusal="no stems farm configured"), decisions={"stems": "never"}
    )
    assert out["stems"]["state"] == "no_source" and out["stems"]["missing"] == 1150
    assert out["show"] is False, "if a stored never is overridden by a refusal then broken"


@pytest.mark.requirement("ENRICH-04")
def test_failed_separations_with_nothing_pending_are_not_done_and_show_the_card() -> None:
    """the maintainer, Wed 7 Oct 2026: "very often tonnes of stems are missing and UI is doing nothing about it"."""
    out = _summary(coverage=_coverage(stems_failed=3))
    assert out["stems"] == {"state": "failed", "pending": 0, "failed": 3, "reason": None}, (
        "if failed separations read as done then broken"
    )
    assert out["show"] is True, "if failed separations alone leave the card hidden then broken"


@pytest.mark.requirement("ENRICH-04")
def test_control_nothing_pending_and_nothing_failed_is_done_and_quiet() -> None:
    """Overshoot control: a clean stems lane must not raise the card by itself."""
    out = _summary(coverage=_coverage())
    assert out["stems"] == {"state": "done", "pending": 0, "failed": 0, "reason": None}
    assert out["show"] is False


@pytest.mark.requirement("ENRICH-04")
def test_failed_count_rides_along_with_the_question() -> None:
    out = _summary(coverage=_coverage(stems_pending=1, stems_failed=2))
    assert out["stems"] == {"state": "ask", "pending": 1, "failed": 2, "reason": None}
    assert out["show"] is True


@pytest.mark.requirement("ENRICH-04")
def test_failures_raise_the_card_even_with_no_source() -> None:
    out = _summary(coverage=_coverage(stems_pending=2, stems_failed=1, refusal="no stems farm configured"))
    assert out["stems"]["state"] == "no_source" and out["stems"]["failed"] == 1
    assert out["show"] is True, "if failures hide behind a missing source then broken"


@pytest.mark.requirement("ENRICH-04")
def test_failed_count_is_over_songs_when_the_song_view_is_there() -> None:
    cov = _coverage(stems_failed=4)
    cov["songs"] = {"steps": {"stems": {"done": 2, "terminal": 0, "pending": 0, "failed": 3, "red": True}}}
    out = _summary(coverage=cov)
    assert out["stems"] == {
        "state": "failed",
        "pending": 0,
        "failed": 3,
        "reason": None,
        "separated": 2,
        "not_yet": 0,
    }, "if the song view's failed count is not the one reported then broken"


@pytest.mark.requirement("ENRICH-04")
def test_a_never_still_keeps_failures_quiet() -> None:
    """user_declined is unchanged: a stored never is not nagged, failures included."""
    for pending in (0, 2):
        out = _summary(coverage=_coverage(stems_pending=pending, stems_failed=3), decisions={"stems": "never"})
        assert out["stems"]["state"] == "user_declined" and out["stems"]["failed"] == 3
        assert out["show"] is False


@pytest.mark.requirement("SETPREP-12099")
def test_identify_proposals_raise_show() -> None:
    """[if] ingest_identify proposals > 0 [then] show is true, [else stop]."""
    quiet = _summary()
    assert quiet["show"] is False
    flagged = ep.build_summary(
        analysis=_analysis(),
        analysis_error=None,
        coverage=_coverage(),
        coverage_error=None,
        decisions={},
        ingest_identify={"total": 3, "proposals": 2},
    )
    assert flagged["show"] is True


def test_an_unreadable_measurement_shows_the_card_with_its_error() -> None:
    out = ep.build_summary(
        analysis=None,
        analysis_error="drain not running",
        coverage=None,
        coverage_error="OSError: boom",
        decisions={},
    )
    assert out["show"] is True and out["stems"]["state"] == "unknown"


def test_decisions_round_trip_and_refuse_unknowns(tmp_path: Path) -> None:
    assert ep.load_decisions(tmp_path) == {}
    assert ep.save_decision(tmp_path, "stems", "never") == {"stems": "never"}
    assert ep.load_decisions(tmp_path) == {"stems": "never"}
    with pytest.raises(ValueError):
        ep.save_decision(tmp_path, "lyrics", "never")
    with pytest.raises(ValueError):
        ep.save_decision(tmp_path, "stems", "maybe")


def test_http_summary_and_decision(library: Library) -> None:
    library.client.app.include_router(enrich_routes.router, prefix="/api/v1")
    audio = fx.audio_file(library.music, "a.mp3")
    fx.seed_track(library.state_db, "a", str(audio))
    summary = library.client.get("/api/v1/enrich/summary")
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["analysis_error"] is not None, "if an unarmed drain reads as complete then broken"
    assert body["stems"]["state"] in {"ask", "no_source"}

    put = library.client.put("/api/v1/enrich/decisions/stems", json={"answer": "never"})
    assert put.status_code == 200, put.text
    assert ep.store_path(library.data_dir).is_file(), "if the decision lands outside the data dir then broken"
    assert library.client.put("/api/v1/enrich/decisions/stems", json={"answer": "maybe"}).status_code == 422
