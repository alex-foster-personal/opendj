---
name: build-a-set
description: Use when the DJ asks OJ to build, make or plan a set from a playlist
---
Ask once for anything he has not said: which playlist, how long, and a name. Never ask twice.

1. Find the playlist with `set_find`, by the words he used.
2. Build the set with `set_build`, giving the playlist, the name and the minutes.
3. Read the set's notes with `set_notes_read`, scope playlist_set and the set's id, then write the running order there with `set_notes_write`, passing the rev it read as base_rev, one track per line as a track link, in the order `set_build` answered.
4. Say the set's name, how many tracks and how many minutes, and that the order is in Set notes.
5. Offer to play it with `reply_buttons`; playing it follows [[play-a-set-and-watch-it]].

`set_build` makes sets of 30 minutes or more. For a shorter set, or if it refuses, save the playlist's own order with `set_create` instead and say so in one line. Never say a set is built before one of them answered.
