# Smart playlists and bulk library operations (PRD)

Status: Partial as of Tue 27 Oct 2026, re-checked against the code. The inventory's "Planned and missing" and the Mon 31 Aug 2026 gap list are stale: smart lists, the Missing Tracks folder and five of the six bulk operations now ship in a bounded form (section 3). Area map: an internal file (reconcile, availability); no smart-list map yet. Code: apps/smartlists/, apps/shared/smartlists/, apps/webui/server/routes/{smartlists,bulk_edit,find_replace,mytag,relocate,ingest,reconcile}.py, apps/reconcile/.
Requirements: SMART-01..06, LIBM-62, LIBM-63, LIBM-66, LIBM-68, LIBM-127..129, LIBM-136, FWATCH-01, FWATCH-02, RECON-01..06; proposed: PRD-SMART-01..10, not yet allocated.

## 1. Problem and user

A DJ with thousands of tracks prepares sets by filtering, not scrolling: "128 to 132 BPM, 8A or 9A, rated 4 or more, not played this month". They also maintain the library in bulk: fix a misspelled genre on 300 tracks, tag a crate, pull in a download folder, repoint tracks after moving a drive. The user is that DJ, mid-prep, who needs these operations to be fast, reversible and honest about what they touched.

## 2. What the field ships

- rekordbox: intelligent playlists, My Tag, and relocation of missing files (rekordbox feature overview; My Tag and relocate per the rekordbox operating instructions, not re-checked this pass).
- Serato: smart crates (capability index, Serato row).
- VirtualDJ: Smart Folders (VirtualDJ features).
- Engine DJ: Smartlists (Engine DJ Desktop page).
- Mixxx: crates and Auto DJ sources (Mixxx manual).

Rule-driven lists that update live are table stakes; bulk tag editing is common across the library tools (Lexicon FAQ).

## 3. What Open DJ has today

- Smart-list rules (SMART-01): fields genre, bpm, key, rating, energy, custom_tags, color_tag, added_date, last_played, paired_with, plus own-analysis loudness_lufs, key_change_count and tempo_change_count (apps/shared/smartlists/schema.py:18-36). Numeric operators `=, !=, <, <=, >, >=, between, missing`; string operators `=, !=, contains, in, missing` (schema.py:39-40); `and`, `or`, `not` nesting to depth 32 (schema.py:60,162). The evaluator compiles rules to parameterized SQL (apps/smartlists/evaluator.py:1-19).
- Routes for list, create, read, update, delete and tracks (apps/webui/server/routes/smartlists.py:281-459), a CLI (apps/smartlists/cli/{create,list,update,delete}.py), a rule editor UI (SMART-04, Fri 11 Sep 2026), smart lists in the playlist tree (apps/webui/frontend/src/lib/components/rb/browser/tree-smartlists.svelte.ts), rename, soft delete, duplicate and live counts (ADR-0035), and Autolists by genre, rating and BPM (SMART-05, SMART-06). Materialization to rekordbox and djay (SMART-02) inherits the write-back gate (library-import-and-migration.md).
- The six bulk operations named Mon 31 Aug 2026:
  1. Bulk edit: `PATCH /api/v1/bulk-edit` (bulk_edit.py:69) sets rating, notes, genre, comments and tag add or remove across a selection, all or nothing on per-row etags, capped at 100 tracks (`_MAX_STABLE_IDS`, bulk_edit.py). LIBM-62, LIBM-63.
  2. Find and replace: preview then apply (find_replace.py:180,209), literal or regex, over notes, genre and comments only (find_replace.py:40). LIBM-66.
  3. My Tag editor: list, assign, rename with merge consent, delete (mytag.py:126-218), plus a Taglists tab. LIBM-68, LIBM-127.
  4. Library refresh: `POST /api/v1/ingest/refresh` (ingest.py:570) drives the analysis, stems and vocals pipeline over on-disk tracks, not a re-import (an internal file note on `library-refresh-button`). A folder rescan scheduler runs separately (LIBM-128).
  5. Watch-folder auto-import: shipped Fri 9 Oct 2026 (FWATCH-01, FWATCH-02, closing LIBM-129). The ledger node `watch-incoming-auto-import` still reads `missing` (an internal file:987), which is stale.
  6. Relocate: per-track candidates and apply (relocate.py:335,538), with a rekordbox-not-running check and a live-database backup. Bulk relink is CLI only (`python -m apps.reconcile relink|relink-undo`).
- Missing Tracks folder: a tree row with the count from `GET /reconcile/summary` (MissingTracksFolder contract, mounted in PlaylistTree.svelte) opening a page that loads 200 rows at a time (LIBM-136). The ledger node is still `building` (an internal file:879), also stale.
- Edits land in state.db through `StateBackend.update_track`. This review found no HTTP route that writes file tags, and this review found no undo or a reversal log on bulk edit, find and replace or My Tag (grep of those three route files for undo, revert and reversal returned nothing).

## 4. The gap and why it matters

1. Bounded bulk. A 100-track cap and four editable fields make "fix 300 genres" three manual passes and "fix artist spelling" impossible.
2. No undo. An atomic batch is safe against races, not against the user's own mistake.
3. Narrow rule fields. No artist, title, album, label, year, comment, play count, file type or bitrate, so common prep filters cannot be expressed.
4. Relink at scale needs a terminal.
5. The ledger contradicts the code three times, so agents planning from it will rebuild shipped work.

## 5. Requirements

1. PRD-SMART-01: Rule fields add artist, title, album, label, year, comment, play count, date played, file type and bitrate, each with the operators of its type.
2. PRD-SMART-02: A rule may carry an order and a track limit.
3. PRD-SMART-03: A smart list re-evaluates live on tag edit, import and analysis completion (SMART-03), and its count matches its evaluated membership.
4. PRD-SMART-04: Bulk edit and find and replace cover every editable text and numeric field, apply to any selection size in one atomic transaction, and report rows changed, rows skipped and why.
5. PRD-SMART-05: Every bulk operation writes an undo journal; one action restores every touched row to its prior etag.
6. PRD-SMART-06: Bulk relink, relink undo and ambiguous review are on the Missing Tracks page; `awaiting-volume` rows are never offered a relink.
7. PRD-SMART-07: Library refresh is split into named actions: rescan folders, re-import a vendor source, re-run analysis.
8. PRD-SMART-08: The ledger nodes for watch-folder import, Missing Tracks and the rule editor are reconciled with the code.
9. PRD-SMART-09 (agent-native parity): every smart-list and bulk action in the UI has an HTTP route (true today for the shipped ones) and the context-menu registry maps each to it; undo and bulk relink ship with routes, not UI first.
10. PRD-SMART-10 (fail fast): a refused batch names the first offending row and changes nothing; an operation that cannot run (no music roots, rekordbox running) says so instead of returning an empty result.

## 6. Non-goals

- Writing smart-list rules into rekordbox's intelligent-playlist format; materialization writes static members only.
- Automatic genre or tag rewriting without a preview.
- Moving or renaming audio files on disk.

## 7. Quality signal

Hygiene, mimicked from rekordbox's intelligent playlists as the named reference. Proxies:

- Result agreement: for a fixed set of rules expressible in both, the Open DJ result set equals rekordbox's on the same library, reported as matched, missing and extra against the `present` denominator.
- Live evaluation latency at 10k tracks, p95, measured on the target host (threshold to be set from the first measurement, then ratcheted).
- Bulk correctness: zero partial applies, and undo restores every row's prior etag.

Veto conditions: any partial batch; any undo that leaves a row changed; a smart-list count that disagrees with its members; a relink of an `awaiting-volume` row.

## 8. Dependencies and sequencing

1. Undo journal (PRD-SMART-05) before the bulk cap is raised.
2. Field expansion, which needs the track model to carry artist, album, label and play history as editable fields.
3. Bulk relink UI over the existing CLI, shared with library-import-and-migration.md.
4. Materialization to vendors after write-back consent lands.

## 9. Open decisions

1. The bulk cap. Options: keep 100, or allow any selection in one transaction. Recommendation: any size, once the undo journal exists.
2. Whether edits also write file tags. Options: state.db only, or opt-in tag writes. Recommendation: opt-in and off by default, because the tag writers live in the GPL `[tags]` extra that shipped builds omit (PARITY-TODO.md, LIBMX-15 note).
3. Which rule fields first. Recommendation: artist, title, label, year and play count, because they cover the common prep filters.

## 10. Sources

- Code and docs: apps/shared/smartlists/schema.py; apps/smartlists/evaluator.py; apps/smartlists/cli/; apps/webui/server/routes/smartlists.py, bulk_edit.py, find_replace.py, mytag.py, relocate.py, ingest.py, reconcile.py; apps/webui/frontend/src/lib/components/rb/browser/; an internal decision record; an internal file; PARITY-TODO.md; .planning/REQUIREMENTS.md; an internal file.
- rekordbox feature overview: https://rekordbox.com/en/feature/overview/
- VirtualDJ features: https://virtualdj.com/products/virtualdj/features.html
- Engine DJ Desktop: https://enginedj.com/software/enginedj-desktop
- Mixxx 2.5 manual: https://manual.mixxx.org/
- Lexicon FAQ: https://www.lexicondj.com/faq
