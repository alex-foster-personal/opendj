# CloudSync (PRD)

Status: Different by design as of Tue 27 Oct 2026; the paid hosted tier is built and not accepted. Area map: an internal file. Code: apps/sync_hub/, apps/cloud/, apps/entitlements/, apps/webui/server/routes/cloudsync*.py.
Requirements: CLOUDSYNC-01..10, CLOUDSYNC-11..13 (v2), CLOUDSYNC-14..36, CSSTATUS-01..10, FBSYNC-01..05, FBSYNC-16841, CSPAY-01..08, BILL-01 (in .planning/REQUIREMENTS.md), BILL-02..08 (defined only in an internal file REQUIREMENTS.md mentions some by id but does not define them), PRICE-01..06, FUND-01 (an internal file proposed: PRD-CLOUD-01..09, not yet allocated.

## 1. Problem and user

A DJ prepares on a home machine and plays from a laptop, and both must hold the same library: playlists, cues, grids, ratings and the audio itself. Losing an edit, resurrecting a deleted track, or arriving at a gig with a half-synced library are the failures that matter. The user is that DJ, then a second person who installs Open DJ and wants the same thing without running a server. CloudSync is also the first paid feature, so it must earn money without client-side DRM.

## 2. What the field ships

- rekordbox Cloud Library Sync syncs the library across devices through Dropbox or Google Drive, with CloudDirectPlay for playing cloud-held tracks on supported hardware; free plans carry a track cap and fuller use needs a paid plan or the Cloud Option (rekordbox Cloud Library Sync and CloudDirectPlay guides, rekordbox plans page; the sources differ by date).
- Engine DJ uses Dropbox for personal cloud sync and backup (capability index, Engine row).
- VirtualDJ offers CloudDrive (VirtualDJ features).
- Lexicon offers library management with cloud backup (Lexicon FAQ).

In each, the vendor's cloud or database is the truth and the user cannot inspect the merge.

## 3. What Open DJ has today

- Four mechanisms, not one (apps/cloud/README.md:3-22): a hub-and-spoke row protocol for library rows (apps/sync_hub/service.py), a content-addressed R2 asset store for files (apps/cloud/asset_store.py, keys `assets/<sha256[:2]>/<sha256>` in apps/cloud/r2_keys.py), Litestream WAL replication as a backup rail, and Syncthing for raw audio folders.
- The protocol: last-writer-wins on `(updated_at, origin_device_id)` with identity collapse and quarantine, a push fence, chunked pull, and a digest compare that settles in up to three rounds and never repairs silently (ADR-0004; apps/sync_hub/engine_apply.py; apps/sync_hub/client.py). Deletes stay deleted (CLOUDSYNC-29..32). 63 data classes decide what syncs (apps/sync_hub/data_classes.py). ADR-0004 rejected Turso, cr-sqlite, Litestream-as-merge and Postgres-as-primary; re-evaluating is CLOUDSYNC-11, v2.
- Provenance-first: open-dj values carry source and time (docs/architecture/open-dj.md, "The provenance model"), and believed state resolves a playback source as pinned local file, then hot cache, then presigned URL (ADR-0060; apps/cloud/hydration_core.py). A row marked unavailable with no local file is refused with `CLOUD_ASSET_UNAVAILABLE` rather than fetched from R2, which is accepted policy; the R2 audio object count was UNKNOWN when measured Mon 5 Oct 2026 (an internal file).
- Truthful status: one status object, inconclusive verdicts, transport failures named (CSSTATUS-01..10). Gig posture and a playing deck defer sync rounds (CLOUDSYNC-14).
- The `/cloudsync` page renders an `inert` chip for asset kinds no producer consumes yet: audio, stem bundles, ANLZ, vocal and lyrics caches (PARITY-TODO.md, "CloudSync (/cloudsync) parity backlog").
- The spoke on a second machine (an internal file, checked at `a2f0a470c4`, Wed 30 Sep 2026): each spoke runs a round 30 s after boot, then every 300 s, backing off to 3600 s on failure. The supported path gives each person their own hub (`hub_deploy provision-user`, CLOUDSYNC-24) and enrolls each machine with the CLI `python -m apps.sync_hub enroll --grant-file -`. There is no in-app enroll screen or HTTP route on the spoke, sign-in accepts only a loopback origin, and the default credential mode is OBSERVE, so a reachable new machine would merge into the hub owner's library; only network reachability keeps it out.
- Paid tier: self-hosted CloudSync is free forever and the hosted hub is the paid product (the private lane plan for cloudsync-paid-tier.md (not in the public mirror) section 1). Polar is the merchant of record, reconciled by pull with no webhook (ADR-NEW-polar-billing-cloudsync, Thu 15 Oct 2026). CSPAY-01 and CSPAY-03 are built but not accepted: no real subscription has been read and no checkout has run against Polar. The entitlement catalog ships empty until a runner can meter a feature (saas-spec section 6b).
- Open blockers named in how-it-works.md: a spoke stuck in `SyncDigestMismatch` (#4172, a v1 blocker), O(n^2) first-sync identity matching (#4397), a 10k-track first-sync regression (#2899), and no two-machine end-to-end suite (#3869).

## 4. The gap and why it matters

1. No self-serve onboarding. A second machine needs an operator, a CLI and a private-network rule, so nobody but the owner can use it, and the paid hosted tier has no buyer path.
2. OBSERVE as the default credential mode is safe only while hubs are unreachable to strangers; a default hub URL in a build would break that.
3. Large first syncs are slow, and a stuck digest mismatch can halt a spoke.
4. Hosted storage is unbuilt (`cloudsync.hosted_assets`), and every machine holds root R2 credentials today (the private lane plan for cloudsync-paid-tier.md (not in the public mirror) section 2).

## 5. Requirements

1. PRD-CLOUD-01: A new user enrolls a second machine from the app, with no CLI and no network-admin step, through an HTTP route the UI calls.
2. PRD-CLOUD-02: A hub that accepts enrollment from outside loopback runs in ENFORCE mode; a build that names a default hub refuses to start that hub in OBSERVE.
3. PRD-CLOUD-03: Two spokes converge: after a sync, both digests match the hub for every sync-eligible row, or the status names the rows that do not.
4. PRD-CLOUD-04: A first sync of a 10k-track library completes within a stated time budget, measured on the target hardware and ratcheted.
5. PRD-CLOUD-05: Every asset kind on `/cloudsync` either has a producer and consumer of its policy or keeps its `inert` chip with the PARITY-TODO reason.
6. PRD-CLOUD-06: Hosted storage uses per-tenant presigned access from the hub; no spoke holds root bucket credentials.
7. PRD-CLOUD-07: The hosted hub refuses work for a plan that is not active, and the account panel shows plan state read from Polar, never a guessed state.
8. PRD-CLOUD-08 (agent-native parity): enroll, revoke, policy edits, force sync, freeze and status are each reachable by HTTP and CLI as well as UI.
9. PRD-CLOUD-09 (fail fast): no silent repair, no silent fallback to R2 for an unavailable row, and no "synced" state without a digest match.

## 6. Non-goals

- Real-time collaborative editing between two people on one library.
- Gating the self-hosted hub; its operator holds the source (the private lane plan for cloudsync-paid-tier.md (not in the public mirror) section 1).
- Client-side license checks of any kind.
- Replacing the protocol in v1 (CLOUDSYNC-11 is v2).

## 7. Quality signal

Hygiene, mimicked from a named reference: the protocol's own digest, and the rekordbox Cloud Library Sync expectation that the second device shows the same library. Proxies:

- Convergence rate: sync-eligible rows whose digest matches across hub and both spokes, divided by sync-eligible rows; must be 100 percent, or the run is reported inconclusive with the rows named.
- First-sync and no-op sync wall time at 10k tracks.
- Lost-edit count from the two-machine suite (#3869): must be 0.

Veto conditions: any lost edit; a deleted track coming back; one owner's rows reaching another owner; a spoke halted in a digest mismatch with no named recovery; a paid gate decided on the client.

## 8. Dependencies and sequencing

1. #4172 and #4397, then the two-machine suite (#3869).
2. ENFORCE by default and in-app enroll (PRD-CLOUD-01, 02).
3. Polar acceptance against a real subscription (CSPAY-01, 03).
4. Hosted storage with per-tenant presign (PRD-CLOUD-06).
Stable track identity from import (library-import-and-migration.md) feeds the identity collapse.

## 9. Open decisions

1. Hosted storage versus bring-your-own bucket (saas-spec open question 2, paid-tier decision 1). Recommendation: both, split as the paid-tier spec draws it: BYO bucket stays free with the self-hosted hub, and hosted storage is the paid metered product, because only a server we run enforces itself.
2. The "ultra features" tip: a suggested donation or a required sale (saas-spec question 6, PRICE-05). Recommendation: suggested and never gating, so it stays a donation and every perk stays passive (FUND-03); anything that must be paid for goes through the plan. Not legal or tax advice; confirm with an accountant.
3. Pricing and the free allowance for the hosted hub (paid-tier decision 2). Recommendation: prepaid credits debited at measured cost plus a stated margin (PRICE-03), with a free starting grant, and no price published until two months of measured hub cost exist.

## 10. Sources

- Code and docs: apps/cloud/README.md; apps/sync_hub/service.py, client.py, engine_apply.py, data_classes.py; apps/cloud/hydration_core.py, r2_keys.py; apps/entitlements/; an internal file; an internal file; an internal file; an internal file; an internal decision record, ADR-0060-cloudsync-believed-state.md, ADR-NEW-polar-billing-cloudsync.md; an internal file the private lane plan for cloudsync-paid-tier.md (not in the public mirror) PARITY-TODO.md; .planning/REQUIREMENTS.md.
- rekordbox Cloud Library Sync: https://rekordbox.com/en/feature/cloud/
- rekordbox CloudDirectPlay guide: https://cdn.rekordbox.com/files/20250313121558/rekordbox7.1.0_CloudDirectPlay_EN.pdf
- rekordbox plans and pricing: https://rekordbox.com/en/plan/
- Engine DJ Desktop: https://enginedj.com/software/enginedj-desktop
- VirtualDJ features: https://virtualdj.com/products/virtualdj/features.html
- Lexicon FAQ: https://www.lexicondj.com/faq
