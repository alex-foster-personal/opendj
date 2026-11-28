---
name: retime-a-transition-for-a-long-track
description: Use when the DJ says a mix starts too early or too late, or a long track needs a later mix out
---
1. Read the decks with `app_state`, and the playing track's sections with `track_sections`.
2. Pick the mix out point: the start of the outro, or the last breakdown before it.
3. Plan the mix with `transition_plan` from the playing deck into the next deck, with from_ms at that point.
4. Tell him the point you picked as minutes and seconds, and ask once.
5. On his yes, arm it with `transition_arm_next`, giving the same decks and from_ms.
6. To keep it for this pair of tracks, save the plan with `pair_transition_save`.

If the track has no sections, say so and ask him for a time.
