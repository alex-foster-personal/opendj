"""OJ reads what each message cost from the provider and the status route shows it (OJ backlog B8).

[if] OJ's cost is not read from the provider [then] the owner cannot see what a model choice costs, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from tests.engine_core.test_assistant_agent import (
    USER,
    Page,
    Upstream,
    call_frames,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
    text_frames,
)

pytestmark = pytest.mark.requirement("OJ-16275")


def _usage(cost: float) -> dict[str, object]:
    return {"choices": [], "usage": {"prompt_tokens": 20000, "completion_tokens": 40, "cost": cost}}


def test_a_message_cost_is_the_sum_of_its_calls_and_status_shows_it(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    """[if] a two-call message reports only one call's cost [then] the figure under-reports, [else stop]."""
    upstream = Upstream(
        script=[
            [*call_frames(("r1", "app_state", "{}")), _usage(0.0011)],
            [*text_frames("Nothing is playing."), _usage(0.0009)],
        ]
    )
    with rig(tmp_path, clean_env, upstream) as r, Page(r.engine, playing=False).open():
        r.run([USER])
        status = httpx.get(f"{r.engine}/api/v1/assistant/status").json()
    assert all(body.get("usage") == {"include": True} for body in upstream.seen), "every call asks for usage"
    assert status["last_turn_cost_usd"] == pytest.approx(0.0020)
    assert status["last_turn_calls"] == 2


def test_before_any_message_the_cost_is_unknown(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] status invents a cost before any message [then] the figure lies, [else stop]."""
    with rig(tmp_path, clean_env, Upstream(script=[])) as r:
        status = httpx.get(f"{r.engine}/api/v1/assistant/status").json()
    assert status["last_turn_cost_usd"] is None
    json.dumps(status)
