"""Minimal xAI (Grok) JSON chat helper (urllib only; shared by webui and tags)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

XAI_KEY_ENV = "XAI_API_KEY"


@dataclass(frozen=True)
class XaiConfig:
    api_key: str
    base_url: str
    model: str
    timeout_s: float = 20.0


UrlOpen = Callable[[urllib.request.Request, float], Any]


def load_xai_config() -> XaiConfig:
    key = (os.environ.get(XAI_KEY_ENV) or "").strip()
    if not key:
        raise RuntimeError(f"{XAI_KEY_ENV} is not set")
    base = (os.environ.get("XAI_BASE_URL") or "https://api.x.ai/v1").rstrip("/")
    model = (os.environ.get("XAI_MODEL") or "grok-4-1-fast-non-reasoning").strip()
    return XaiConfig(api_key=key, base_url=base, model=model)


def chat_json(
    *,
    system: str,
    user: str,
    config: XaiConfig | None = None,
    urlopen: UrlOpen | None = None,
) -> tuple[dict[str, Any], str]:
    """POST /chat/completions and parse the assistant content as JSON object."""
    cfg = config or load_xai_config()
    payload = {
        "model": cfg.model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    }
    envelope = _post_json(cfg, "/chat/completions", payload, urlopen)
    choices = envelope.get("choices") or []
    if not choices:
        raise RuntimeError("xAI response missing choices")
    content = choices[0].get("message", {}).get("content")
    return _parse_json_object(content), str(envelope.get("model") or cfg.model)


def responses_json(
    *,
    system: str,
    user: str,
    tools: list[dict[str, Any]],
    config: XaiConfig | None = None,
    urlopen: UrlOpen | None = None,
) -> tuple[dict[str, Any], str]:
    """POST /responses with server-side ``tools`` (web_search lives only here) and parse the JSON reply.

    xAI deprecated Live Search on /chat/completions; its web_search tool runs on
    the Responses API only (docs.x.ai developers/tools/web-search, read Tue 24 Nov 2026).
    """
    cfg = config or load_xai_config()
    payload = {
        "model": cfg.model,
        "input": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "tools": tools,
    }
    envelope = _post_json(cfg, "/responses", payload, urlopen)
    texts = [
        part.get("text")
        for item in envelope.get("output") or []
        if item.get("type") == "message"
        for part in item.get("content") or []
        if part.get("type") == "output_text"
    ]
    if not texts:
        raise RuntimeError("xAI response missing output_text")
    return _parse_json_object(texts[-1]), str(envelope.get("model") or cfg.model)


def _post_json(cfg: XaiConfig, path: str, payload: dict[str, Any], urlopen: UrlOpen | None) -> dict[str, Any]:
    opener = urlopen or (lambda req, timeout: urllib.request.urlopen(req, timeout=timeout))
    req = urllib.request.Request(
        f"{cfg.base_url}{path}",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with opener(req, cfg.timeout_s) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"xAI HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"xAI network error: {exc.reason}") from exc
    return json.loads(raw)


def _parse_json_object(content: object) -> dict[str, Any]:
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("xAI response missing message content")
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise RuntimeError("xAI JSON content must be an object")
    return parsed
