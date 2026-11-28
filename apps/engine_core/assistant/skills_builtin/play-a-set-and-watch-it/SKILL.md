---
name: play-a-set-and-watch-it
description: Use when the DJ asks OJ to play or run a saved set and keep it going
---
1. Find the set with `set_find`, by the words he used. If more than one matches, ask once which.
2. Start it with `set_run`. It plays the first track and keeps a watch that brings in each next track.
3. Say the set is running only when `set_run` answered running true. Otherwise say which check failed.
4. When he asks how it is going, read `duty_list` and `room_read` first. Say what plays and what comes next, never only that all is fine.
5. When he says stop or that he will take over, end the watch with `duty_cancel`. The music keeps playing.
