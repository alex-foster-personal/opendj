"""Anthropic message blocks and model probing for the USB export agent."""

from __future__ import annotations

import base64
import logging
from typing import Any

from .agent_model import COMPUTER_TOOL_TYPE, LOGGER


def _image_block(png_bytes: bytes) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.standard_b64encode(png_bytes).decode("ascii"),
        },
    }


def _summarise_action(action: dict[str, Any], result: dict[str, Any]) -> str:
    a = action.get("action") or action.get("type") or "?"
    outcome = result.get("meta", {}).get("outcome", "?")
    extra = ""
    if "coordinate" in action:
        extra = f" @ {action['coordinate']}"
    elif action.get("text"):
        t = action["text"]
        extra = f" {t!r}" if len(t) < 40 else f" <{len(t)}-char text>"
    return f"{a}{extra} → {outcome}"


# --------------------------------------------------------------------------- #
# Model resolution
# --------------------------------------------------------------------------- #


def resolve_model(
    client: Any,
    candidates: tuple[str, ...],
    *,
    beta_header: str,
    geometry_px: tuple[int, int],
) -> tuple[str, list[dict[str, Any]]]:
    """Try each candidate model with a trivial no-op message. First to
    respond 200 wins. Returns ``(model_name, probes_meta)``.
    """
    probes: list[dict[str, Any]] = []
    w, h = geometry_px
    for model in candidates:
        try:
            resp = client.beta.messages.create(
                model=model,
                max_tokens=32,
                betas=[beta_header],
                tools=[
                    {
                        "type": COMPUTER_TOOL_TYPE,
                        "name": "computer",
                        "display_width_px": w,
                        "display_height_px": h,
                    }
                ],
                messages=[{"role": "user", "content": "probe"}],
            )
            probes.append(
                {
                    "model": model,
                    "status": "ok",
                    "id": resp.id,
                    "stop_reason": resp.stop_reason,
                }
            )
            return model, probes
        except Exception as exc:  # pragma: no cover - network
            probes.append(
                {
                    "model": model,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            LOGGER.warning("model %s failed probe: %s", model, exc)
    raise RuntimeError(f"No candidate model succeeded. Probes: {probes}")
