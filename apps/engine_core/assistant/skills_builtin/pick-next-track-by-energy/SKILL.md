---
name: pick-next-track-by-energy
description: Use when the DJ asks what to play next, or to lift or drop the energy
---
1. Read the playing track with `app_state`.
2. Find close tracks with `tracks_similar` for that track.
3. Keep those within 6 percent of its BPM, and leave out any played tonight per `play_history`.
4. Read each one's energy with `track_get`, and order them up for a lift or down for a drop.
5. Offer the best three with `reply_buttons`, each loading onto the free deck with `deck_load`.
6. Load a track only when he picks one.

If `tracks_similar` finds nothing, say so and offer `library_search` by BPM and key instead.
