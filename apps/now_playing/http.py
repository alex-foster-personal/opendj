"""Delivery-layer entry point for now playing and tonight's tracklist (NOWP, issue #10341)."""

from __future__ import annotations

from apps.now_playing.config import (
    StreamingConfig,
    StreamingConfigError,
    apply_update,
    config_path,
    load_config,
    save_config,
)
from apps.now_playing.resolve import NowPlayingState, answer, fold, observe_decks
from apps.now_playing.tracklist import build_rows, format_txt

__all__ = [
    "NowPlayingState",
    "StreamingConfig",
    "StreamingConfigError",
    "answer",
    "apply_update",
    "build_rows",
    "config_path",
    "fold",
    "format_txt",
    "load_config",
    "observe_decks",
    "save_config",
]
