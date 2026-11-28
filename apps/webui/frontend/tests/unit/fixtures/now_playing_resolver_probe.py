"""Test-only bridge for running the production now-playing resolver from node tests."""

from __future__ import annotations

import json
import sys
from typing import Any

from apps.now_playing.resolve import NowPlayingState, answer, fold, observe_decks


def _run(payload: dict[str, Any]) -> dict[str, Any]:
    observations = payload.get("observations")
    if not isinstance(observations, list):
        raise TypeError("observations must be a list")

    state = NowPlayingState()
    answers: list[dict[str, Any]] = []
    for observation in observations:
        if not isinstance(observation, dict):
            raise TypeError("each observation must be an object")
        mirror = observation.get("mirror")
        observed_mono = observation.get("observed_mono")
        if (
            not isinstance(mirror, dict)
            or isinstance(observed_mono, bool)
            or not isinstance(observed_mono, (int, float))
        ):
            raise TypeError("each observation needs an object mirror and numeric observed_mono")
        state = fold(
            state,
            observe_decks(mirror),
            observed_mono=float(observed_mono),
            observed_wall=observation.get("observed_wall"),
        )
        answers.append(answer(state, stale=bool(observation.get("stale", False))))
    return {"answers": answers}


def main() -> None:
    for line in sys.stdin:
        if not line.strip():
            continue
        payload = json.loads(line)
        if not isinstance(payload, dict):
            raise TypeError("the probe input must be an object")
        print(json.dumps(_run(payload), separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
