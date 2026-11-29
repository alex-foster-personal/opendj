# Recording and broadcast (PRD)

Status: Partial for recording, Missing for broadcast, as of Tue 27 Oct 2026. Area map:
an internal file. Code: apps/sets, apps/webui/frontend/src/lib/sets,
apps/webui/frontend/src/lib/components/rb/browser/PerformanceRecorderRail.svelte.
Requirements: SET-01, SET-02, SET-03, SET-06a, SET-08, SET-09, SET-10, SET-11; open: SET-12
(packaged verify pending); v2: SET-06, SET-07; proposed: PRD-REC-01 to PRD-REC-08, not yet
allocated.

Correction to the brief and the inventory row. Both say the `apps/sets` router is cold and never
mounted. That was true on Mon 31 Aug 2026 and is no
longer: `apps/webui/server/app_wiring.py` mounts the same sets router at `/api/sets` and
`/api/v1/sets`, and
`PARITY-TODO.md` marks the REC surface shipped (issue #751). Recording is Partial, not Missing.

## 1. Problem and user

A DJ wants the set they just played as a file they can listen back to, share or post, and a
tracklist with timestamps. Some want to stream the set live. The agent wants to start and stop a
recording around a planned set and read the timeline afterwards.

## 2. What the field ships

- Mixxx 2.5 records the mix as lossless WAV by default from a record button or the Recordings
  view, with other formats in Preferences, and broadcasts live to Shoutcast 1, Icecast 1 and
  Icecast 2 in MP3 or Ogg Vorbis (Mixxx manual, Recording Your Mix; Live Broadcasting).
- VirtualDJ's Broadcast settings offer four ways to stream, including Icecast (Ogg) and
  Shoutcast (MP3) servers and a podcast saved to VirtualDJ's servers (VirtualDJ manual,
  Broadcast).
- rekordbox 7 records the mix (capability index; plan and hardware gates apply); this review found no
  native live-streaming feature in rekordbox's public material.
- Serato DJ Pro records mixes; its support material describes live streaming through a virtual
  audio device rather than a built-in encoder (Serato support).

## 3. What Open DJ has today

- **Routes.** `apps/sets/api.py` is mounted at `/api/sets` and `/api/v1/sets` from
  `app_wiring.py` (legacy plus one-release alias per PRD-REC-02): recorder status and devices,
  start, stop and recover, deck observations, session list, timeline, transitions with labels,
  segment audio, share and SoundCloud export. Matching paths for both prefixes are in
  `apps/webui/openapi.json`.
  The composed facade delegates recorder implementation to `apps/sets/api_recorder.py`
  and encoder/RTMP implementation to `apps/sets/api_stream.py`.
- **REC on the rail.** `PerformanceRecorderRail.svelte` queries `GET /api/sets/recorder`, picks an
  input by name and remembers it (SET-10), and stops only a session it owns; an external owner is
  surfaced and never stopped implicitly (`PARITY-TODO.md`).
- **No ffmpeg needed.** The bundled Rust engine records the input as rolling WAV segments
  (`apps/sets/capture_odj_audio.py`, SET-11,
  an internal decision record).
- **Master mix with no driver.** `source: master` taps the page's master bus, pushed to the page
  over the AGENT-03 order bus so audio starts within one round trip (`apps/sets/master_tap.py`,
  `lib/sets/master-mix-capture.ts`, an internal decision record).
  SET-12 is built; its packaged-app verification is pending.
- **Timeline.** Open DJ's own decks are observed end to end (`apps/sets/sources/opendj_source.py`,
  `lib/sets/deck-observer-emitter.ts`, SET-09); transitions are classified (SET-02) and a set can
  be replayed for review (SET-03, `apps/sets/replay.py`).
- **Sharing.** A metadata-only share page (SET-08) and a paste-ready SoundCloud tracklist with
  timestamps that uploads no audio and shows a licensing reminder (`apps/sets/soundcloud_export.py`,
  SET-06a). Retention and watermarking live in `apps/sets/retention.py` and `watermark.py`.
- **Agent twin.** `python -m apps.sets rec start|status|stop|observations|list|timeline|recover|share get|share publish`
  calls the recorder routes and the SET-08 share routes (`apps/sets/rec_cli.py`). Installed `opendj rec recover` shares the same
  recovery operation (SET-12844): read status, refuse live or idle ownership, then POST only
  the reported recoverable session and PID. Ownership-change 409 responses fail without retry.
  `opendj [--json] [--lock PATH] rec remembered-input` and
  `python -m apps.sets rec remembered-input --base-url URL` read
  `GET /api/sets/recorder/remembered-input` from the running daemon. Both print
  the complete JSON, such as `{"remembered":{"kind":"device","name":"BlackHole 2ch"}}`.
  `{"remembered":null}` means no previous choice and exits zero. A remembered
  `none` or `master` choice keeps its kind and null name; an unreadable store's
  existing HTTP 500 detail is printed on stderr and exits nonzero.

## 4. The gap and why it matters

1. **No broadcast.** Nothing streams a live set to Icecast, Shoutcast or any service. SET-07 (a
   VirtualDJ cloud plugin) is v2 behind a research gate. Draft PR #6132 ships AirPlay speakers
   as a delayed main output and names a broadcast mode as not built.
2. **The shipped agent surface has partial REC parity.** `opendj rec recover` can recover a
   stale recorder, and `opendj api` permits read-only `/api/sets` queries, and `opendj rec remembered-input` reads the last REC input choice. Installed REC
   start, stop and export commands remain unavailable. An agent with no checkout cannot
   start a recording, so PRD-REC-02 remains incomplete.
3. **Master recording is unverified in the packaged app** (SET-12).
4. **Format choice.** Recording writes WAV segments; this review found no user-facing format or
   bitrate setting.

## 5. Requirements

1. PRD-REC-01: REC records the master mix in the installed app with no driver, verified on a
   packaged build by a null test against the master bus.
2. PRD-REC-02 (agent parity): start, stop, status, recover, list, timeline and export are on the
   shipped CLI and MCP server; either the recorder moves under `/api/v1/sets` with a redirect, or
   the CLI and MCP allow-list it explicitly.
3. PRD-REC-03 (fail fast): a recording that writes no audio bytes, or loses a segment, reports
   failure with the reason; REC never shows recording while nothing is written.
4. PRD-REC-04: the DJ chooses WAV or a compressed format at a stated bitrate before starting.
5. PRD-REC-05: a crash mid-set leaves recoverable segments and a timeline up to the last segment
   (extends the existing recover route).
6. PRD-REC-06: live broadcast to an Icecast 2 server (MP3 or Ogg) from the master bus, with a
   visible connection state and listener-facing metadata from the timeline.
7. PRD-REC-07: recording and broadcast never add work to the audio thread beyond the tap;
   perf-sensitive per an internal file.
8. PRD-REC-08: the licensing reminder shown before SoundCloud export is shown before any
   broadcast starts.

## 6. Non-goals

- Audio upload to SoundCloud or any host (SET-06, v2).
- Video recording or video streaming.
- A hosted Open DJ streaming service.
- Takeover playback of a published set.

## 7. Quality signal

- **Proxy (hygiene, mimicked from Mixxx's lossless WAV default):** the recorded file matches the
  master bus sample for sample over the recorded span (null test residual below -90 dBFS), its
  duration matches wall-clock session length within one segment, and the timeline's track
  boundaries sit within 50 ms of the observed deck events.
- **Broadcast:** stream uptime over a one-hour soak with zero reconnects on a stable network.
- **Veto conditions:** any gap or duplicate in the joined segments; a recording that reports
  success with zero audio; any audible xrun on the deck path attributable to the tap; broadcast
  starting without the licensing reminder.

## 8. Dependencies and sequencing

1. SET-12 packaged verification (PRD-REC-01).
2. PRD-REC-02, small and blocking agent use.
3. Format choice and crash recovery.
4. Broadcast after a written rights position (section 9).

## 9. Open decisions

1. **Build Icecast broadcast in v1.1?** Recommendation: yes, Icecast 2 only, after PRD-REC-01 and
   02; it is the open protocol Mixxx and VirtualDJ both support, and needs no vendor deal.
2. **Move the recorder under `/api/v1`?** **Closed (issue #11818):** the sets router is mounted at
   `/api/v1/sets` with `/api/sets` kept as a one-release alias so every agent surface shares one
   prefix rule.
3. **Rights position for public broadcast.** Recommendation: ship broadcast with the reminder and
   no hosted service, and leave any licensed-streaming deal to the SET-06 v2 thread.

## 10. Sources

- Code: `apps/sets/api.py`, `apps/sets/api_recorder.py`, `apps/sets/api_stream.py`,
  `apps/sets/capture_odj_audio.py`, `apps/sets/master_tap.py`,
  `apps/sets/rec_cli.py`, `apps/sets/soundcloud_export.py`, `apps/sets/replay.py`,
  `apps/webui/server/app_wiring.py:733`, `apps/opendj_cli/mcp_safety.py`,
  `apps/opendj_cli/catalog.py`, `apps/webui/frontend/src/lib/sets/`,
  `apps/webui/frontend/src/lib/components/rb/browser/PerformanceRecorderRail.svelte`.
- Docs: `PARITY-TODO.md`, an internal file,
  an internal file,
  an internal decision record,
  an internal decision record, `.planning/REQUIREMENTS.md`.
- PR state via `gh pr view`: #6132 open.
- Mixxx manual, Recording Your Mix: https://manual.mixxx.org/2.5/en/chapters/djing_with_mixxx
- Mixxx manual, Live Broadcasting: https://manual.mixxx.org/2.5/en/chapters/livebroadcasting
- VirtualDJ manual, Broadcast: https://virtualdj.com/manuals/virtualdj/settings/broadcast.html
- rekordbox 7.2.18 manual: https://cdn.rekordbox.com/files/20260807093645/rekordbox7.2.18_manual_EN.pdf
- Serato support, recording into Serato Studio:
  https://support.serato.com/hc/en-us/articles/4403301555343-How-do-I-record-from-Serato-DJ-Pro-into-Serato-Studio
