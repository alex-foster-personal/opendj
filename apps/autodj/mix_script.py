"""Mix script: the mix score's move lines, plus repeat blocks and color FX, run live (MIXSCRIPT-16451).

A transition plan (:mod:`apps.autodj.notation`) is tied to a track window and
runs once. A mix script is the same one-move-per-line text with no window: it
times moves in bars on a clock deck's tempo from the moment it starts, can
repeat a block N times or until stopped, and reaches the color FX knob::

    script low_swap_loop
    clock D1                       # bars run at deck 1's tempo (default: master)

    @0      D1 fader full
    @0 repeat forever every 16     # the block's moves are relative to each pass
      @0      D2 eq_low kill
      @0..4   D2 fader -> full
      @4      D1 eq_low kill
      @4      D2 eq_low flat
      @6      D1 color_fx echo
      @6..8   D1 color -> 0.8
      @8      D1 color off
      @8..12  mix -> full
    end

Grammar, line by line (``#`` starts a comment):

* ``script <name>`` (required, once) and ``clock D<n>`` | ``clock master`` (once, default master).
* a move: ``@<bar>`` or ``@<from>..<to>`` (also ``@<from>+<bars>``), then
  ``D1``..``D4`` or ``mix`` (the crossfader), then ``play`` | ``stop``, or
  ``<control> <value>`` (set) or ``<control> -> <value>`` (ramp across the range).
  Deck controls: ``eq_low`` ``eq_mid`` ``eq_high`` ``filter`` ``fader`` ``trim``.
  The channel has one color knob: ``filter`` and its alias ``color`` both turn
  it (``off`` = 0.5, exactly dry), and ``color_fx <filter|space|echo|crush>``
  picks what it plays (switching returns the knob to dry). ``color_fx off`` is
  FILTER at dry. Values are 0..1 numbers or ``kill`` (0), ``flat`` (0.5), ``full`` (1).
* ``@<bar> repeat <N|forever> every <bars>`` ... ``end``: the block's moves run
  once per pass, each pass ``<bars>`` long, at bars relative to the pass. Blocks
  nest; ``forever`` only at the top level, as the script's last block.

Fail fast: an unknown control, a value outside 0..1, a move that runs past its
pass, or a top-level move after a ``forever`` block is refused with the line.

:class:`Performer` is the pure scheduler: given the beat the clock has reached,
it answers the bus commands to send now. The server's runner
(``apps/webui/server/routes/mix_script.py``) feeds it the clock and sends what it
answers to the page as ``parallel`` orders.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from apps.autodj.notation import VALUE_WORDS, ScoreError, score_tokens

BEATS_PER_BAR = 4
#: Set and ramp controls a deck takes, and the bus command each one sends.
DECK_KNOBS: dict[str, tuple[str, str | None]] = {
    "eq_low": ("eq", "low"),
    "eq_mid": ("eq", "mid"),
    "eq_high": ("eq", "high"),
    "filter": ("filter", None),
    "fader": ("fader", None),
    "trim": ("trim", None),
}
#: The channel has ONE color knob: ``filter`` and ``color`` both turn it, and ``color_fx`` picks what it plays.
KNOB_ALIASES: dict[str, str] = {"color": "filter"}
COLOR_FX_EFFECTS: tuple[str, ...] = ("filter", "space", "echo", "crush")
DRY = 0.5
#: A pass this short would flood the page with orders; one beat is the floor.
MIN_PASS_BARS = 0.25
#: Finite repeats expand into moves; this caps a typo like ``repeat 100000``.
MAX_EXPANDED_MOVES = 20_000

_NUMBER = r"\d+(?:\.\d+)?"
_WHEN = re.compile(rf"^@({_NUMBER})(?:(\.\.|\+)({_NUMBER}))?$")
_DECK = re.compile(r"^D([1-4])$")


class MixScriptError(ScoreError):
    """A mix script that does not parse; the message names the line."""


# ----- model ---------------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    """One timed move. ``at`` and ``over`` are in beats from the start of the timeline they sit in."""

    at: float
    over: float | None
    deck: int | None  # None: the crossfader
    control: str  # a DECK_KNOBS key, "crossfader", "color_fx", "play" or "stop"
    value: float | str | None
    line: int

    def shifted(self, beats: float) -> Move:
        return Move(self.at + beats, self.over, self.deck, self.control, self.value, self.line)

    @property
    def end(self) -> float:
        return self.at + (self.over or 0.0)


@dataclass(frozen=True)
class MixScript:
    """A parsed script: finite moves on an absolute timeline, then an optional endless loop."""

    name: str
    clock: int | None  # None: the master deck
    moves: tuple[Move, ...]
    loop_at: float | None = None  # beats; where the forever block starts
    loop_beats: float | None = None
    loop_moves: tuple[Move, ...] = ()  # relative to each pass

    @property
    def length_beats(self) -> float | None:
        """The finite length in beats, or None when the script repeats forever."""
        if self.loop_at is not None:
            return None
        return max((move.end for move in self.moves), default=0.0)


# ----- parse ---------------------------------------------------------------------


def _where(number: int) -> str:
    return f"line {number}"


def _when(token: str, where: str) -> tuple[float, float | None]:
    match = _WHEN.fullmatch(token)
    if match is None:
        raise MixScriptError(f"{where}: a move starts with @<bar> or @<from>..<to>, got {token!r}")
    start = float(match.group(1))
    if match.group(2) is None:
        return start * BEATS_PER_BAR, None
    end_or_length = float(match.group(3))
    over = end_or_length - start if match.group(2) == ".." else end_or_length
    if over <= 0:
        raise MixScriptError(f"{where}: a range must end after it starts")
    return start * BEATS_PER_BAR, over * BEATS_PER_BAR


def _unit(token: str, where: str) -> float:
    value = VALUE_WORDS.get(token)
    if value is None and token == "off":
        value = DRY
    if value is None:
        try:
            value = float(token)
        except ValueError:
            raise MixScriptError(f"{where}: expected a value 0..1, kill, flat, full or off, got {token!r}") from None
    if not (math.isfinite(value) and 0.0 <= value <= 1.0):
        raise MixScriptError(f"{where}: {token!r} is outside 0..1")
    return value


def _move(tokens: list[str], number: int) -> Move:
    where = _where(number)
    if len(tokens) < 3:
        raise MixScriptError(f"{where}: a move needs a deck (D1..D4 or mix) and what to do")
    at, over = _when(tokens[0], where)
    target, rest = tokens[1], tokens[2:]
    if target == "mix":
        return _knob(at, over, None, "crossfader", rest, number)
    deck_match = _DECK.fullmatch(target)
    if deck_match is None:
        raise MixScriptError(f"{where}: expected D1..D4 or mix, got {target!r}")
    deck = int(deck_match.group(1))
    head = rest[0]
    if head in ("play", "stop") and len(rest) == 1:
        if over is not None:
            raise MixScriptError(f"{where}: {head} happens on one bar, not across a range")
        return Move(at, None, deck, head, None, number)
    if head == "color_fx":
        if over is not None or len(rest) != 2:
            raise MixScriptError(f"{where}: expected 'color_fx <{'|'.join(COLOR_FX_EFFECTS)}|off>' on one bar")
        if rest[1] not in (*COLOR_FX_EFFECTS, "off"):
            raise MixScriptError(f"{where}: color_fx takes {', '.join(COLOR_FX_EFFECTS)} or off, got {rest[1]!r}")
        return Move(at, None, deck, "color_fx", rest[1], number)
    knob = KNOB_ALIASES.get(head, head)
    if knob not in DECK_KNOBS:
        known = ", ".join([*DECK_KNOBS, *KNOB_ALIASES, "color_fx", "play", "stop"])
        raise MixScriptError(f"{where}: unknown control {head!r}; a deck takes {known}")
    return _knob(at, over, deck, knob, rest[1:], number)


def _knob(at: float, over: float | None, deck: int | None, control: str, args: list[str], number: int) -> Move:
    where = _where(number)
    if len(args) == 2 and args[0] == "->":
        if over is None:
            raise MixScriptError(f"{where}: a ramp needs a range, like @0..8")
        return Move(at, over, deck, control, _unit(args[1], where), number)
    if len(args) == 1 and args[0] != "->":
        if over is not None:
            raise MixScriptError(f"{where}: use '-> <value>' to ramp across a range")
        return Move(at, None, deck, control, _unit(args[0], where), number)
    raise MixScriptError(f"{where}: expected '<value>' or '-> <value>' after {control}")


@dataclass
class _Block:
    """A block being read: the top level or one ``repeat``."""

    line: int
    at: float = 0.0
    times: int | None = 1  # None: forever
    every: float = 0.0
    moves: list[Move] = field(default_factory=list)


_REPEAT = re.compile(rf"^@({_NUMBER})$")


def _open_repeat(tokens: list[str], number: int, depth: int) -> _Block:
    where = _where(number)
    if len(tokens) != 5 or tokens[1] != "repeat" or tokens[3] != "every" or _REPEAT.fullmatch(tokens[0]) is None:
        raise MixScriptError(f"{where}: expected '@<bar> repeat <N|forever> every <bars>'")
    if tokens[2] == "forever":
        if depth > 0:
            raise MixScriptError(f"{where}: repeat forever only at the top level, never inside another repeat")
        times = None
    elif tokens[2].isdigit() and int(tokens[2]) >= 1:
        times = int(tokens[2])
    else:
        raise MixScriptError(
            f"{where}: repeat takes a whole number of passes (1 or more) or forever, got {tokens[2]!r}"
        )
    try:
        every_bars = float(tokens[4])
    except ValueError:
        raise MixScriptError(f"{where}: every takes a number of bars, got {tokens[4]!r}") from None
    if not (math.isfinite(every_bars) and every_bars >= MIN_PASS_BARS):
        raise MixScriptError(f"{where}: a pass must be at least {MIN_PASS_BARS:g} bars")
    at = float(tokens[0][1:]) * BEATS_PER_BAR
    return _Block(line=number, at=at, times=times, every=every_bars * BEATS_PER_BAR)


def _close(block: _Block) -> list[Move]:
    """A finite repeat as the moves it expands to, on its parent's timeline."""
    _check_pass(block)
    assert block.times is not None
    if len(block.moves) * block.times > MAX_EXPANDED_MOVES:
        raise MixScriptError(f"line {block.line}: this repeat expands to more than {MAX_EXPANDED_MOVES} moves")
    return [move.shifted(block.at + n * block.every) for n in range(block.times) for move in block.moves]


@dataclass
class _Reader:
    """The state of one parse: the header, the open blocks, the forever block once closed."""

    name: str | None = None
    clock: int | None = None
    clock_seen: bool = False
    stack: list[_Block] = field(default_factory=lambda: [_Block(line=0)])
    forever: _Block | None = None

    def header(self, tokens: list[str], where: str) -> None:
        if tokens[0] == "script":
            if self.name is not None or len(tokens) != 2:
                raise MixScriptError(f"{where}: expected one 'script <name>' line")
            self.name = tokens[1]
            return
        if self.clock_seen or len(tokens) != 2:
            raise MixScriptError(f"{where}: expected one 'clock D<n>' or 'clock master' line")
        self.clock_seen = True
        if tokens[1] == "master":
            return
        deck_match = _DECK.fullmatch(tokens[1])
        if deck_match is None:
            raise MixScriptError(f"{where}: clock takes D1..D4 or master, got {tokens[1]!r}")
        self.clock = int(deck_match.group(1))

    def end(self, tokens: list[str], where: str) -> None:
        if len(self.stack) == 1 or len(tokens) != 1:
            raise MixScriptError(f"{where}: 'end' without an open repeat")
        block = self.stack.pop()
        if block.times is None:
            _check_pass(block)
            self.forever = block
        else:
            self.stack[-1].moves.extend(_close(block))

    def line(self, raw: str, number: int) -> None:
        tokens = score_tokens(raw)
        if not tokens:
            return
        where = _where(number)
        if self.forever is not None and len(self.stack) == 1:
            raise MixScriptError(f"{where}: nothing may follow a repeat forever block")
        if tokens[0] in ("script", "clock"):
            self.header(tokens, where)
        elif tokens[0] == "end":
            self.end(tokens, where)
        elif len(tokens) > 1 and tokens[1] == "repeat":
            self.stack.append(_open_repeat(tokens, number, depth=len(self.stack) - 1))
        elif tokens[0].startswith("@"):
            self.stack[-1].moves.append(_move(tokens, number))
        else:
            raise MixScriptError(f"{where}: cannot read {raw.strip()!r}")


def _in_order(moves: list[Move]) -> tuple[Move, ...]:
    return tuple(sorted(moves, key=lambda move: (move.at, move.line)))


def parse_mix_script(text: str) -> MixScript:
    """A :class:`MixScript` from its text, or :class:`MixScriptError` naming the first bad line."""
    reader = _Reader()
    for number, raw in enumerate(text.splitlines(), start=1):
        reader.line(raw, number)
    if len(reader.stack) > 1:
        raise MixScriptError(f"line {reader.stack[-1].line}: repeat has no 'end'")
    if reader.name is None:
        raise MixScriptError("missing the 'script <name>' line")
    moves = _in_order(reader.stack[0].moves)
    forever = reader.forever
    if forever is None:
        return MixScript(name=reader.name, clock=reader.clock, moves=moves)
    late = [move for move in moves if move.end > forever.at + 1e-9]
    if late:
        raise MixScriptError(
            f"line {late[0].line}: a top-level move must finish before the repeat forever block starts"
        )
    return MixScript(reader.name, reader.clock, moves, forever.at, forever.every, _in_order(forever.moves))


def _check_pass(block: _Block) -> None:
    for move in block.moves:
        if move.end > block.every + 1e-9:
            raise MixScriptError(
                f"line {move.line}: this move runs past the end of its {block.every / BEATS_PER_BAR:g}-bar pass "
                f"(repeat on line {block.line})"
            )


# ----- schedule --------------------------------------------------------------------


def _key(move: Move) -> tuple[int | None, str]:
    return move.deck, move.control


def command_for(deck: int | None, control: str, value: float | str | None) -> dict[str, Any]:
    """The bus command one control change sends (the shapes ``opendj`` verbs build)."""
    if control == "crossfader":
        return {"type": "crossfader", "value": value}
    if control in ("play", "stop"):
        return {"type": "play", "playing": control == "play", "deck": deck}
    if control == "color_fx" and value == "off":
        return {"type": "color_fx", "deck": deck, "effect": "filter", "value": DRY}
    if control == "color_fx":
        return {"type": "color_fx", "deck": deck, "effect": value}
    kind, band = DECK_KNOBS[control]
    command: dict[str, Any] = {"type": kind, "deck": deck, "value": value}
    if band is not None:
        command["band"] = band
    return command


@dataclass
class _Ramp:
    start: float
    over: float
    begin: float | None  # None until its first tick reads the value it leaves from
    to: float


class Performer:
    """Turns the clock's beat into bus commands. Pure: no IO, no clock of its own.

    ``tick(beat)`` answers every command due since the last tick: the steps
    whose bar was crossed and one value per ramp in flight. A ramp leaves from
    the value this performer last sent for that control, else from
    ``start_values`` (the live mixer read at run start), else from its target.
    """

    def __init__(self, script: MixScript, start_values: dict[tuple[int | None, str], float] | None = None) -> None:
        self.script = script
        self.sent: dict[tuple[int | None, str], float | str | None] = dict(start_values or {})
        self.ramps: dict[tuple[int | None, str], _Ramp] = {}
        self.beat = -1.0  # the last beat ticked; -1 so a move at beat 0 fires on the first tick
        self.commands_sent = 0

    def pass_index(self, beat: float) -> int:
        """Which pass of the forever block ``beat`` falls in (0 before the loop or without one)."""
        script = self.script
        if script.loop_at is None or script.loop_beats is None or beat < script.loop_at:
            return 0
        return int((beat - script.loop_at) // script.loop_beats)

    def finished(self, beat: float) -> bool:
        length = self.script.length_beats
        return length is not None and beat >= length and not self.ramps

    def _due(self, after: float, upto: float) -> list[Move]:
        """Moves whose start lies in (after, upto], on the absolute timeline."""
        script = self.script
        due = [move for move in script.moves if after < move.at <= upto]
        if script.loop_at is not None and script.loop_beats is not None and upto >= script.loop_at:
            first = max(0, int((after - script.loop_at) // script.loop_beats))
            last = int((upto - script.loop_at) // script.loop_beats)
            for n in range(first, last + 1):
                offset = script.loop_at + n * script.loop_beats
                due.extend(m.shifted(offset) for m in script.loop_moves if after < m.at + offset <= upto)
        return sorted(due, key=lambda move: (move.at, move.line))

    def tick(self, beat: float) -> list[dict[str, Any]]:
        if beat <= self.beat:
            return []
        out: dict[tuple[int | None, str], dict[str, Any]] = {}
        for move in self._due(self.beat, beat):
            key = _key(move)
            if move.over is None:
                self.ramps.pop(key, None)
                self._send(out, key, move.value)
            else:
                assert isinstance(move.value, float)
                self.ramps[key] = _Ramp(move.at, move.over, None, move.value)
        for key, ramp in list(self.ramps.items()):
            if ramp.begin is None:
                previous = self.sent.get(key)
                ramp.begin = previous if isinstance(previous, float) else ramp.to
            progress = min(1.0, (beat - ramp.start) / ramp.over)
            self._send(out, key, ramp.begin + (ramp.to - ramp.begin) * progress)
            if progress >= 1.0:
                del self.ramps[key]
        self.beat = beat
        return list(out.values())

    def _send(self, out: dict[tuple[int | None, str], dict[str, Any]], key: tuple[int | None, str], value: Any) -> None:
        deck, control = key
        if isinstance(value, float):
            value = round(value, 4)
        if control not in ("play", "stop") and self.sent.get(key) == value and key not in out:
            return
        self.sent[key] = value
        if control == "color_fx":  # switching the effect returns the knob to dry (COLORFX-8341)
            self.ramps.pop((deck, "filter"), None)
            self.sent[(deck, "filter")] = DRY
        out[key] = command_for(deck, control, value)
        self.commands_sent += 1


def start_values_from_mirror(mirror: dict[str, Any]) -> dict[tuple[int | None, str], float]:
    """The knob values a run leaves from, read off the UI mirror's mixer."""
    values: dict[tuple[int | None, str], float] = {}
    mixer = mirror.get("mixer") or {}
    crossfader = mixer.get("crossfader")
    if isinstance(crossfader, (int, float)) and not isinstance(crossfader, bool):
        values[(None, "crossfader")] = float(crossfader)
    channels = mixer.get("channels") or {}
    for deck_key, channel in channels.items():
        if not (isinstance(channel, dict) and str(deck_key).isdigit()):
            continue
        for control in ("eq_low", "eq_mid", "eq_high", "filter", "fader", "trim"):
            raw = channel.get(control)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                values[(int(deck_key), control)] = float(raw)
    return values
