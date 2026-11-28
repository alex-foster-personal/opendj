"""Signal-based readiness for ``PerformancePage`` command polling."""

from __future__ import annotations

import socket
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)
from tests.waits import wait_for_external_state


@pytest.mark.requirement("AGENT-05")
def test_start_waits_past_timed_out_commands_next_get(engine: Engine) -> None:
    """[if] /commands/next GET times out [then] start waits for a real response, [else stop]."""
    page = engine.page()
    real_poll_url = page.poll_base_url
    real_poll_timeout_s = page.poll_timeout_s
    with socket.socket() as unanswering_listener:
        unanswering_listener.bind(("127.0.0.1", 0))
        unanswering_listener.listen()
        port = unanswering_listener.getsockname()[1]
        page.poll_base_url = f"http://127.0.0.1:{port}"
        page.poll_timeout_s = 0.05
        with ThreadPoolExecutor(max_workers=1) as pool:
            started = pool.submit(page.start)
            try:
                wait_for_external_state(
                    lambda: page.claim_polls_timed_out() > 0,
                    what="a /commands/next GET to time out against the silent listener",
                )
                assert page.claims_polled() == 0, "a timed-out GET must not signal claim-poll readiness"
                assert not started.done(), "start must keep waiting after a timed-out GET"
            finally:
                page.poll_base_url = real_poll_url
                page.poll_timeout_s = real_poll_timeout_s
            started.result(timeout=30)
    assert page.claims_polled() > 0
    page.stop()
