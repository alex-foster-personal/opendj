"""STEM-77 agent parity: the CLI can bind a separation to the track it means.

[if] ``opendj stem_separate <deck> <stable_id>`` is rejected [then ⛔] an agent
     racing a load cannot say which track it is paying to separate (Codex on
     #6819); the typed command already takes ``stable_id``.
[if] a separate after an ended covering job, with no stem_load since, exits other
     than failed naming the job and the stem_load to send [then ⛔] (#12468).
[if] a separate after stem_load, with the bundle still absent, is refused, or a
     stem_load on another deck unlocks it [then ⛔] (#12468).
[if] a separate naming a stale stable id exits other than failed saying nothing
     was separated [then ⛔] (#12468).
[if] a separate on a deck holding no track exits other than failed saying so
     [then ⛔] (#12468).
[if] the simulated refusal text drifts from the page source [then ⛔] the CLI
     tests above pin wording production no longer prints (#12468).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.verbs import InvocationError, parse_invocation
from tests.opendj_cli.conftest import Engine, PerformancePage
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

_RB = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/rb"
_FAILED = "verdict: failed - the page refused the order ("


def _argv(engine: Engine, *tokens: str) -> list[str]:
    return ["--lock", str(engine.lock_path), *tokens]


def _verdict(capsys: pytest.CaptureFixture[str]) -> str:
    return capsys.readouterr().out.splitlines()[-1]


def _hold(page: PerformancePage, deck: int, stable_id: str | None, stems: dict[str, object]) -> None:
    mirror_deck = page.mirror["decks"][str(deck)]
    mirror_deck["stable_id"] = stable_id
    mirror_deck["title"] = None if stable_id is None else f"title of {stable_id}"
    mirror_deck["stems"].update(stems)
    page.wait_for_publish_after(page.publishes_started(), f"deck {deck} holding {stable_id}")


_NO_STEMS = {"status": "unavailable", "error": "no stems on this machine or in the cloud"}


def _no_stems_after_ended_job(page: PerformancePage) -> None:
    page.stem_jobs["track-a"] = {"id": "job-7", "status": "failed"}
    _hold(page, 1, "track-a", _NO_STEMS)


@pytest.mark.requirement("STEM-77")
def test_stem_separate_carries_the_named_track() -> None:
    """[if] stem_separate 1 track-a drops the id [then] the dispatcher cannot refuse a swapped deck, [else stop]."""
    assert parse_invocation(["stem_separate", "1", "track-a"]).command == {
        "type": "stem_separate",
        "deck": 1,
        "stable_id": "track-a",
    }


@pytest.mark.requirement("STEM-77")
def test_control_stem_separate_without_a_track_sends_none() -> None:
    """[if] the id stops being optional [then] existing callers break; omitted, the dispatcher binds it on receipt, [else stop]."""
    assert parse_invocation(["stem_separate", "1"]).command == {"type": "stem_separate", "deck": 1}


def test_stem_separate_rejects_an_extra_argument() -> None:
    """[if] a third argument parses [then] a typo could pass silently, [else stop]."""
    with pytest.raises(InvocationError):
        parse_invocation(["stem_separate", "1", "track-a", "extra"])


@pytest.mark.requirement("STEM-77")
def test_separate_after_an_ended_job_without_stem_load_is_refused(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] a separate after an ended job with no stem_load does not fail naming the job and the stem_load [then] an agent re-buys, [else stop]."""
    page = engine.page()
    page.start()
    try:
        _no_stems_after_ended_job(page)
        assert main(_argv(engine, "stem_separate", "1")) == EXIT_FAILED
        text_verdict = _verdict(capsys)
        assert main(_argv(engine, "--json", "stem_separate", "1")) == EXIT_FAILED
        document = json.loads(capsys.readouterr().out)
    finally:
        page.stop()
    error = (
        "stem_separate: separation job job-7 covering this track ended (failed) and deck 1 "
        "has not looked for the stems it may have written; send stem_load for deck 1 first"
    )
    assert text_verdict == f"{_FAILED}{error})"
    assert document["verdict"] == "failed"
    assert error in json.dumps(document)
    assert page.orders[0]["payload"] == {"type": "stem_separate", "deck": 1}


@pytest.mark.requirement("STEM-77")
def test_separate_after_stem_load_with_the_bundle_still_absent_proceeds(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] this deck's stem_load does not unlock separate, or another deck's does [then] load-first is wrong, [else stop]."""
    page = engine.page()
    page.start()
    try:
        _no_stems_after_ended_job(page)
        # The look is per deck: a stem_load on deck 2 does not unlock deck 1.
        assert main(_argv(engine, "stem_load", "2")) == EXIT_CONFIRMED
        assert main(_argv(engine, "stem_separate", "1", "track-a")) == EXIT_FAILED
        assert "send stem_load for deck 1 first" in _verdict(capsys)
        assert main(_argv(engine, "stem_load", "1")) == EXIT_CONFIRMED
        assert _verdict(capsys).startswith("verdict: accepted - ")
        assert page.mirror["decks"]["1"]["stems"] == {**page.mirror["decks"]["1"]["stems"], **_NO_STEMS}
        assert main(_argv(engine, "stem_separate", "1", "track-a")) == EXIT_CONFIRMED
        verdict = _verdict(capsys)
    finally:
        page.stop()
    assert verdict.startswith("verdict: accepted - "), verdict
    assert page.orders[-1]["payload"] == {"type": "stem_separate", "deck": 1, "stable_id": "track-a"}


@pytest.mark.requirement("STEM-77")
def test_separate_naming_a_stale_stable_id_is_refused(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a stale stable id does not fail saying nothing was separated [then] an agent pays for the wrong track, [else stop]."""
    page = engine.page()
    page.start()
    try:
        _hold(page, 1, "track-b", _NO_STEMS)
        assert main(_argv(engine, "stem_separate", "1", "track-a")) == EXIT_FAILED
    finally:
        page.stop()
    assert _verdict(capsys) == f"{_FAILED}deck 1 no longer holds track-a; nothing was separated)"


@pytest.mark.requirement("STEM-77")
def test_separate_with_no_track_loaded_is_refused(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a separate on an empty deck does not fail saying no track is loaded [then] a later load could be separated unasked, [else stop]."""
    page = engine.page()
    page.start()
    try:
        assert main(_argv(engine, "stem_separate", "1")) == EXIT_FAILED
    finally:
        page.stop()
    assert _verdict(capsys) == f"{_FAILED}stem_separate: deck 1 has no track loaded)"


@pytest.mark.requirement("STEM-77")
def test_separate_on_a_deck_with_stems_is_refused(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a separate on a deck that has stems does not fail naming what it shows [then] an agent re-buys stems it has, [else stop]."""
    page = engine.page()
    page.start()
    try:
        _hold(page, 1, "track-a", {"status": "ready"})
        assert main(_argv(engine, "stem_separate", "1")) == EXIT_FAILED
    finally:
        page.stop()
    assert _verdict(capsys) == f"{_FAILED}stem_separate: deck 1 does not show NO STEMS (stems are ready))"


@pytest.mark.parametrize(
    ("source", "fragment"),
    [
        ("performance-ipc.svelte.ts", "`stem_separate: deck ${command.deck} has no track loaded`"),
        ("stem-separation-port.ts", "`deck ${deck} no longer holds ${expected}; nothing was separated`"),
        ("stem-separate.svelte.ts", "`stem_separate: deck ${deck} does not show NO STEMS (stems are ${shown})`"),
        (
            "stem-separate.svelte.ts",
            "`stem_separate: separation job ${ended?.id} covering this track ended (${ended?.status}) "
            "and deck ${deck} has not looked for the stems it may have written; "
            "send stem_load for deck ${deck} first`",
        ),
        ("stem-status.ts", "const STEMS_DISABLED_PREFIX = 'stems disabled: ';"),
    ],
)
def test_simulated_refusals_match_the_page_source(source: str, fragment: str) -> None:
    """[if] the page rewords a refusal [then] the simulator in conftest.py must follow, [else stop]."""
    assert fragment in (_RB / source).read_text(encoding="utf-8")
