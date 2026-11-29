# Library import and migration (PRD)

Status: Partial as of Tue 27 Oct 2026. Area map: an internal file. Code: apps/open_dj/, apps/adapters/, apps/shared/state/ingest/, apps/smartlists/playlist_writeback.py, apps/sync/usb/, apps/reconcile/.
Requirements: OPEN-01, OPEN-02, OPEN-03, DJIMPORT-01..05, SYNC-01..06, SYNC-ONEWAY-01..04, RECON-01..06, CAT-02, CAT-06, USBPLAY-01..15, LIBM-09, LIBM-41, LIBM-52, INSTALL-13; proposed: PRD-IMPORT-01..10, not yet allocated.

## 1. Problem and user

A working DJ's library holds years of judgment: corrected grids, cues, ratings, keys and playlist order. Switching tools is expensive because every migration silently destroys some of it (docs/architecture/open-dj.md, "The problem it exists to solve"). The user is a DJ with an existing rekordbox, Serato, Traktor or djay library who wants to try Open DJ without losing that work, then keep playing out of a vendor ecosystem (USB sticks, a second app) while Open DJ becomes the source of truth.

## 2. What the field ships

- rekordbox 7 imports XML, exports to USB for Pioneer and AlphaTheta hardware, and syncs through its cloud library (rekordbox feature overview).
- Engine DJ Desktop imports rekordbox, Serato, Traktor and Apple Music libraries and syncs to Engine devices (Engine DJ Desktop page).
- VirtualDJ ships a CDJ export (VirtualDJ feature set).
- Lexicon converts libraries between rekordbox, Serato, Traktor, VirtualDJ and Engine DJ, moving metadata and cue data, not audio (Lexicon FAQ).

None of these publish a per-field loss declaration. A migration either works or it quietly drops data.

## 3. What Open DJ has today

- Four adapters in two families. rekordbox and djay are export-only modules with `import_supported=False` (apps/open_dj/registry.py:57-72); Serato and Traktor are class adapters with `import_supported=True` (registry.py:75-89). The rekordbox read path ingests a static decrypted copy, `data/master.plain.db`, through apps/shared/state/ingest/rekordbox.py.
- Serato and Traktor libraries import into the Open DJ library with `python -m apps.adapters.library_import serato|traktor`, dry-run unless `--write`, filling empty fields without fighting existing ones (DJIMPORT-01..04). djay, rekordbox XML, Engine DJ, VirtualDJ, Mixxx and Apple Music import, and a wizard that offers every detected app, are open (DJIMPORT-05).
- The open-dj format exists only at v0.2 (open-dj/spec/v0.2, open-dj/schema/v0.2). The document corpus has 10 cases (open-dj/conformance/corpus-0.2); adapter conformance has 15 fixtures whose test fails on an undeclared loss (docs/architecture/open-dj.md, "Conformance"). None of the 1.0 freeze gates is met, and the rekordbox and djay adapters are skipped by that harness (same doc, "Current state, honestly").
- Native playlist write-back is built but not shipped. Routes for capabilities, targets, plan, apply and rollback exist (apps/webui/server/routes/playlist_writeback.py:143-213) over a rekordbox and djay service (apps/smartlists/playlist_writeback.py:25-27), with a UI at `/playlist/[id]/writeback`. rekordbox apply refuses unless `MDT_REKORDBOX_WRITEBACK_ENABLED` is on (apps/shared/rekordbox_writeback.py:127-133), and the installed app actively unsets that variable (INSTALL-13). Serato and Traktor write-back is reachable only through the CLI `open-dj import --live` (an internal file, node `serato-traktor-writeback`, status partial, `verified: null`).
- USB export writes only the OneLibrary overlay `PIONEER/rekordbox/exportLibrary.db`, not a classic `export.pdb`, ANLZ or audio export, and its own verifier rejects overlay-only output as a gig stick (apps/sync/usb/pioneer/export_workflow.py:1-10). Apply is behind the same rekordbox gate (apps/webui/server/routes/usb_export.py:167). CAT-06 records hardware testing as deferred, and the rail glyph is inert (PARITY-TODO.md, "Icon-rail USB export"). Reading a stick (USBPLAY-01..15) is a separate, mostly shipped path.
- Missing tracks: the tree shows a Missing Tracks row whose count is `total_broken` from `GET /reconcile/summary` (apps/webui/frontend/src/lib/components/rb/browser/MissingTracksFolder.tsx, mounted in PlaylistTree.svelte; apps/webui/server/routes/reconcile.py:407,489). Per-track relocate exists (apps/webui/server/routes/relocate.py:335,538). Bulk relink, undo and review are CLI only (`python -m apps.reconcile relink|relink-undo|relink-review`, apps/reconcile/__main__.py).
- Availability uses seven buckets that must sum to the row total (an internal file). The latest recorded snapshot, Tue 28 Jul 2026, was 1186 `present` of 8355 rows; that figure moves within minutes and must be re-measured, never quoted.

## 4. The gap and why it matters

1. Write-back cannot reach a user. Code, tests and rails exist, but the shipped build forbids the write, so a DJ cannot send a crate back to rekordbox or djay before a gig. This is the largest switching-cost gap.
2. Import covers two of the six apps a switcher arrives from. A rekordbox user can only come in through the decrypted database path, which needs our own tooling.
3. USB export is not a stick a CDJ can boot, and nothing proves it on a device.
4. Relink at scale needs a terminal.
5. open-dj is unfrozen, so no third party can adopt it with confidence.

## 5. Requirements

1. PRD-IMPORT-01: Every import, from any vendor, reports each field as carried, transformed or dropped-as-declared, per track, with counts against the `present` denominator. An undeclared loss fails the adapter conformance suite.
2. PRD-IMPORT-02: The setup wizard offers every app it detects and imports djay, rekordbox XML, Engine DJ, VirtualDJ, Mixxx and Apple Music libraries the way DJIMPORT-01 imports Serato (extends DJIMPORT-05).
3. PRD-IMPORT-03: Playlist write-back to rekordbox and djay is reachable in the installed app through an explicit per-write consent that runs every SYNC-ONEWAY rail (backup, process check, typed confirm, readback, rollback). It is never enabled by an environment variable in a shipped build.
4. PRD-IMPORT-04: Write-back is accepted only after a readback in the real vendor app on a scratch library shows the same members in the same order.
5. PRD-IMPORT-05: Serato and Traktor write-back get the same plan, apply and rollback HTTP surface the rekordbox path has.
6. PRD-IMPORT-06: The product never labels a USB export as device-ready until per-model device evidence is recorded; until then the control states which output it writes and which devices read it.
7. PRD-IMPORT-07: Bulk relink, relink undo and ambiguous-candidate review are reachable from the Missing Tracks page, with the reversal log the CLI already keeps. `awaiting-volume` rows are never offered a relink.
8. PRD-IMPORT-08 (agent-native parity): every import, write-back, export and relink action in the UI has a typed HTTP route, and every CLI-only action gains one; the agent MCP refuses write-back apply as it does today (AGENT-11) until PRD-IMPORT-03 consent exists.
9. PRD-IMPORT-09 (fail fast): an unavailable action renders disabled with its reason, never as a silent no-op. Relocate candidate search with no configured music roots returns a named error instead of the empty list it returns today (apps/webui/server/routes/relocate.py docstring, "Returns an EMPTY list").
10. PRD-IMPORT-10: open-dj reaches 1.0 by meeting its own four freeze gates, and the spec's canonical example validates against its schema.

## 6. Non-goals

- Copying or moving audio files during import.
- Live two-way sync with a running vendor app; writes happen with the vendor app closed.
- Reverse engineering a vendor's cloud sync.
- Writing the encrypted rekordbox database outside the gated surfaces in `WRITE_SURFACES`.

## 7. Quality signal

Hygiene, mimicked from a named reference: the vendor's own readback. Proxies:

- Undeclared-loss count per adapter fixture: must be 0.
- Field-carry rate per vendor on a named sample, reported against `present` with a timestamp.
- Write-back readback agreement: 100 percent of members, in order, on the scratch library.

Veto conditions: any undeclared loss; any write without a backup and a working rollback; any relink of an `awaiting-volume` row; any coverage figure quoted without its denominator; a USB export described as device-ready without device evidence. No taste calibration is needed.

## 8. Dependencies and sequencing

1. Write-back consent and acceptance (PRD-IMPORT-03, 04), which also unblocks smart-list materialization (smart-playlists-and-bulk-ops.md).
2. DJIMPORT-05 importers, rekordbox XML and djay first.
3. Relink UI over the existing CLI.
4. USB export, gated on device access.
5. open-dj 1.0, once a second implementation exists.

CloudSync (cloudsync.md) depends on stable track identity from import.

## 9. Open decisions

1. How write-back is enabled in the shipped app. Options: keep it dev-only, or add per-write consent. Recommendation: per-write consent with all rails on, after acceptance on a scratch library.
2. Which USB export target to finish first. Options: the classic `export.pdb` path, or the OneLibrary overlay, which only newer devices read (CAT-06 lists the overlay models). Recommendation: build no export UI until one real device has booted a stick, then finish whichever path that device reads.
3. The importer order for DJIMPORT-05. Recommendation: rekordbox XML, then djay, because both already have readers in the repo (apps/shared/djay_db.py) and they cover the most switchers.

## 10. Sources

- Code and docs: apps/open_dj/registry.py; apps/smartlists/playlist_writeback.py; apps/shared/rekordbox_writeback.py; apps/webui/server/routes/playlist_writeback.py, usb_export.py, reconcile.py, relocate.py; apps/sync/usb/pioneer/export_workflow.py; docs/architecture/open-dj.md; an internal file; an internal file; an internal file; PARITY-TODO.md; .planning/REQUIREMENTS.md (DJIMPORT, SYNC-ONEWAY, CAT-06, INSTALL-13, USBPLAY).
- rekordbox feature overview: https://rekordbox.com/en/feature/overview/
- Engine DJ Desktop: https://enginedj.com/software/enginedj-desktop
- VirtualDJ features: https://virtualdj.com/products/virtualdj/features.html
- Lexicon FAQ: https://www.lexicondj.com/faq
