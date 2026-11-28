"""Minimal xAI (Grok) JSON helper for settings AI search/apply.

Uses urllib (runtime dep) - same pattern as cloud_sync / voice. Fail-loud
when XAI_API_KEY is missing. Env:

  XAI_API_KEY   (required)
  XAI_BASE_URL  (default https://api.x.ai/v1)
  XAI_MODEL     (default grok-4-1-fast-non-reasoning)

BC3 dirty-metadata draft prompts live in ``apps.tags.bc3_xai`` (same ``apps.shared.xai_json`` transport).
"""

from __future__ import annotations

import urllib.error
import urllib.request

from apps.shared import xai_json

urllib_error = urllib.error
urllib_request = urllib.request
XAI_KEY_ENV = xai_json.XAI_KEY_ENV
XaiConfig = xai_json.XaiConfig
UrlOpen = xai_json.UrlOpen
chat_json = xai_json.chat_json
load_xai_config = xai_json.load_xai_config

__all__ = [
    "XAI_KEY_ENV",
    "XaiConfig",
    "UrlOpen",
    "chat_json",
    "load_xai_config",
    "urllib_error",
    "urllib_request",
]
