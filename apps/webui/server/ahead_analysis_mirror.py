"""The page's ui-mirror fields the ahead-of-time drain reads (split from ahead_analysis.py, #16890).

Decks' loaded stable_ids and the xrun sentinel's counter (NATIVE-5886). A field
that is present in the wrong shape raises :class:`MirrorContractError` rather
than reading as absent. Pure functions over the mirror mapping: no I/O.
``ahead_analysis`` re-exports every name, so callers and tests are unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: The detector state a page publishes in ``xrun_sentinel.detector`` while its
#: xrun sentinel is installed and has not failed. Only this state makes the
#: published count a live counter (xrun-sentinel.ts ``XrunDetectorState``).
XRUN_DETECTOR_ARMED: str = "armed"
#: Every detector state a page may publish (xrun-sentinel.ts
#: ``XrunDetectorState``). Any other string is contract drift and raises.
XRUN_DETECTOR_STATES: frozenset[str] = frozenset({"unarmed", XRUN_DETECTOR_ARMED, "failed"})
#: A mirror received longer ago than this is no xrun counter. The page
#: publishes once a second and ten seconds is the mirror lease's own TTL
#: (routes/state.py LEASE_TTL_S), so a page past it has stopped publishing.
MIRROR_MAX_AGE_S: float = 10.0


class MirrorContractError(RuntimeError):
    """The page's ui-mirror carries a field this drain reads, in the wrong shape."""


def mirror_deck_tracks(mirror: Mapping[str, Any] | None) -> list[str]:
    """stable_ids loaded on any deck of the page's ui-mirror (NATIVE-5886).

    No mirror, no ``decks`` and a deck with no track all report nothing. A
    ``decks`` or deck that is present in another shape raises.
    """
    decks = (mirror or {}).get("decks")
    if decks is None:
        return []
    if not isinstance(decks, dict):
        raise MirrorContractError(f"ui-mirror decks is {type(decks).__name__}, expected an object")
    loaded: list[str] = []
    for deck_id, deck in decks.items():
        if not isinstance(deck, dict):
            raise MirrorContractError(f"ui-mirror deck {deck_id!r} is {type(deck).__name__}, expected an object")
        stable_id = deck.get("stable_id")
        if stable_id is None:
            continue
        if not isinstance(stable_id, str):
            raise MirrorContractError(
                f"ui-mirror deck {deck_id!r} stable_id is {type(stable_id).__name__}, expected a string"
            )
        loaded.append(stable_id)
    return loaded


def mirror_age_s(received_monotonic: float | None, *, now: float) -> float:
    """Seconds since the mirror was received. Infinite when none ever was."""
    return float("inf") if received_monotonic is None else now - received_monotonic


def mirror_xruns(mirror: Mapping[str, Any] | None, *, age_s: float) -> int | None:
    """The page's session xrun counter, when it can still rise (NATIVE-5886).

    None when there is no counter to guard with: no mirror, no
    ``xrun_sentinel``, a sentinel with no ``xruns``, a detector that is not
    armed (``failed``, ``unarmed``, or a page too old to say), or a mirror
    received more than MIRROR_MAX_AGE_S ago. A dead detector and a hung page
    both keep showing their last count, so that count is not read as "no new
    xruns". A count or detector state that is present in the wrong shape,
    including a detector string outside XRUN_DETECTOR_STATES, raises, because
    reading it as absent would hide the contract break.
    """
    sentinel = (mirror or {}).get("xrun_sentinel")
    if sentinel is None:
        return None
    if not isinstance(sentinel, dict):
        raise MirrorContractError(f"ui-mirror xrun_sentinel is {type(sentinel).__name__}, expected an object")
    if "xruns" not in sentinel:
        return None
    # XRUNHOLD-01: a page that counts xruns beyond its clock's resolution
    # (``hold_xruns``) is guarded by that count; an older page by every xrun.
    count = sentinel["hold_xruns"] if "hold_xruns" in sentinel else sentinel["xruns"]
    # type() and not isinstance(): JSON true is a bool, and bool is an int.
    if type(count) is not int or count < 0:
        field = "hold_xruns" if "hold_xruns" in sentinel else "xruns"
        raise MirrorContractError(f"ui-mirror xrun_sentinel.{field} is {count!r}, expected a non-negative integer")
    if "detector" not in sentinel:
        return None
    detector = sentinel["detector"]
    if not isinstance(detector, str):
        raise MirrorContractError(f"ui-mirror xrun_sentinel.detector is {detector!r}, expected a string")
    if detector not in XRUN_DETECTOR_STATES:
        raise MirrorContractError(
            f"ui-mirror xrun_sentinel.detector is {detector!r}, expected one of {sorted(XRUN_DETECTOR_STATES)}"
        )
    if detector != XRUN_DETECTOR_ARMED:
        return None
    if age_s > MIRROR_MAX_AGE_S:
        return None
    return count
