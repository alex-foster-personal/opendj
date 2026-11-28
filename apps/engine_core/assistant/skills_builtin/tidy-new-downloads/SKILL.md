---
name: tidy-new-downloads
description: Use when the DJ asks OJ to sort, check or tag tracks he just added to the library
---
1. Find the new tracks: the playlist he names with `playlist_tracks`, or a smartlist of recent additions from `smartlist_list` with `smartlist_tracks`. If neither, ask once.
2. Check titles with `title_fix_proposals`, and apply fixes with `title_fix_apply` only after he says yes.
3. Check duplicates with `dedup_clusters`, and say which new tracks are already in the library.
4. Check `analysis_queue`, and say how many still wait for analysis.
5. Tag them with `tag_assign`, with the tag he names or one `tag_list` shows.
6. Sum up in two lines: what changed and what is left.
