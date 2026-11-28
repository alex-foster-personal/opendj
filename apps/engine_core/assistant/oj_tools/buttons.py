"""Buttons under a reply: ``reply_buttons`` lets OJ offer up to four one-click actions.

Each button is a label plus exactly one thing: a ``tool`` call OJ could have
made itself (``tool`` and ``arguments``), or a ``place`` to go to (the keys
``view_open`` takes). The tool changes nothing: it checks the buttons and
answers them, and the OJ panel draws them as one row under the reply. A press
is the user's yes for that one call (``POST /api/v1/assistant/press``), except
deleting tracks, which still asks. A place is moved to by the panel itself.

Agents read the buttons, with ids, in the conversation snapshot
(``opendj dj state``) and press one with ``opendj oj_press <id>``.
"""

from __future__ import annotations

import re
from typing import Any

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.oj_tools.places import PLACE_KEYS, PLACE_PROPERTIES, check_place

# ----- configuration ------------------------------------------------------
MAX_BUTTONS: int = 4
MAX_LABEL_CHARS: int = 32
#: Optional short explainer shown on hover and posted into the chat on press (OJ-16974).
MAX_DESCRIPTION_CHARS: int = 120
#: A tool name as the registry spells them; existence is checked when the button is pressed.
TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
#: A button cannot offer more buttons, and a place is a place button, not a view_open call.
NOT_A_BUTTON_TOOL: frozenset[str] = frozenset({"reply_buttons", "view_open"})
#: Every tool a button may name, filled once by api.py from ALL_TOOLS (this package cannot import it).
_TOOLS: dict[str, ToolSpec] = {}


def know_tools(tools: tuple[ToolSpec, ...]) -> None:
    """Give the button checks the full tool table: a button names a real tool with its required arguments."""
    _TOOLS.clear()
    _TOOLS.update({tool.name: tool for tool in tools})


# ----- checks -------------------------------------------------------------
def _label(raw: dict[str, Any]) -> str:
    label = raw.get("label")
    if not isinstance(label, str) or not label.strip():
        raise ToolFailure("invalid_arguments", "every button needs a label")
    label = " ".join(label.split())
    if len(label) > MAX_LABEL_CHARS:
        raise ToolFailure("invalid_arguments", f"label {label!r} is longer than {MAX_LABEL_CHARS} characters")
    return label


def _description(raw: dict[str, Any]) -> str | None:
    value = raw.get("description")
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolFailure("invalid_arguments", "description must be a string")
    text = " ".join(value.split())
    if not text:
        return None
    if len(text) > MAX_DESCRIPTION_CHARS:
        raise ToolFailure(
            "invalid_arguments",
            f"description {text!r} is longer than {MAX_DESCRIPTION_CHARS} characters",
        )
    return text


def check_button(raw: Any) -> dict[str, Any]:
    """One button as the panel draws it: ``{label, tool, arguments}`` or ``{label, place}``, plus an optional description."""
    if not isinstance(raw, dict):
        raise ToolFailure("invalid_arguments", f"a button must be an object, got {raw!r}")
    label = _label(raw)
    tool, place = raw.get("tool"), raw.get("place")
    if (tool is None) == (place is None):
        raise ToolFailure("invalid_arguments", f"button {label!r} needs exactly one of tool or place")
    if place is not None:
        if not isinstance(place, dict):
            raise ToolFailure("invalid_arguments", f"button {label!r}: place must be an object")
        button = {"label": label, "place": check_place(place)}
        if (description := _description(raw)) is not None:
            button["description"] = description
        return button
    if not isinstance(tool, str) or not TOOL_NAME.match(tool):
        raise ToolFailure("invalid_arguments", f"button {label!r}: tool must be a tool name, got {tool!r}")
    if tool in NOT_A_BUTTON_TOOL:
        raise ToolFailure(
            "invalid_arguments", f"button {label!r}: {tool} cannot be a button; use place to go somewhere"
        )
    arguments = raw.get("arguments", {})
    if not isinstance(arguments, dict):
        raise ToolFailure("invalid_arguments", f"button {label!r}: arguments must be an object")
    if not _TOOLS:
        raise ToolFailure("tool_error", "reply_buttons has no tool table; api.py must call know_tools")
    spec = _TOOLS.get(tool)
    if spec is None:
        raise ToolFailure("invalid_arguments", f"button {label!r}: there is no tool named {tool}")
    if missing := [key for key in spec.parameters.get("required", []) if key not in arguments]:
        raise ToolFailure("invalid_arguments", f"button {label!r}: {tool} needs {', '.join(missing)}")
    button = {"label": label, "tool": tool, "arguments": arguments}
    if (description := _description(raw)) is not None:
        button["description"] = description
    return button


async def _reply_buttons(_ctx: ToolContext, args: dict[str, Any]) -> Any:
    raw = args.get("buttons")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_BUTTONS:
        raise ToolFailure("invalid_arguments", f"buttons must be a list of 1 to {MAX_BUTTONS}")
    buttons = [check_button(one) for one in raw]
    labels = [button["label"] for button in buttons]
    if len(set(labels)) != len(labels):
        raise ToolFailure("invalid_arguments", "two buttons have the same label")
    return {"buttons": buttons}


_PLACE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "Where the button goes: the arguments view_open takes.",
    "properties": PLACE_PROPERTIES,
    "required": ["place"],
}
_PLACES_IN_WORDS: str = "; ".join(f"{name} takes {', '.join(keys)}" for name, keys in PLACE_KEYS.items())

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="reply_buttons",
        description=(
            f"Put up to {MAX_BUTTONS} buttons under this reply, for the next step the user is likely to want. "
            "Each is a short label, an optional short description, plus exactly one of: tool and arguments (a call you could make yourself; his "
            "press is his yes for that call) or place (somewhere to go: "
            f"{_PLACES_IN_WORDS}). Offer a jump as a "
            "button when he did not ask to be taken there, or while a deck is audible. Keep it to buttons the "
            "reply needs; the panel already adds Show it after a new playlist or set, Undo after an edit and Load "
            "on deck N after a search. Changes nothing itself. CLI: opendj oj_press <id>; MCP: command."
        ),
        parameters={
            "type": "object",
            "properties": {
                "buttons": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_BUTTONS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string", "description": f"At most {MAX_LABEL_CHARS} characters."},
                            "description": {
                                "type": "string",
                                "description": (
                                    f"Optional, at most {MAX_DESCRIPTION_CHARS} characters. "
                                    "Shown beside the panel on hover, and posted into the chat on press."
                                ),
                            },
                            "tool": {"type": "string", "description": "A tool name, with arguments."},
                            "arguments": {"type": "object", "description": "The tool's arguments."},
                            "place": _PLACE_SCHEMA,
                        },
                        "required": ["label"],
                    },
                }
            },
            "required": ["buttons"],
        },
        gate="read",
        run=_reply_buttons,
    ),
)
