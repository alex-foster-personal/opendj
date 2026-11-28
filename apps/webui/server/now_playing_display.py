"""NOWPLAY-16832: the ``/now-playing`` TV page state, pure half (no FastAPI, no I/O, no clock).

``display_state`` turns the page's ui-mirror document plus the venue ``DisplaySettings``
into the exact document ``static/now-playing/display-render.js`` renders: ``playing``
(the audible deck's track, keys, BPM, progress), ``next``, ``variant``, ``clock_iso`` and
``title_hidden``. The caller passes the time in (``now_iso``); nothing here reads a clock.

The audible deck is the MASTER deck when it is playing with a channel gain above zero,
else the playing deck with the highest channel gain, ties to the lower deck number.

The mirror carries no next-up field, so ``next`` is the lowest-numbered loaded deck that
is not playing (the track a DJ has cued). ``settings.enabled`` is not consulted here: the
route decides whether to serve the page at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

from apps.b2b_session.peer_now_playing import _num, _unit, key_notations

TitleReveal = Literal["always", "after_60s", "never"]
DisplayVariant = Literal["poster", "strip"]

#: ``after_60s`` shows title and artist once the track has played this long.
TITLE_REVEAL_AFTER_S: Final[float] = 60.0
_TITLE_REVEALS: Final = frozenset({"always", "after_60s", "never"})
_VARIANTS: Final = frozenset({"poster", "strip"})


@dataclass(frozen=True)
class DisplaySettings:
    """Venue display settings, validated on construction (a bad value raises, never defaults)."""

    enabled: bool = False
    title_reveal: TitleReveal = "always"
    show_next: bool = True
    variant: DisplayVariant = "poster"

    def __post_init__(self) -> None:
        for name in ("enabled", "show_next"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"DisplaySettings.{name} must be a bool, got {getattr(self, name)!r}")
        if self.title_reveal not in _TITLE_REVEALS:
            raise ValueError(
                f"DisplaySettings.title_reveal must be one of {sorted(_TITLE_REVEALS)}, got {self.title_reveal!r}"
            )
        if self.variant not in _VARIANTS:
            raise ValueError(f"DisplaySettings.variant must be one of {sorted(_VARIANTS)}, got {self.variant!r}")


def display_state(mirror: dict[str, Any] | None, settings: DisplaySettings, now_iso: str) -> dict[str, Any]:
    """The ``/now-playing/api/state`` document for one mirror sample and the display settings."""
    decks = _loaded_decks(mirror)
    channels = _channels(mirror)
    master = mirror.get("master_deck") if mirror is not None else None
    audible_id = _audible_deck_id(
        decks, master if isinstance(master, int) and not isinstance(master, bool) else None, channels
    )
    playing = None if audible_id is None else _shape_playing(audible_id, decks[audible_id])
    title_hidden = playing is not None and _title_hidden(settings.title_reveal, playing["elapsed_s"])
    if playing is not None and title_hidden:
        playing["title"] = None
        playing["artist"] = None
    return {
        "playing": playing,
        "next": _next_up(decks, audible_id) if settings.show_next else None,
        "variant": settings.variant,
        "clock_iso": now_iso,
        "title_hidden": title_hidden,
    }


# ----- mirror reading


def _loaded_decks(mirror: dict[str, Any] | None) -> dict[int, dict[str, Any]]:
    """Loaded decks (non-empty ``stable_id``) by int deck number. A mirror with no decks
    object is read as empty, not raised: the page may still be booting."""
    decks_in = mirror.get("decks") if mirror is not None else None
    if not isinstance(decks_in, dict):
        return {}
    return {
        int(deck_id): deck
        for deck_id, deck in decks_in.items()
        if str(deck_id).isdigit()
        and isinstance(deck, dict)
        and isinstance(deck.get("stable_id"), str)
        and deck["stable_id"]
    }


def _channels(mirror: dict[str, Any] | None) -> dict[str, Any]:
    mixer = mirror.get("mixer") if mirror is not None else None
    channels = mixer.get("channels") if isinstance(mixer, dict) else None
    return channels if isinstance(channels, dict) else {}


def _gain(channels: dict[str, Any], deck_id: int) -> float:
    channel = channels.get(str(deck_id))
    gain = _unit(channel.get("on_air_gain")) if isinstance(channel, dict) else None
    return 0.0 if gain is None else gain


# ----- selection


def _audible_deck_id(decks: dict[int, dict[str, Any]], master: int | None, channels: dict[str, Any]) -> int | None:
    candidates = [deck_id for deck_id, deck in decks.items() if deck.get("playing") is True]
    if master is not None and master in candidates and _gain(channels, master) > 0:
        return master
    if candidates:
        return min(candidates, key=lambda deck_id: (-_gain(channels, deck_id), deck_id))
    return None


def _next_up(decks: dict[int, dict[str, Any]], audible_id: int | None) -> dict[str, Any] | None:
    if audible_id is None:
        return None
    cued = sorted(
        deck_id for deck_id, deck in decks.items() if deck_id != audible_id and deck.get("playing") is not True
    )
    if not cued:
        return None
    deck = decks[cued[0]]
    return {"title": _text(deck.get("title")), "artist": _text(deck.get("artist"))}


def _title_hidden(title_reveal: TitleReveal, elapsed_s: float | None) -> bool:
    if title_reveal == "never":
        return True
    if title_reveal == "after_60s":
        return elapsed_s is None or elapsed_s < TITLE_REVEAL_AFTER_S
    if title_reveal == "always":
        return False
    raise ValueError(f"unknown title_reveal {title_reveal!r}")


# ----- shaping


def _shape_playing(deck_id: int, deck: dict[str, Any]) -> dict[str, Any]:
    position = deck.get("position")
    position_ms = _num(position.get("ms")) if isinstance(position, dict) else None
    duration_ms = _num(deck.get("duration_ms"))
    key = deck.get("key")
    camelot, musical = key_notations(key if isinstance(key, str) else None)
    return {
        "deck": deck_id,
        "stable_id": deck["stable_id"],
        "title": _text(deck.get("title")),
        "artist": _text(deck.get("artist")),
        "key_camelot": camelot,
        "key_musical": musical,
        "bpm": _num(deck.get("bpm")),
        "elapsed_s": None if position_ms is None else position_ms / 1000.0,
        "duration_s": None if duration_ms is None else duration_ms / 1000.0,
        # Artwork bytes are served by a sibling route; the key keeps the page contract whole.
        "artwork": None,
    }


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None
