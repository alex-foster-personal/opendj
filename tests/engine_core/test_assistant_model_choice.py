"""OJ's model is a per-machine setting with a short list; DeepSeek flash is the default (OJ backlog B8).

[if] the model cannot be read or set by an agent [then] the owner's cheaper default needs a code change, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.engine_core.assistant import model_choice as mc
from apps.engine_core.assistant.tiers import DEFAULT_MODEL, MODEL_ENV, TierModels
from tests.engine_core.test_assistant_agent import (
    Upstream,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
)

pytestmark = pytest.mark.requirement("OJ-16263")

DEEPSEEK = "deepseek/deepseek-v4.1-flash-1017"
GEMINI = "google/gemini-3.7-flash"


def test_the_default_is_deepseek_flash_and_gemini_is_one_choice_away(tmp_path: Path) -> None:
    """[if] a fresh machine does not use DeepSeek flash [then] the owner's cheap default is ignored, [else stop]."""
    assert DEFAULT_MODEL == DEEPSEEK
    assert [c.id for c in mc.CHOICES] == [DEEPSEEK, GEMINI]
    assert mc.read_model(tmp_path) == DEEPSEEK
    assert mc.write_model(tmp_path, GEMINI) == GEMINI
    assert mc.read_model(tmp_path) == GEMINI
    assert json.loads(mc.model_path(tmp_path).read_text()) == {"model": GEMINI}


def test_an_unknown_model_is_refused_and_a_bad_file_is_loud(tmp_path: Path) -> None:
    """[if] a typo'd model id is stored [then] every OJ turn 404s at the provider, [else stop]."""
    with pytest.raises(mc.ModelChoiceError):
        mc.write_model(tmp_path, "openai/gpt-oops")
    mc.model_path(tmp_path).write_text("{not json")
    with pytest.raises(mc.ModelChoiceError):
        mc.read_model(tmp_path)


def test_the_env_override_still_wins_for_dev_and_tests(tmp_path: Path) -> None:
    """[if] the stored choice beats MDT_ASSISTANT_MODEL [then] a dev or test cannot pin the model, [else stop]."""
    mc.write_model(tmp_path, GEMINI)
    assert mc.effective_model({MODEL_ENV: "x/y"}, tmp_path) == "x/y"
    assert mc.effective_model({}, tmp_path) == GEMINI
    assert TierModels.from_env(mc.effective_env({}, tmp_path)).fast == GEMINI


def test_the_route_reads_and_sets_the_model(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the model has no HTTP read and write [then] Settings, the CLI and agents cannot change it, [else stop]."""
    import httpx

    clean_env.delenv(MODEL_ENV, raising=False)
    with rig(tmp_path, clean_env, Upstream(script=[])) as r:
        before = httpx.get(f"{r.engine}/api/v1/assistant/model").json()
        assert before["model"] == DEEPSEEK and before["default"] == DEEPSEEK
        assert [c["id"] for c in before["choices"]] == [DEEPSEEK, GEMINI]
        assert before["env_override"] is None
        after = httpx.put(f"{r.engine}/api/v1/assistant/model", json={"model": GEMINI}).json()
        assert after["model"] == GEMINI
        assert httpx.get(f"{r.engine}/api/v1/assistant/status").json()["model"] == GEMINI
        bad = httpx.put(f"{r.engine}/api/v1/assistant/model", json={"model": "nope/nope"})
        assert bad.status_code == 422
