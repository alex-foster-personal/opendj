"""A dropped connect to the model provider is retried; a sent completion never is (OJ-15166).

Seen on silver, Mon 16 Nov 2026: about one TCP connect in four to the provider
timed out, and each one failed the whole assistant turn after a 10 s wait.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant.agent import (
    _CONNECT_RETRIES,
    _POOL,
    CONNECT_TIMEOUTS_S,
    UNREACHABLE_CODE,
    UPSTREAM_ERROR_CODE,
    Turn,
    UpstreamError,
    UpstreamUnreachable,
    complete,
    error_code,
    warm,
)
from apps.engine_core.assistant.upstream import Upstream as UpstreamTarget
from tests.engine_core.test_assistant_agent import Upstream as ScriptedUpstream
from tests.engine_core.test_assistant_agent import serving, text_frames


def _drop_first_connects(monkeypatch: pytest.MonkeyPatch, drops: int) -> list[str]:
    """Fail the first ``drops`` connects the way a lost SYN does; later ones go through."""
    attempts: list[str] = []
    real_connect = httpx.AsyncHTTPTransport.handle_async_request

    async def _handle(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> Any:
        attempts.append(str(request.url))
        if len(attempts) <= drops:
            raise httpx.ConnectTimeout("connect dropped by the test", request=request)
        return await real_connect(self, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _handle)
    return attempts


async def _answer(base_url: str) -> str:
    target = UpstreamTarget(mode="byok", base_url=base_url, bearer="sk-or-test")
    return "".join(
        [delta async for delta in complete(target, "test/model", [{"role": "user", "content": "hi"}], (), Turn())]
    )


@pytest.mark.requirement("OJ-15166")
def test_dropped_connects_are_retried_and_the_completion_is_sent_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] two connects drop and the third opens [then] the answer arrives and the provider saw one completion, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("hel", "lo")])
    with serving(scripted.app(), "scripted upstream") as base_url:
        attempts = _drop_first_connects(monkeypatch, drops=_CONNECT_RETRIES)
        assert asyncio.run(_answer(base_url)) == "hello"
    assert len(attempts) == _CONNECT_RETRIES + 1
    assert len(scripted.seen) == 1, "the completion must reach the provider exactly once"


@pytest.mark.requirement("OJ-15166")
def test_connects_that_keep_dropping_are_an_upstream_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] every connect drops [then] the turn ends in an upstream error with nothing sent, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("never sent")])
    with serving(scripted.app(), "scripted upstream") as base_url:
        attempts = _drop_first_connects(monkeypatch, drops=_CONNECT_RETRIES + 1)
        with pytest.raises(UpstreamError, match="could not reach the byok upstream"):
            asyncio.run(_answer(base_url))
    assert len(attempts) == _CONNECT_RETRIES + 1
    assert scripted.seen == []


@pytest.mark.requirement("OJ-15166")
def test_a_refused_completion_is_not_sent_again() -> None:
    """[if] the provider answers with an error status [then] the completion is not sent a second time, [else stop]."""
    scripted = ScriptedUpstream(script=[(500, "provider fell over")], repeat_last=True)
    with serving(scripted.app(), "scripted upstream") as base_url, pytest.raises(UpstreamError, match="returned 500"):
        asyncio.run(_answer(base_url))
    assert len(scripted.seen) == 1


# ----- OJ-SMOOTH: short connect waits, one re-send before the first frame -----------
def _break_reads_once(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The first request's reply breaks off before any byte, the way a reset connection does."""
    attempts: list[str] = []
    real = httpx.AsyncHTTPTransport.handle_async_request

    async def _handle(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> Any:
        attempts.append(str(request.url))
        if len(attempts) == 1:
            raise httpx.ReadError("connection reset by the test", request=request)
        return await real(self, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _handle)
    return attempts


@pytest.mark.requirement("OJ-15175")
def test_connect_waits_are_short_and_give_up_within_eight_seconds() -> None:
    """[if] a dropped connect waits 4 s or more [then] one bad try costs a turn most of its 8 s budget, [else stop]."""
    assert len(CONNECT_TIMEOUTS_S) >= 5, "one connect in five drops on silver; fewer tries fail too often"
    assert max(CONNECT_TIMEOUTS_S[:3]) <= 0.6, (
        "a good connect takes 0.27 s on silver; a longer first wait only delays the retry"
    )
    assert CONNECT_TIMEOUTS_S[0] <= 1.0
    assert sum(CONNECT_TIMEOUTS_S) <= 8.0


@pytest.mark.requirement("OJ-15175")
def test_a_gateway_status_before_any_frame_is_sent_once_more() -> None:
    """[if] a 503 before the first frame ends the turn [then] one provider hiccup fails the turn, [else stop]."""
    scripted = ScriptedUpstream(script=[(503, "overloaded"), text_frames("hel", "lo")])
    with serving(scripted.app(), "scripted upstream") as base_url:
        assert asyncio.run(_answer(base_url)) == "hello"
    assert len(scripted.seen) == 2


@pytest.mark.requirement("OJ-15175")
def test_a_gateway_status_twice_is_an_upstream_error_after_one_resend() -> None:
    """[if] a failing provider is re-sent more than once [then] a broken provider bills several times, [else stop]."""
    scripted = ScriptedUpstream(script=[(503, "overloaded")], repeat_last=True)
    with serving(scripted.app(), "scripted upstream") as base_url, pytest.raises(UpstreamError, match="returned 503"):
        asyncio.run(_answer(base_url))
    assert len(scripted.seen) == 2


@pytest.mark.requirement("OJ-15175")
def test_a_reply_broken_before_any_byte_is_sent_once_more(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a reset before the first frame fails the turn [then] OJ fails on a blip it could cure, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("ok")])
    with serving(scripted.app(), "scripted upstream") as base_url:
        attempts = _break_reads_once(monkeypatch)
        assert asyncio.run(_answer(base_url)) == "ok"
    assert len(attempts) == 2


@pytest.mark.requirement("OJ-15175")
def test_a_reply_cut_after_its_first_frame_is_never_sent_again() -> None:
    """[if] a half-streamed reply is re-sent [then] text or tool calls arrive twice, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("Two ", "tra")], sends_done=False)
    with serving(scripted.app(), "scripted upstream") as base_url, pytest.raises(UpstreamError, match=r"\[DONE\]"):
        asyncio.run(_answer(base_url))
    assert len(scripted.seen) == 1


@pytest.mark.requirement("OJ-15175")
def test_no_connection_at_all_is_its_own_error_code(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] an unreachable provider shares the generic code [then] the panel cannot say plainly what happened, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("never sent")])
    with serving(scripted.app(), "scripted upstream") as base_url:
        _drop_first_connects(monkeypatch, drops=len(CONNECT_TIMEOUTS_S))
        with pytest.raises(UpstreamUnreachable):
            asyncio.run(_answer(base_url))
    assert UNREACHABLE_CODE == "assistant_upstream_unreachable" != UPSTREAM_ERROR_CODE


@pytest.mark.requirement("OJ-15175")
def test_each_model_call_logs_where_its_time_went(caplog: pytest.LogCaptureFixture) -> None:
    """[if] a model call leaves no timing line [then] a slow turn cannot be told from a slow provider, [else stop]."""
    scripted = ScriptedUpstream(script=[(503, "overloaded"), text_frames("ok")])
    with caplog.at_level(logging.INFO, logger="apps.engine_core.assistant.agent"):
        with serving(scripted.app(), "scripted upstream") as base_url:
            assert asyncio.run(_answer(base_url)) == "ok"
    lines = [r.getMessage() for r in caplog.records if "assistant model call" in r.getMessage()]
    assert len(lines) == 1 and "assistant model call ok" in lines[0]
    assert "resends=1" in lines[0] and "connects=2" in lines[0] and "first_frame_s=" in lines[0]


def _call_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "assistant model call" in r.getMessage()]


@pytest.mark.requirement("OJ-15175")
def test_the_next_model_call_reuses_the_open_connection(caplog: pytest.LogCaptureFixture) -> None:
    """[if] every model call opens its own connection [then] each one pays silver's dropped connects, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("one"), text_frames("two")])

    async def two_calls(base_url: str) -> list[str]:
        return [await _answer(base_url), await _answer(base_url)]

    with caplog.at_level(logging.INFO, logger="apps.engine_core.assistant.agent"):
        with serving(scripted.app(), "scripted upstream") as base_url:
            assert asyncio.run(two_calls(base_url)) == ["one", "two"]
    lines = _call_lines(caplog)
    assert "opened=1" in lines[0] and "opened=0" in lines[1], lines


@pytest.mark.requirement("OJ-15175")
def test_a_status_read_warms_a_connection_the_first_call_reuses(caplog: pytest.LogCaptureFixture) -> None:
    """[if] reading status does not warm the pool [then] the first turn after opening the panel must connect, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("hi")])

    async def warm_then_call(base_url: str) -> str:
        target = UpstreamTarget(mode="byok", base_url=base_url, bearer="sk-or-test")
        warm(target)
        await asyncio.gather(*_POOL.tasks)
        return await _answer(base_url)

    with caplog.at_level(logging.INFO, logger="apps.engine_core.assistant.agent"):
        with serving(scripted.app(), "scripted upstream") as base_url:
            assert asyncio.run(warm_then_call(base_url)) == "hi"
    assert any("assistant warm-up opened" in r.getMessage() for r in caplog.records)
    assert "opened=0" in _call_lines(caplog)[0]


@pytest.mark.requirement("OJ-15175")
def test_a_warm_up_on_another_loop_does_not_stop_this_loop_warming(caplog: pytest.LogCaptureFixture) -> None:
    """[if] a warm-up on an earlier loop throttles a fresh pool [then] its first call must connect, [else stop]."""
    scripted = ScriptedUpstream(script=[text_frames("hi")])

    async def warm_only(base_url: str) -> None:
        warm(UpstreamTarget(mode="byok", base_url=base_url, bearer="sk-or-test"))
        await asyncio.gather(*_POOL.tasks)

    with caplog.at_level(logging.INFO, logger="apps.engine_core.assistant.agent"):
        with serving(scripted.app(), "scripted upstream") as base_url:
            asyncio.run(warm_only(base_url))  # an earlier status read, on its own loop, inside WARM_EVERY_S
            caplog.clear()
            asyncio.run(warm_only(base_url))
    assert any("assistant warm-up opened" in r.getMessage() for r in caplog.records)


@pytest.mark.requirement("OJ-15196")
@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "assistant_upstream_key_refused"),
        (402, "assistant_upstream_no_credit"),
        (429, "assistant_upstream_busy"),
        (503, "assistant_upstream_busy"),
        (400, UPSTREAM_ERROR_CODE),
        (None, UPSTREAM_ERROR_CODE),
    ],
)
def test_each_failure_kind_has_a_code_the_panel_can_word(status: int | None, code: str) -> None:
    """[if] a refused key, no credit and a busy provider share one code [then] the panel cannot say what to do, [else stop]."""
    assert error_code(UpstreamError("x", status=status)) == code
    assert error_code(UpstreamUnreachable("x")) == UNREACHABLE_CODE
