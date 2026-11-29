# Streaming catalogs (PRD)

Status: Out of scope for playback (ToS and DRM), Partial for cataloging, as of Tue 27 Oct 2026. Area map: an internal file (availability buckets); no streaming map yet. Code: apps/spotify/, apps/streaming_transfer/, apps/shared/platform_paths.py, apps/webui/server/routes/spotify.py, apps/webui/frontend/src/lib/components/rb/browser/IconRail.svelte.
Requirements: CAT-01, CAT-07, META-05, UX-RAIL-01, the Out of Scope row "DRM-protected streaming playback" (.planning/REQUIREMENTS.md proposed: PRD-STREAM-01..08, not yet allocated.

## 1. Problem and user

Many DJs now keep part of their crate in a streaming service. They want those playlists visible next to their local library, they want to know which tracks they already own as files, and they want a list of what to buy. The user is a DJ who arrives with Spotify, TIDAL or SoundCloud playlists and opens Open DJ expecting to play them. Open DJ will not play them. This PRD exists so the product says that plainly, at the moment the DJ meets the limit, instead of showing a dead control.

## 2. What the field ships

- Spotify Premium integrates with desktop DJ software from rekordbox, Serato and djay, announced Wed 24 Sep 2025, in 51 markets, through a commercial arrangement with those vendors (Spotify newsroom).
- rekordbox lists Apple Music, Beatport, SoundCloud, TIDAL and Spotify, with support varying by platform, country and plan; streamed tracks cannot be recorded (rekordbox plans page and streaming FAQ).
- djay Pro names Apple Music, TIDAL, SoundCloud and Beatport among its services (djay Pro for Mac page).
- Mixxx ships no proprietary catalog (capability index, Mixxx row).

The field's streaming playback is partner-licensed and plan-dependent. No reference product plays a service's catalog without that service's agreement.

## 3. What Open DJ has today

- Spotify playlist import (CAT-01): OAuth Authorization Code with PKCE on the user's own account; matched tracks land in `playlists` with `vendor="spotify"`, unmatched tracks land in `pending_tracks` and an acquisition queue (apps/spotify/__init__.py:1-10). A pending-tracks route exists (apps/webui/server/routes/spotify.py:142).
- Cross-service transfer, Spotify to SoundCloud, through official APIs with per-match confidence and separate matched, unmatched and ungradable buckets (META-05; apps/streaming_transfer/; an internal file).
- A recorded TIDAL non-integration decision: no TIDAL source, target, scraper or undocumented endpoint ships, because production use needs TIDAL's written approval (an internal file:78-87, citing TIDAL Developer Terms v3.0 of Mon 6 May 2024).
- Streaming rows are classified, not hidden: the `streaming` availability bucket held 387 rows on Tue 28 Jul 2026 (tidal 295, spotify 86, soundcloud 6; an internal file), rows carry `is_streaming` and a cloud glyph, and deck load answers an explicit 404 for a streaming URI (PARITY-TODO.md, deck-load row).
- The rail's Spotify glyph is a working source button and the browser renders imported Spotify playlists (IconRail.svelte:57-61; an internal file node `streaming-rail`, status partial, no test covers it). UX-RAIL-01 removed the Beatport and other decorative glyphs that had no feature behind them.
- Available-offline and download states are partial (CAT-07).
- The playback line is explicit in requirements: "Cataloging Spotify/TIDAL URIs yes; playback no (ToS + DRM)" (.planning/REQUIREMENTS.md

## 4. The gap and why it matters

1. The line lives in a requirements file, not in the product. A streaming row's refusal is a 404 at load time; this review did not confirm what the DJ sees at that moment, and nothing on the row says "cataloged only" before they try.
2. Only Spotify imports. TIDAL is blocked by decision, and SoundCloud, Beatport and Apple Music have no import.
3. Matching is per import. Rematch after a purchase is an explicit CLI re-run with no file watching (apps/spotify/rematch.py:1-10, CAT-01b; callers only in apps/spotify/__main__.py and acquisition.py), so a bought track stays "pending" until someone runs it.
4. The streaming source is untested.

## 5. Requirements

1. PRD-STREAM-01: Every streaming row states its provider and "cataloged, not playable in Open DJ" on the row, before any load attempt, with a hover `title` giving the reason (terms and DRM).
2. PRD-STREAM-02: A deck load of a streaming row is refused with a named code and a message that offers the local match when one exists.
3. PRD-STREAM-03: The streaming source lists imported playlists per provider with matched, pending and ungradable counts, each with its denominator.
4. PRD-STREAM-04: When a pending track gains a local match (import, watch folder, relink), it moves to matched without user action, and the move carries its confidence.
5. PRD-STREAM-05: The acquisition queue exports as a list with store links; it never downloads audio from a streaming service.
6. PRD-STREAM-06: No code path fetches, decodes or caches streaming audio, and none uses an undocumented or terms-breaking API. A test proves the deck refuses a streaming URI.
7. PRD-STREAM-07 (agent-native parity): import, rematch, pending list, acquisition export and transfer each have a typed HTTP route or CLI; the playlist-menu Spotify import gains the endpoint PARITY-TODO.md lists as missing.
8. PRD-STREAM-08 (fail fast): no inert play, sync or stream control appears for a streaming row; where a control cannot work it is absent or names the line. Streaming rows never count toward playable totals.

## 6. Non-goals

- Streaming playback, offline caching of streaming audio, or recording a streamed track.
- Any partnership-only API used without that partnership.
- Bypassing DRM in any form.
- A TIDAL integration while the written-approval condition stands.

## 7. Quality signal

Hygiene, mimicked from a named reference: META-05's confidence contract, applied to streaming-to-local matching. Proxies:

- Match precision on a hand-labeled sample of the maintainer's imported playlists: matched pairs that are the same recording, divided by matched pairs, with the sample size named.
- Pending-to-matched latency after a local file arrives.
- Disclosure coverage: the share of streaming rows that show the line before a load attempt; must be 100 percent.

Veto conditions: any streaming audio byte fetched; any matched figure quoted without its unmatched bucket; a streaming row counted as playable; a play control on a streaming row that does nothing.

## 8. Dependencies and sequencing

1. Row disclosure and the named refusal (PRD-STREAM-01, 02), which are small and close the visible gap.
2. Counts and tests on the streaming source.
3. Automatic rematch, which depends on the watch folder (FWATCH-01) and relink (library-import-and-migration.md).
4. Further providers only through official, terms-compliant APIs.

## 9. Open decisions

1. Whether to pursue a partner playback agreement with any service. Recommendation: no for v1.x; revisit only if a service publishes a DJ-software program open to independent apps, because the current integrations are vendor agreements (Spotify newsroom).
2. Where streaming rows appear. Options: mixed into All Tracks, or only under their source. Recommendation: under their source by default, with an All Tracks toggle, so playable totals stay honest at a glance.
3. Whether the acquisition queue links to stores. Recommendation: yes, plain links only, with no affiliate tracking unless decided separately.

## 10. Sources

- Code and docs: apps/spotify/__init__.py; apps/webui/server/routes/spotify.py; apps/streaming_transfer/; an internal file; an internal file; apps/webui/frontend/src/lib/components/rb/browser/IconRail.svelte; PARITY-TODO.md; an internal file; .planning/REQUIREMENTS.md (CAT-01, CAT-07, META-05, UX-RAIL-01, Out of Scope table).
- Spotify newsroom, DJ software integration: https://newsroom.spotify.com/tag/dj-software-integration
- rekordbox plans and pricing: https://rekordbox.com/en/plan/
- rekordbox streaming FAQ: https://rekordbox.com/en/support/faq/streaming-mobile/
- djay Pro for Mac: https://www.algoriddim.com/djay-pro-mac
- TIDAL Developer Terms: https://developer.tidal.com/documentation/guidelines/guidelines-developer-terms
- Mixxx 2.5 manual: https://manual.mixxx.org/
