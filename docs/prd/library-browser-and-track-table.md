# Library browser and track table (PRD)

Status: Partial as of Tue 27 Oct 2026; no column chooser or column reorder, the multi-pane browser is unproven, the 10k-track listing budget is open, playlist-tree reordering is open, and two Library-mode controls are inert. Area map: an internal file (an internal file for the routes). Code: apps/webui/frontend/src/lib/components/rb/BrowserPanel.svelte, apps/webui/frontend/src/lib/components/rb/browser/, apps/webui/server/routes/{tracks,playlists,playlist_tree,search,library}.py.
Requirements: LIBM-01..03, LIBM-08, LIBM-09, LIBM-20..22, LIBM-26, LIBM-29, LIBM-95, LIBM-105, LIBM-120, LIBM-122, LIBM-130, LIBM-133, LIBM-134, LIBM-160..163, LIBM-167, LIBM-171, LIBM-174, LIBM-175, LIBM-182, LIBMX-06, LIBUX-08, LIBUX-14, LIBUX-15, LIBUX-18, LIBUX-22, LIBUX-26, LIBWS-01..05, LIBTREE-01..03, UX-RAIL-01; proposed: PRD-LIB-01..PRD-LIB-07, not yet allocated.

## 1. Problem and user

The browser is the surface a DJ touches most: before a set to prepare crates, and during one to find the next track in seconds. The user is a DJ with thousands of tracks arriving from rekordbox, Serato or a folder of files, who expects a playlist tree on the left, a sortable table of tracks on the right, a search box that finds anything, and columns that show BPM, key, energy and rating at a glance. Agents need the same reads (list, search, which playlists hold a track) and the same writes (add, move, remove) to build sets. If the table is slow or wrong about which files exist, nothing downstream can be trusted.

## 2. What the field ships

- rekordbox 7: a tree of collection, playlists, intelligent playlists and devices beside a track list whose columns are chosen and reordered from the column header; a Track Filter narrows by attributes such as BPM, key, rating and My Tag (rekordbox 7 Instruction Manual, "Browsing" and "Track Filter" chapters).
- Mixxx 2.5: library tree of tracks, playlists, crates and computer folders; a search box with field filters such as `artist:` and `bpm:`; columns shown or hidden from the header's context menu (manual.mixxx.org/2.5, "The Mixxx Library").
- Serato DJ Pro: crates and subcrates, a searchable library with selectable columns, and a Prepare panel for queuing tracks (support.serato.com, Serato DJ Pro manual, "Library").
- Traktor Pro 4: a browser tree with playlists and an Explorer node, a search field, and a Preparation list (Traktor Pro 4 manual, native-instruments.com, "Browser").

## 3. What Open DJ has today

- One shared browser serves both modes: an icon rail, the playlist tree with real counts from `/playlists` and `/health`, and a paned track list; rows arrive hydrated from the listing payloads, with a lazy per-row fetch only for artwork and genre fallback (apps/webui/frontend/src/lib/components/rb/BrowserPanel.svelte:2-10). Library mode (`/`) is a full-window workspace on the same browser with a track inspector and no decks (LIBWS-01..03).
- Columns in screenshot order: filter funnel, cloud, order number, Preview strip, artwork, title, artist, key, BPM, plays, rating, comments, time, quality badge, energy, genre, stems, lyrics and an AutoPlay rank (apps/webui/frontend/src/lib/rb/library-column-widths.ts:5-29; TrackTable.svelte:8-10). Columns resize by drag (TrackTable.svelte:154-157). This review found no control to hide, show or reorder columns.
- The table DOM-virtualizes: only the scrolled window plus overscan is mounted, so a multi-thousand-row pane stays cheap (TrackTable.svelte:17-22; LIBM-122), and it scrolls natively on the compositor (LIBM-174).
- Loading: the browser holds one library index (`GET /api/v1/tracks/index`, apps/webui/server/routes/tracks.py:564; LIBM-171); a playlist pane fills with a 30-row first page, then 500-row pages of `GET /api/v1/playlists/{id}/tracks` (playlists.py:185; LIBM-133, LIBM-134).
- Search: in-pane client-side search and sort (BrowserPanel.svelte:9), plus a whole-collection FTS5 search over title, artist, genre, comments and tags at `GET /api/v1/search`, default 50 hits, at most 200 (apps/webui/server/routes/search.py:1-9, :25-26). A failed search shows a retry state (LIBMX-06); a hit hidden by active filters is shown with a bypass note (LIBUX-08).
- Honest rows: a track with no audio on this machine renders unavailable and is refused before deck load (LIBM-167); counts quote non-broken totals (LIBM-105); the tree draws loading, error and genuine-empty as distinct states (LIBUX-14).
- Editing: ratings PATCH with `If-Match` (BrowserPanel.svelte:8-9); Cmd+A, Cmd+C, Cmd+X and Cmd+V on tracks (LIBM-160..162); drag reorder in an editable playlist (LIBM-182) over atomic membership moves (LIBM-20..22, LIBM-26); an `Add to playlist...` picker for every drag (LIBM-95); which playlists hold a track (`GET /api/v1/tracks/{id}/playlists`, tracks.py:733; LIBM-29).
- Multi-pane: PARITY-TODO.md says only the active pane renders and panes 2 to 4 are blank lists with an inert stepper; `PaneTabs.svelte` now exists beside the table, so that row may be stale (unverified).
- Playlist-tree order: a stored-order endpoint exists (`GET` and `PUT /api/v1/playlist-tree/order`, playlist_tree.py:54, :61), while LIBTREE-01..03 (drag a playlist row, sort A to Z, fail loudly on an unreadable order file) are open.
- Inert by rule: the Library-mode preview Play button (LIBWS-04) and the Cmd-K quick selector (LIBWS-05) carry the not-implemented tooltip (PARITY-TODO.md, "Library workspace (/) backlog").

## 4. The gap and why it matters

1. No column chooser and no column reorder. Every reference product has both; a DJ who sorts by energy and never reads comments cannot reclaim the width.
2. The scale target is not proven. LIBM-120 sets 500 ms target and 1 s acceptable for a 10k-track listing and playlist detail, first rows and full fill, on the user's clock; the measured floor is still the open half.
3. Multi-pane is unproven. Four panes that each remember a playlist, search, sort and selection are a rekordbox habit; whether they work today is unverified.
4. Playlist-tree reordering and sort (LIBTREE-01..03) are open, so a DJ coming from rekordbox cannot arrange the tree.
5. Search has no field syntax. The FTS5 search ranks free text; there is no `bpm:` or `key:` filter like Mixxx's.

## 5. Requirements

1. PRD-LIB-01: A column chooser on the header's context menu shows, hides and reorders every column; the layout persists per mode and survives a restart.
2. PRD-LIB-02: LIBM-120 is closed with a measurement on a 10k-track library on a Mac: first rows and full fill for All Tracks and a 2,000-track playlist, within 500 ms target, 1 s acceptable.
3. PRD-LIB-03: Multi-pane is either proven (each pane keeps playlist, search, sort and selection, measured by an e2e) or the extra panes render inert with the PARITY-TODO tooltip.
4. PRD-LIB-04: LIBTREE-01..03 ship.
5. PRD-LIB-05: Collection search accepts field filters for at least BPM range, key and rating, and states the parsed filter back to the user.
6. PRD-LIB-06 (agent-native parity): every browser action (list, search, sort, column layout, add, move, remove, reverse lookup, tree order) has a typed HTTP route reachable from `opendj api`, and the column layout is readable and writable over the same route the UI uses.
7. PRD-LIB-07 (fail-fast): no row claims playable without a measured file or stream; no count includes broken rows without saying so; a column with no real data renders a dash with a hover `title`, never a placeholder value.

## 6. Non-goals

Smart-list rules and bulk operations (smart-playlists-and-bulk-ops.md); importing from vendor libraries (library-import-and-migration.md); streaming playback (streaming-catalogues.md); a Library Wheel redesign (LIBUX-06 ships); per-column analysis editing.

## 7. Quality signal

Mostly hygiene, mimicked from rekordbox's browser:

- Listing time on the user's clock against LIBM-120's budget, measured at 10k tracks: hygiene, mimicked.
- Scroll smoothness: frames over 50 ms while flinging a 10k-row list, read from the PERFPROBE-01 frame probe: hygiene, target zero in a 10 s fling.
- Honesty: share of rows whose playable state matches a file stat, target 100 percent on a sampled 200 rows: hygiene.
- Taste, calibrated against the product owner's ratings: default column set and widths, chosen from two or three screenshot variants at 1280x800.

Veto conditions: a row shown playable that refuses to load; a count that includes broken rows silently; a search that returns empty on an API error; a layout change that loses the selected row (LIBUX-18).

## 8. Dependencies and sequencing

TrackTable.svelte and BrowserPanel.svelte are hotspot files with a single owner per wave (the fan-out hotspot list), so column chooser and multi-pane work go in one lane. Sequence: measure LIBM-120 first (it may reorder everything), then the column chooser, then LIBTREE, then multi-pane, then search syntax. Depends on availability probing (LIBM-09) and the listing contract in apps/webui/server/rb_vendor.py.

## 9. Open decisions

1. Column layout per mode or global? Recommendation: per mode (Gig and Library), since Library mode is for preparation and wants comments and genre.
2. Prove multi-pane or cut it to one pane? Recommendation: prove two panes first; four only if the product owner uses them.
3. Field-filter syntax: Mixxx-style `bpm:120-128` or a filter popover? Recommendation: both, the popover writing the same syntax into the box so agents and the UI share one grammar.

## 10. Sources

- rekordbox 7 Instruction Manual, rekordbox.com/en/download/#manual (Browsing and Track Filter chapters; page numbers unverified).
- Mixxx 2.5 manual, manual.mixxx.org/2.5/en/chapters/library.
- Serato DJ Pro manual, support.serato.com.
- Traktor Pro 4 manual, native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/Traktor-Pro-4-Manual-English-170724.pdf.
- Repo: PARITY-TODO.md; .planning/REQUIREMENTS.md (LIBM, LIBMX, LIBUX, LIBWS, LIBTREE); an internal file.
