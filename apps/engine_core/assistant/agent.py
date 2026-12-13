"""The tool-using assistant loop behind ``POST /api/v1/assistant/agent``.

Stateless like ``/chat``: each request carries the whole history, and the
loop streams :data:`~apps.engine_core.assistant.agent_contract.AgentEvent`
lines until the model stops, a ``confirm`` call is held for the user, or
``MAX_TOOL_ROUNDS`` model round trips are spent.

One request, in order:

1. ``tier`` -- which lane answers (the injected ``choose_tier``).
2. Held calls from the previous response (calls with no tool result yet)
   are answered: approved calls of the final assistant turn run, every other
   held call gets ``declined_by_user``.
3. ``instant``: run the chooser's intent without a model, then ``done``.
   Otherwise up to ``MAX_TOOL_ROUNDS`` OpenAI-compatible completions with
   tools; ``read`` calls run at once, ``confirm`` calls end the stream with
   ``done needs_confirmation``.

Every assistant turn, with or without tool calls, and every tool result is
emitted as a ``message`` event, verbatim, so the client's next request carries
the same history the model saw. An upstream failure once the stream is open is a terminal
``error`` event: no ``done``, and never any text after it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import unicodedata
from collections import Counter
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel

from apps.engine_core.assistant.agent_contract import (
    DECLINED_CODE,
    MAX_TOOL_ROUNDS,
    STEP_CAP_CEILING,
    STEPS_TOOL,
    AgentIn,
    AgentMessage,
    ConfirmEvent,
    ContextRef,
    DoneEvent,
    ErrorEvent,
    MessageEvent,
    SummaryEvent,
    TextEvent,
    TierChoice,
    TierEvent,
    ToolCall,
    ToolCallEvent,
    ToolContext,
    ToolError,
    ToolFailure,
    ToolResultEvent,
    ToolSpec,
    encode_event,
)
from apps.engine_core.assistant.action_classifier import classify
from apps.engine_core.assistant.display_names import display_names
from apps.engine_core.assistant.readback import ROOM_TRUTH_PROMPT
from apps.engine_core.assistant.upstream import Upstream

# ----- configuration ------------------------------------------------------
#: OJ-16266: a held action he moved on from by sending a new message; the card says this, never hangs.
SET_ASIDE_MESSAGE: str = "set aside: he sent a new message instead of answering, so this did not run"
UPSTREAM_ERROR_CODE: str = "assistant_upstream_error"
#: The model provider could not be reached at all (no connection opened in
#: every try). Its own code so the panel can say so in one plain sentence.
UNREACHABLE_CODE: str = "assistant_upstream_unreachable"
#: Something answered at the model address and refused the connection (a closed
#: port, a wrong base address): not the internet, so the panel says so (OJ visual F5).
REFUSED_CODE: str = "assistant_upstream_refused"
#: The provider answered with a refusal status; each gets its own code so the
#: panel can name the fix in one sentence (OJ plain errors).
STATUS_CODES: dict[int, str] = {
    401: "assistant_upstream_key_refused",
    403: "assistant_upstream_key_refused",
    402: "assistant_upstream_no_credit",
    429: "assistant_upstream_busy",
    500: "assistant_upstream_busy",
    502: "assistant_upstream_busy",
    503: "assistant_upstream_busy",
    504: "assistant_upstream_busy",
}

#: One fresh connection per entry, each waiting that many seconds (OJ-15166,
#: OJ-SMOOTH). Measured on silver, Mon 16 Nov 2026: about one connect in five
#: to the provider is dropped silently while the rest open in 0.05 to 0.45 s,
#: and a fresh socket (new source port) is what gets through, not a longer
#: wait. A good connect and TLS take 0.27 s at most there, so a dropped try
#: costs 0.6 s; later tries wait longer for slow networks. All six fail
#: together far less than once in 10,000 and give up in 7.8 s, where three
#: 4 s tries gave up in 12 s. No request has left the machine
#: when a connect fails, so these retries cannot bill twice.
CONNECT_TIMEOUTS_S: tuple[float, ...] = (0.6, 0.6, 0.6, 1.0, 2.0, 3.0)
_CONNECT_RETRIES: int = len(CONNECT_TIMEOUTS_S) - 1

#: Provider gateway statuses that mean the completion was not served; one
#: re-send is allowed for these, and for a stream that broke before its first
#: frame, never after a frame arrived (OJ-SMOOTH).
_RESEND_STATUSES: frozenset[int] = frozenset({502, 503, 504})
_RESENDS: int = 1


_log = logging.getLogger(__name__)
#: The provider costs of the model calls made for the current /agent request (None where unknown).
_SPEND: ContextVar[list[float | None] | None] = ContextVar("oj_spend", default=None)

#: Idle seconds a connection to the provider stays pooled for the next call
#: (OJ-SMOOTH). Reusing one skips the connect, which is where silver loses
#: whole seconds in bursts of dropped connects: the second call of a tool loop
#: and the next turn of a running chat send on the open connection.
KEEPALIVE_S: float = 60.0
#: A status read warms the pool at most this often (the panel reads status when it opens).
WARM_EVERY_S: float = 30.0


@dataclass
class _Pool:
    """One pooled client per event loop: an engine has one loop, each test its own."""

    loop: asyncio.AbstractEventLoop | None = None
    client: httpx.AsyncClient | None = None
    warmed_at: float = -WARM_EVERY_S
    tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def get(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self.loop is not loop or self.client is None or self.client.is_closed:
            limits = httpx.Limits(max_keepalive_connections=4, keepalive_expiry=KEEPALIVE_S)
            self.loop, self.client, self.warmed_at = loop, httpx.AsyncClient(limits=limits), -WARM_EVERY_S
        return self.client


_POOL = _Pool()


@dataclass
class _CallClock:
    """Where one model call's time went, logged as one line (OJ-SMOOTH): connects, re-sends, first byte."""

    model: str
    started: float = field(default_factory=time.perf_counter)
    connects: int = 0
    #: TCP connects actually opened; 0 on a call that reused a pooled connection.
    opened: int = 0
    resends: int = 0
    headers_s: float | None = None
    first_frame_s: float | None = None

    def now(self) -> float:
        return round(time.perf_counter() - self.started, 2)

    async def trace(self, event: str, _info: dict[str, Any]) -> None:
        if event == "connection.connect_tcp.complete":
            self.opened += 1

    def log(self, outcome: str) -> None:
        _log.info(
            "assistant model call %s: model=%s connects=%d opened=%d resends=%d headers_s=%s first_frame_s=%s "
            "total_s=%s",
            outcome,
            self.model,
            self.connects,
            self.opened,
            self.resends,
            self.headers_s,
            self.first_frame_s,
            self.now(),
        )


def _timeout(connect_s: float) -> httpx.Timeout:
    return httpx.Timeout(connect=connect_s, read=180.0, write=30.0, pool=10.0)


AGENT_SYSTEM_PROMPT: str = (
    "OJ is your name: you are the DJ assistant inside Open DJ, a local-first DJ "
    "app, which draws you as a glass of orange juice. Keep a plain, friendly tone. "
    "You act only through the tools you are given, which call this engine's own "
    "HTTP API: read status, the open performance page and the library freely; "
    "library writes and performance commands are shown to the user, who approves "
    "or declines each one. Be brief. Never say something happened unless a tool "
    "result says it did, and say plainly when a tool failed or was declined. "
    "Before a run of several reads, say in one short line what you are checking."
    "Say what happened in plain words: never paste raw error text, JSON, HTTP status codes, "
    "or the ids of tracks, playlists or sets into a reply; name a track by its title and artist."
)

#: A final reply at least this long gets a summary event (OJ backlog B9); shorter ones are left alone.
SUMMARY_MIN_CHARS: int = 700
#: The summary call's whole system prompt: it sees only the reply, offers no tools, and may add nothing.
SUMMARY_PROMPT: str = (
    "Summarise the assistant reply you are given in one or two short plain sentences for a DJ. "
    "Say only what the reply says; add nothing, claim nothing it does not claim, no ids, no markdown."
)

#: Rides every turn that offers the notebook tools (OJ-16253).
NOTEBOOK_PROMPT: str = (
    "When he voices a feature request, a complaint or a bug, call feedback_log with his exact words, then say in "
    "one short line that it is logged and the team picks these up; do not debate it. When he asks you to remember "
    "something, call memory_add. Never say you noted, logged or will remember anything unless that call returned ok."
)

#: Rides every turn that offers skill_save (OJ skills): when to offer to save or update a skill, never to save unasked.
SKILLS_PROMPT: str = (
    "Offer a skill (a saved procedure) with skill_offer and one line, only when he corrected how you did a "
    "job of 3 or more steps and it worked, said always, from now on or next time about one, or memory shows "
    "you did it before; offer an update the same way when he corrected a skill you read or a step failed. "
    "Those are reasons to offer, never to save: skill_save only when he asks in words to save or learn it. "
    "A taste or a fact is memory_add. Read write-a-skill first. Once per topic."
)

#: Sent as a system line on a reply's last step, which offers no tool calls.
LAST_STEP_PROMPT: str = (
    "This is your last step in this reply: you cannot call tools now. In two or three short lines, say "
    "what is done, what is left, and that he can say keep going to carry on."
)
#: The tool result a read repeated with the same arguments in one reply gets instead of a second read.
SAME_AS_BEFORE: dict[str, Any] = {
    "same_as_before": True,
    "note": "You already made this exact read in this reply; nothing was re-read. Use that earlier result.",
}
#: Said when the cap stops a reply and the model's last step wrote nothing.
CAP_LINE: str = "I hit my step limit for this reply ({cap} steps) before finishing. Say keep going and I will carry on."

#: Heads the capability map, one ``- name: first sentence`` line per tool the turn offers.
CAPABILITY_MAP_HEADER: str = "What you can do (tool: what it does):"

#: A sentence ends at . ! or ? followed by a capital letter or the end; ``e.g. /api`` does not end one.
_SENTENCE_END = re.compile(r"[.!?](?=\s+[A-Z]|\s*$)")

PROVIDER_CATALOG_PROMPT: str = (
    "When a suggestion comes from a music-intelligence or production-library "
    "provider (Epidemic Sound, Soundstripe, or any other licensed catalog), "
    "you must name the provider and its catalog constraint on every hit. Call "
    "label_provider_hit before presenting the track. Never describe a "
    "production-library result as a track already in the user's owned library; "
    "those hits are catalog-only until the user licenses and imports them."
)


class UpstreamError(RuntimeError):
    """The model upstream refused, broke off, or sent something unparseable."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        #: The provider's HTTP status when it refused the call, else None.
        self.status = status


def error_code(exc: UpstreamError) -> str:
    """The terminal error event's code: what kind of failure, for the panel's plain sentence."""
    if isinstance(exc, UpstreamUnreachable):
        return REFUSED_CODE if exc.refused else UNREACHABLE_CODE
    return STATUS_CODES.get(exc.status or 0, UPSTREAM_ERROR_CODE)


class UpstreamUnreachable(UpstreamError):
    """No connection to the model upstream opened in any try; nothing was sent."""

    def __init__(self, message: str, *, refused: bool = False) -> None:
        super().__init__(message)
        #: The last try was actively refused (not a timeout or a failed name lookup).
        self.refused = refused


def _refused(exc: BaseException) -> bool:
    """Whether a connect failure was an active refusal, anywhere in its cause chain."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, ConnectionRefusedError) or "refused" in str(seen).lower():
            return True
        seen = seen.__cause__ or seen.__context__
    return False


class _Resendable(UpstreamError):
    """The completion was sent but nothing of it arrived, in a way one re-send may cure."""


# ----- upstream wire ------------------------------------------------------
async def sse_payloads(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """Each JSON ``data:`` payload of an OpenAI-compatible SSE stream, to ``[DONE]``.

    Raises on a non-JSON or non-object payload, an in-band ``error``, or an end
    of stream before ``[DONE]`` rather than skipping it: a reply with a silent
    hole in it is worse than no reply.
    """
    done = False
    async for line in response.aiter_lines():
        if done or not line.startswith("data:"):
            continue  # blank separators, ': keep-alive' comments, event:/id:, and the body's end after [DONE]
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            # Read on to the end of the body (OJ-15175): a connection with unread bytes cannot be pooled.
            done = True
            continue
        try:
            payload = json.loads(data)
        except json.JSONDecodeError as exc:
            raise UpstreamError(f"upstream sent a non-JSON SSE payload: {data[:200]!r}") from exc
        if not isinstance(payload, dict):
            raise UpstreamError(f"upstream sent a non-object SSE payload: {data[:200]!r}")
        if payload.get("error") is not None:
            raise UpstreamError(f"upstream reported an error mid-stream: {payload['error']}")
        yield payload
    if not done:
        raise UpstreamError("upstream closed the stream before [DONE]; the reply may be cut short")


def _wire(message: AgentMessage) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        wire["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        wire["tool_call_id"] = message.tool_call_id
    return wire


def _one_line(text: str) -> str:
    """``text`` with every whitespace and control character (any line break) as a space."""
    return "".join(" " if c.isspace() or unicodedata.category(c)[0] == "C" else c for c in text)


def _first_sentence(text: str) -> str:
    """The first sentence of ``text`` on one line, or all of it when it has no sentence end."""
    flat = _one_line(text).strip()
    end = _SENTENCE_END.search(flat)
    return flat[: end.end()] if end else flat


def capability_map(tools: Sequence[ToolSpec]) -> str:
    """What the turn's tools can do, one line each, so a new tool needs no prompt edit."""
    lines = "\n".join(f"- {spec.name}: {_first_sentence(spec.description)}" for spec in tools)
    return f"{CAPABILITY_MAP_HEADER}\n{lines}"


def _skills_sections(tools: Sequence[ToolSpec], skills: str) -> list[str]:
    """OJ skills: the index rides with skill_read (bodies load by it); the offer rule with skill_save."""
    offered = {tool.name for tool in tools}
    index = [skills] if skills and "skill_read" in offered else []
    return index + ([SKILLS_PROMPT] if "skill_save" in offered else [])


def system_prompt(context: Sequence[ContextRef], tools: Sequence[ToolSpec], memory: str = "", skills: str = "") -> str:
    """The agent prompt, the map of the turn's tools, and the things the user pointed at, if any.

    Each chip renders on one line, so a label cannot open a prompt section.
    """
    sections = [AGENT_SYSTEM_PROMPT]
    # PLUG-13651: the catalog rule names label_provider_hit, so it rides only a turn that offers it.
    if any(tool.name == "label_provider_hit" for tool in tools):
        sections.append(PROVIDER_CATALOG_PROMPT)
    # OJ8: claims about what the room hears only from a result in this reply.
    if any(tool.name == "room_read" for tool in tools):
        sections.append(ROOM_TRUTH_PROMPT)
    # OJ-16253: the notebook rule names feedback_log, so it rides only a turn that offers it.
    if any(tool.name == "feedback_log" for tool in tools):
        sections.append(NOTEBOOK_PROMPT)
    if memory:
        sections.append(memory)
    sections += _skills_sections(tools, skills)
    if tools:
        sections.append(capability_map(tools))
    if context:
        refs = "\n".join(f"- {ref.kind} {_one_line(ref.id)}: {_one_line(ref.label)}" for ref in context)
        sections.append(f"The user attached these to the conversation (kind id: label):\n{refs}")
    return "\n\n".join(sections)


def _wire_history(history: Sequence[AgentMessage], system: str = AGENT_SYSTEM_PROMPT) -> list[dict[str, Any]]:
    """System prompt, then history with each tool result right after its call.

    OpenAI-compatible APIs reject a tool result that does not directly follow
    the assistant turn that asked for it; a client that appended a held
    call's result after a newer user message would otherwise 400 upstream.
    """
    results = {m.tool_call_id: m for m in history if m.role == "tool"}
    wire = [{"role": "system", "content": system}]
    placed: set[str] = set()
    for message in history:
        if message.role == "tool":
            continue
        wire.append(_wire(message))
        for call in message.tool_calls or []:
            if call.id in results and call.id not in placed:
                placed.add(call.id)
                wire.append(_wire(results[call.id]))
    return wire


def _tool_schema(spec: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": spec.name, "description": spec.description, "parameters": spec.parameters},
    }


@dataclass
class Turn:
    """One streamed assistant turn: its text and its (index-keyed) call fragments."""

    text: str = ""
    parts: dict[int, dict[str, str]] = field(default_factory=dict)
    #: The provider's own cost for this call (OpenRouter's usage.cost, USD), None until a usage frame arrives.
    cost: float | None = None

    def add(self, fragment: dict[str, Any]) -> None:
        index, call_id = fragment.get("index") or 0, fragment.get("id") or ""
        if not isinstance(index, int) or not isinstance(call_id, str):
            raise TypeError(f"tool call fragment has a bad index or id: {fragment}")
        part = self.parts.setdefault(index, {"id": "", "name": "", "args": ""})
        function = fragment.get("function") or {}
        part["id"] = call_id or part["id"]
        part["name"] += function.get("name") or ""
        part["args"] += function.get("arguments") or ""

    def calls(self) -> tuple[list[ToolCall], dict[str, str]]:
        """The calls, plus ``{call_id: problem}`` for arguments that are not a JSON object."""
        calls, bad = [], {}
        for part in (self.parts[i] for i in sorted(self.parts)):
            if not part["id"] or not part["name"]:
                raise UpstreamError(f"upstream sent a tool call without an id or name: {part}")
            try:
                arguments = json.loads(part["args"] or "{}")
            except json.JSONDecodeError:
                arguments = None
            if not isinstance(arguments, dict):
                bad[part["id"]] = f"arguments are not a JSON object: {part['args'][:200]!r}"
                arguments = {}
            calls.append(ToolCall(id=part["id"], name=part["name"], arguments=arguments))
        return calls, bad


def _is_choiceless_frame(payload: dict[str, Any]) -> bool:
    """A frame may omit choices only to carry usage, or (Azure) prompt-filter results."""
    return isinstance(payload.get("usage"), dict) or isinstance(payload.get("prompt_filter_results"), list)


def _take_frame(payload: dict[str, Any], turn: Turn) -> str:
    """Add one frame to ``turn`` and return its text; a frame of any other shape is an UpstreamError."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if isinstance(usage, dict) and isinstance(usage.get("cost"), (int, float)):
        turn.cost = (turn.cost or 0.0) + float(usage["cost"])
    if isinstance(payload, dict) and payload.get("choices") in (None, []):
        if _is_choiceless_frame(payload):
            return ""
        raise UpstreamError(f"upstream sent a frame with no choices that is not a usage frame: {str(payload)[:200]!r}")
    try:
        delta = payload["choices"][0].get("delta")
        if delta is None:
            return ""
        for fragment in delta.get("tool_calls") or []:
            turn.add(fragment)
        content = delta.get("content") or ""
        turn.text += content
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise UpstreamError(f"upstream sent a malformed completion frame: {str(payload)[:200]!r}") from exc
    return content


async def complete(
    upstream: Upstream,
    model: str,
    messages: list[dict[str, Any]],
    tools: Sequence[ToolSpec],
    turn: Turn,
    *,
    tool_choice: str | None = None,
) -> AsyncGenerator[str, None]:
    """Stream one completion of wire ``messages`` into ``turn``, yielding its text deltas.

    ``tool_choice="none"`` offers the tools but lets the model call none (a reply's last step).
    Every failure, before or after the first byte, is an UpstreamError.
    """
    body: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
    if upstream.mode == "byok":
        body["usage"] = {"include": True}  # OpenRouter adds its usage block, cost included, to the last frame
    if tools:
        body["tools"] = [_tool_schema(spec) for spec in tools]
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
    url = f"{upstream.base_url}/chat/completions"
    clock = _CallClock(model=model)
    outcome = "failed"
    try:
        for resend in range(_RESENDS + 1):
            clock.resends = resend
            frames = 0
            try:
                async for content in _stream_once(upstream, url, model, body, turn, clock):
                    frames += 1
                    if content:
                        yield content
                outcome = "ok"
                spend = _SPEND.get()
                if spend is not None:
                    spend.append(turn.cost)
                return
            except _Resendable as exc:
                # Only before any frame: a turn half-streamed is never streamed twice.
                if frames or resend == _RESENDS:
                    raise UpstreamError(str(exc), status=exc.status) from exc
    finally:
        clock.log(outcome)


async def _stream_once(
    upstream: Upstream, url: str, model: str, body: dict[str, Any], turn: Turn, clock: _CallClock
) -> AsyncGenerator[str, None]:
    """One sent completion, yielding each frame's text (possibly ""); connects are retried first."""
    for attempt, connect_s in enumerate(CONNECT_TIMEOUTS_S):
        clock.connects += 1
        try:
            async with _POOL.get().stream(
                "POST",
                url,
                json=body,
                headers=upstream.headers(),
                timeout=_timeout(connect_s),
                extensions={"trace": clock.trace},
            ) as response:
                clock.headers_s = clock.now()
                if response.status_code != 200:
                    text = (await response.aread()).decode("utf-8", errors="replace")
                    error = _Resendable if response.status_code in _RESEND_STATUSES else UpstreamError
                    raise error(
                        f"{upstream.mode} upstream returned {response.status_code} for model {model}: {text[:600]}",
                        status=response.status_code,
                    )
                async for payload in sse_payloads(response):
                    if clock.first_frame_s is None:
                        clock.first_frame_s = clock.now()
                    yield _take_frame(payload, turn)
            return
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # Nothing was sent: the connection never opened, so trying again cannot bill twice.
            if attempt == _CONNECT_RETRIES:
                raise UpstreamUnreachable(
                    f"could not reach the {upstream.mode} upstream at {url} in {attempt + 1} connects: {exc!r}",
                    refused=_refused(exc),
                ) from exc
        except (httpx.RemoteProtocolError, httpx.ReadError) as exc:
            raise _Resendable(f"the {upstream.mode} upstream at {url} broke off: {exc!r}") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"could not reach the {upstream.mode} upstream at {url}: {exc!r}") from exc


def warm(upstream: Upstream) -> None:
    """Open a pooled connection to the provider in the background, so the next turn need not connect.

    Called when the panel reads status. A warm-up failure is logged and
    changes nothing: the turn itself still connects and reports its own error.
    """
    client = _POOL.get()  # first: a new loop or closed client resets warmed_at, so its pool is warmed too
    if time.perf_counter() - _POOL.warmed_at < WARM_EVERY_S:
        return
    _POOL.warmed_at = time.perf_counter()

    async def _open() -> None:
        started = time.perf_counter()
        try:
            async with client.stream(
                "GET", f"{upstream.base_url}/key", headers=upstream.headers(), timeout=_timeout(CONNECT_TIMEOUTS_S[-1])
            ) as response:
                await response.aread()
            _log.info(
                "assistant warm-up opened in %.2f s (status %d)", time.perf_counter() - started, response.status_code
            )
        except httpx.HTTPError as exc:
            _log.info("assistant warm-up failed after %.2f s: %r", time.perf_counter() - started, exc)

    task = asyncio.get_running_loop().create_task(_open())
    _POOL.tasks.add(task)
    task.add_done_callback(_POOL.tasks.discard)


# ----- tool calls ---------------------------------------------------------
def held_calls(payload: AgentIn) -> tuple[list[ToolCall], set[str]]:
    """Calls with no tool result yet, and the ids of those that may run.

    Raises ValueError on a reused call id, a tool result that answers no
    call, or an approval for a call that is not held: each means the
    client's history is not the one this endpoint streamed.

    Only the FINAL assistant turn (followed by nothing but tool results) can
    run an approved call, on every lane. A call left unanswered in an earlier
    turn is answered ``declined_by_user`` whatever the approvals say: that is
    what the stream already did when the user moved on, and a forged earlier
    turn must not ride on a genuine last turn. The keyless instant lane
    additionally needs ``tiers.Intent.matches`` to re-derive that final
    turn's call (id, name, arguments) from the user turn before it; anything
    else needs a key.
    """
    calls = [c for m in payload.messages if m.role == "assistant" for c in m.tool_calls or []]
    if reused := sorted(i for i, n in Counter(c.id for c in calls).items() if n > 1):
        raise ValueError(f"assistant turns reuse tool call ids: {reused}")
    known = {c.id for c in calls}
    answered = {m.tool_call_id for m in payload.messages if m.role == "tool"}
    if orphans := answered - known:
        raise ValueError(f"tool results answer no tool call: {sorted(map(str, orphans))}")
    held = [c for c in calls if c.id not in answered]
    approved = set(payload.approved_tool_call_ids)
    if stray := approved - {c.id for c in held}:
        raise ValueError(f"approved ids are not held tool calls: {sorted(stray)}")
    final = _final_turn_calls(payload.messages)
    return held, {c.id for c in held if c.id in approved and c in final}


def alternative_choices(payload: AgentIn, held: Sequence[ToolCall]) -> dict[str, str]:
    """Map each held call id the user retargeted to the alternative they picked.

    Raises ValueError on an id that is not held, or a call that is both approved
    and retargeted: the client's history is not the one this endpoint streamed.
    """
    held_ids = {c.id for c in held}
    approved = set(payload.approved_tool_call_ids)
    chosen: dict[str, str] = {}
    for item in payload.approved_alternatives:
        if item.call_id not in held_ids:
            raise ValueError(f"approved alternatives are not held tool calls: {[item.call_id]}")
        if item.call_id in approved:
            raise ValueError(f"call {item.call_id} cannot be both approved and an alternative")
        if item.call_id in chosen:
            raise ValueError(f"approved alternatives reuse call ids: {[item.call_id]}")
        chosen[item.call_id] = item.alternative_id
    return chosen


def _final_turn_calls(messages: Sequence[AgentMessage]) -> list[ToolCall]:
    """The calls of the last assistant turn, if only tool results follow it."""
    last = next((m for m in reversed(messages) if m.role != "tool"), None)
    return (last.tool_calls or []) if last is not None and last.role == "assistant" else []


def _failed(call: ToolCall, code: str, message: str) -> ToolResultEvent:
    return ToolResultEvent(call_id=call.id, ok=False, error=ToolError(code=code, message=message))


async def _execute(call: ToolCall, spec: ToolSpec | None, ctx: ToolContext) -> ToolResultEvent:
    if spec is None:
        return _failed(call, "unknown_tool", f"no tool named {call.name!r}")
    try:
        return ToolResultEvent(call_id=call.id, ok=True, result=await spec.run(ctx, call.arguments))
    except ToolFailure as exc:
        return _failed(call, exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001  # a tool bug must still end the stream with a result
        return _failed(call, "tool_error", f"{type(exc).__name__}: {exc}")


def _confirm_reason(audible: bool) -> str:
    """The card already names the tool by its label, so this says only what waits and why."""
    reason = "Runs only after your approval"
    return reason + (" - a deck is audible, so the room will hear it" if audible else "")


@dataclass
class _Loop:
    """One request's working state: the history the model sees and the tool table."""

    history: list[AgentMessage]
    tools: dict[str, ToolSpec]
    ctx: ToolContext
    #: Steps this reply may take; steps_raise lifts it up to STEP_CAP_CEILING.
    step_cap: int = MAX_TOOL_ROUNDS
    #: Read calls already answered in this reply, by name and arguments.
    reads: set[str] = field(default_factory=set)

    def answer(self, result: ToolResultEvent) -> list[BaseModel]:
        """The result event and the tool message that carries it in history."""
        content = result.result if result.ok else {"error": result.error.model_dump() if result.error else None}
        message = AgentMessage(role="tool", tool_call_id=result.call_id, content=json.dumps(content))
        self.history.append(message)
        return [result, MessageEvent(message=message)]

    async def resolve_held(
        self,
        held: list[ToolCall],
        approved: set[str],
        chosen: Mapping[str, str] | None = None,
    ) -> AsyncIterator[BaseModel]:
        final = {c.id for c in _final_turn_calls(self.history)}
        chosen = dict(chosen or {})
        for call in held:
            if call.id in chosen and call.id in final:
                result = await self._run_alternative(call, chosen[call.id])
            elif call.id in approved:
                result = await _execute(call, self.tools.get(call.name), self.ctx)
            elif call.id in final:
                result = _failed(call, DECLINED_CODE, "the user declined this call")
            else:
                result = _failed(call, DECLINED_CODE, SET_ASIDE_MESSAGE)
            for event in self.answer(result):
                yield event

    async def _run_alternative(self, call: ToolCall, alternative_id: str) -> ToolResultEvent:
        """Run the retargeted call if it is still offered; never the original audible load."""
        classif = classify(call, self.ctx.preapproved, self.ctx.audible_decks, self.ctx.free_decks)
        alt = next((item for item in classif.alternatives if item.id == alternative_id), None)
        if alt is None:
            return _failed(
                call,
                "alternative_unavailable",
                "that other deck is no longer free",
            )
        result = await _execute(alt.call, self.tools.get(alt.call.name), self.ctx)
        if result.call_id == call.id:
            return result
        return result.model_copy(update={"call_id": call.id})

    def raise_steps(self, call: ToolCall) -> ToolResultEvent:
        """steps_raise: the loop's own budget, so the loop answers it, never the engine."""
        wanted = call.arguments.get("steps")
        if isinstance(wanted, bool) or not isinstance(wanted, int) or wanted < 1:
            return _failed(call, "invalid_arguments", f"steps must be a whole number, got {wanted!r}")
        self.step_cap = max(self.step_cap, min(wanted, STEP_CAP_CEILING))
        return ToolResultEvent(
            call_id=call.id, ok=True, result={"steps_raised_to": self.step_cap, "ceiling": STEP_CAP_CEILING}
        )

    async def run_read(self, call: ToolCall, spec: ToolSpec | None) -> ToolResultEvent:
        key = f"{call.name}:{json.dumps(call.arguments, sort_keys=True)}"
        if key in self.reads:
            return ToolResultEvent(call_id=call.id, ok=True, result=SAME_AS_BEFORE)
        result = await _execute(call, spec, self.ctx)
        if result.ok:
            self.reads.add(key)
        return result

    async def take_turn(
        self,
        text: str,
        calls: list[ToolCall],
        bad: dict[str, str],
        held: list[ToolCall],
        steps_left: int | None = None,
    ) -> AsyncIterator[BaseModel]:
        """Record the assistant turn, run its read calls, hold its confirm calls."""
        turn = AgentMessage(role="assistant", content=text or None, tool_calls=calls or None)
        self.history.append(turn)
        yield MessageEvent(message=turn)
        for call in calls:
            spec = self.tools.get(call.name)
            gate = spec.gate if spec is not None else "read"
            classif = classify(call, self.ctx.preapproved, self.ctx.audible_decks, self.ctx.free_decks)
            auto = gate == "confirm" and call.id not in bad and classif.verdict == "run"
            names = await display_names(self.ctx, call.arguments) if gate == "confirm" else {}
            yield ToolCallEvent(call=call, gate=gate, preapproved=auto, names=names, steps_left=steps_left)
            if call.id in bad:
                results = self.answer(_failed(call, "invalid_arguments", bad[call.id]))
            elif call.name == STEPS_TOOL:
                results = self.answer(self.raise_steps(call))
            elif auto:
                results = self.answer(await _execute(call, spec, self.ctx))
            elif gate == "confirm":
                held.append(call)
                results = [
                    ConfirmEvent(
                        call=call,
                        reason=_confirm_reason(self.ctx.audible),
                        alternatives=list(classif.alternatives),
                    )
                ]
            else:
                results = self.answer(await self.run_read(call, spec))
            for event in results:
                yield event


# ----- the loop -----------------------------------------------------------
async def _events(
    payload: AgentIn,
    held_now: tuple[list[ToolCall], set[str]],
    choice: TierChoice,
    upstream: Upstream | None,
    tools: Sequence[ToolSpec],
    ctx: ToolContext,
) -> AsyncIterator[BaseModel]:
    loop = _Loop(history=list(payload.messages), tools={t.name: t for t in tools}, ctx=ctx)
    yield TierEvent(tier=choice.tier, model=choice.model, reason=choice.reason)
    async for event in loop.resolve_held(*held_now, alternative_choices(payload, held_now[0])):
        yield event

    held: list[ToolCall] = []
    if choice.tier == "instant":
        if choice.intent is not None and not choice.intent.resumed:
            async for event in loop.take_turn("", [choice.intent.call], {}, held):
                yield event
        yield DoneEvent(reason="needs_confirmation" if held else "stop")
        return

    if upstream is None or choice.model is None:
        raise ValueError(f"tier {choice.tier} needs an upstream and a model")
    async for event in _model_rounds(
        loop, upstream, choice.model, system_prompt(payload.context, tools, ctx.memory, ctx.skills), tools
    ):
        yield event


async def _model_rounds(
    loop: _Loop, upstream: Upstream, model: str, system: str, tools: Sequence[ToolSpec]
) -> AsyncIterator[BaseModel]:
    held: list[ToolCall] = []
    loop.step_cap = max(loop.step_cap, raised_cap(loop.history))
    step = 0
    while step < loop.step_cap:
        step += 1
        #: Tool steps left counting this one; the last step (0) only talks.
        steps_left = loop.step_cap - step
        last = steps_left == 0
        turn = Turn()
        wire = _wire_history(loop.history, f"{system}\n\n{LAST_STEP_PROMPT}" if last else system)
        try:
            async for delta in complete(upstream, model, wire, tools, turn, tool_choice="none" if last else None):
                yield TextEvent(delta=delta)
            calls, bad = turn.calls()
        except UpstreamError as exc:
            yield ErrorEvent(code=error_code(exc), message=str(exc))
            return
        if last:
            calls, bad = [], {}
            if not turn.text:
                line = CAP_LINE.format(cap=loop.step_cap)
                turn.text = line
                yield TextEvent(delta=line)
        if calls or turn.text:
            async for event in loop.take_turn(turn.text, calls, bad, held, steps_left):
                yield event
        if held:
            yield DoneEvent(reason="needs_confirmation", step_cap=loop.step_cap)
            return
        if not calls:
            if len(turn.text) >= SUMMARY_MIN_CHARS:
                summary = await _summary(upstream, model, turn.text)
                if summary:
                    yield SummaryEvent(text=summary)
            yield DoneEvent(reason="turn_cap" if last else "stop", step_cap=loop.step_cap)
            return


def raised_cap(history: Sequence[AgentMessage]) -> int:
    """The highest cap an earlier steps_raise in this conversation set, so a big task keeps its steps."""
    best = MAX_TOOL_ROUNDS
    for message in history:
        if message.role != "tool" or not isinstance(message.content, str) or "steps_raised_to" not in message.content:
            continue
        try:
            value = json.loads(message.content).get("steps_raised_to")
        except (ValueError, AttributeError):
            continue
        if isinstance(value, int) and not isinstance(value, bool):
            best = max(best, min(value, STEP_CAP_CEILING))
    return best


async def _summary(upstream: Upstream, model: str, reply: str) -> str:
    """One no-tools call that sums up ``reply``; a failure is logged and the reply stays unfolded."""
    messages = [{"role": "system", "content": SUMMARY_PROMPT}, {"role": "user", "content": reply}]
    try:
        return "".join([delta async for delta in complete(upstream, model, messages, (), Turn())]).strip()
    except UpstreamError as exc:
        _log.warning("reply summary failed, the reply is shown in full: %s", exc)
        return ""


async def run_agent(
    payload: AgentIn,
    *,
    held: tuple[list[ToolCall], set[str]],
    choice: TierChoice,
    upstream: Upstream | None,
    tools: Sequence[ToolSpec],
    ctx: ToolContext,
    record: Callable[[float | None, int], None] | None = None,
) -> AsyncIterator[bytes]:
    """The NDJSON body of one ``/agent`` response.

    ``record`` gets the provider's total cost of the message's model calls (None when the provider
    did not say) and how many calls it made, once the stream ends.

    ``held`` is ``held_calls(payload)`` as returned, already validated by the
    caller, so only its runnable ids execute;
    ``upstream`` is None only for instant.
    """
    spend: list[float | None] = []
    _SPEND.set(spend)
    async for event in _events(payload, held, choice, upstream, tools, ctx):
        yield encode_event(event)
    if record is not None and spend:
        record(None if any(cost is None for cost in spend) else sum(c for c in spend if c is not None), len(spend))


__all__ = [
    "AGENT_SYSTEM_PROMPT",
    "CAPABILITY_MAP_HEADER",
    "CONNECT_TIMEOUTS_S",
    "PROVIDER_CATALOG_PROMPT",
    "REFUSED_CODE",
    "STATUS_CODES",
    "UNREACHABLE_CODE",
    "UPSTREAM_ERROR_CODE",
    "Turn",
    "UpstreamError",
    "UpstreamUnreachable",
    "capability_map",
    "complete",
    "error_code",
    "alternative_choices",
    "held_calls",
    "run_agent",
    "sse_payloads",
    "system_prompt",
    "warm",
]
