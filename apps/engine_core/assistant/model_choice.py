"""Which model OJ calls, per machine, from a short list (OJ backlog B8).

The owner asked for DeepSeek flash by default "as it's cheap, but adjustable in
config". OJ4 measured it against the previous default on the 30 round turns
(``.tmp/app-wed18/oj4/MODEL-SWAP.md`` in the lanes checkout): no failures,
2.30 s against 4.54 s median first text, $0.0029 against $0.0157 a turn.

Stored as ``<data dir>/assistant-model.json`` (``{"model": "<id>"}``), read on
every request so a change applies to the next message. No file means the
default. ``MDT_ASSISTANT_MODEL`` still wins when set, for dev and tests, and
the route says so. An unknown id is refused; a bad file is a loud error.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from apps.engine_core.assistant.tiers import DEFAULT_MODEL, MODEL_ENV

# ----- configuration ------------------------------------------------------
MODEL_FILENAME: str = "assistant-model.json"


@dataclass(frozen=True)
class Choice:
    id: str
    label: str
    note: str


#: OpenRouter slugs read off its model list on Wed 18 Nov 2026 (OJ4); the default first.
CHOICES: tuple[Choice, ...] = (
    Choice("deepseek/deepseek-v4.1-flash-1017", "DeepSeek V4.1 Flash", "cheapest, about $0.003 a turn"),
    Choice("google/gemini-3.7-flash", "Gemini 3.7 Flash", "the earlier default, about $0.016 a turn"),
)
_IDS: frozenset[str] = frozenset(choice.id for choice in CHOICES)
assert CHOICES[0].id == DEFAULT_MODEL, "the first choice is the default"


class ModelChoiceError(ValueError):
    """The stored or requested model is not one of CHOICES, or the file is unreadable."""


# ----- store --------------------------------------------------------------
def model_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / MODEL_FILENAME


def _checked(model: Any) -> str:
    if not isinstance(model, str) or model not in _IDS:
        raise ModelChoiceError(f"model must be one of {sorted(_IDS)}, got {model!r}")
    return model


def read_model(data_dir: Path | str) -> str:
    """The stored model, or the default when nothing is stored."""
    path = model_path(data_dir)
    if not path.is_file():
        return DEFAULT_MODEL
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ModelChoiceError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(doc, dict) or set(doc) != {"model"}:
        raise ModelChoiceError(f"{path} must hold exactly {{'model': '<id>'}}")
    return _checked(doc["model"])


def write_model(data_dir: Path | str, model: Any) -> str:
    clean = _checked(model)
    path = model_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"model": clean}) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return clean


# ----- effective model ------------------------------------------------------
def effective_model(env: Mapping[str, str], data_dir: Path | str) -> str:
    """``MDT_ASSISTANT_MODEL`` when set, else the stored choice."""
    return env.get(MODEL_ENV, "").strip() or read_model(data_dir)


def effective_env(env: Mapping[str, str], data_dir: Path | str) -> dict[str, str]:
    """``env`` with ``MDT_ASSISTANT_MODEL`` filled from the stored choice when unset (for TierModels)."""
    return {**env, MODEL_ENV: effective_model(env, data_dir)}


def describe(env: Mapping[str, str], data_dir: Path | str) -> dict[str, Any]:
    override = env.get(MODEL_ENV, "").strip() or None
    return {
        "model": effective_model(env, data_dir),
        "stored": read_model(data_dir),
        "default": DEFAULT_MODEL,
        "env_override": override,
        "choices": [{"id": c.id, "label": c.label, "note": c.note} for c in CHOICES],
        "path": str(model_path(data_dir)),
    }


__all__ = [
    "CHOICES",
    "Choice",
    "ModelChoiceError",
    "describe",
    "effective_env",
    "effective_model",
    "model_path",
    "read_model",
    "write_model",
]
