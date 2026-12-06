# Montage recorder

Records the short feature clips behind the start menu montage, headless, from a scenes file. No
model drives the app: every scene is a scripted list of steps, and every take is checked for the
change it is meant to show.

Takes, previews and the picks file stay outside the repo. The cut montage itself is committed in
`apps/webui/frontend/static/start-menu-montage/` (`montage.mp4`, `montage.webm`, `SHA256SUMS`,
`CREDITS.md`): it is recorded on a library of Creative Commons tracks only, so it can ship in every
build and in the public snapshot. Never record it on a personal library: commercial artwork, lyric
lines and playlist names would ship with the app. `scripts/check_start_menu_montage.py` fails any
build whose montage differs from `SHA256SUMS`.

## Files

| File | What it is |
|---|---|
| `scenes.json` | One entry per scene: `seed` notes, `steps`, `crop`, `expect`, `forbid`, optional `requires` or `blocked`. |
| `record.mjs` | Runs scenes in one or both skins, writes `take.mp4`, stills and `report.json`. |
| `rig.mjs` | Browser, visible cursor, screencast capture, geometry, value reads. |
| `seed.py` | Creates the three montage playlists on a recording engine and writes the picks file. |
| `sheets.py` | Contact sheet and a small 960 px preview per take, plus one JSON line per take for the visual check. |
| `table.py` | Markdown table of every scene and skin: rig result, visual result, blocker. |
| `publish_bundle.py` | Cards JSON plus the verified small previews, for whoever publishes the scene page. |
| `offload.sh` | Moves verified full-size takes to `MONTAGE_OFFLOAD_HOST` and keeps the previews. |
| `run_batch.sh` | Reads the main display size and records the given scenes. |
| `build_montage.py` | Joins the kept windows of the takes (`cut.json`) into `montage.mp4` and `montage.webm`, loop crossfade baked in. |
| `cut.json` | The cut: scene, start, end and crop of each clip, in play order. |

## Scene status

Entries with `"draft": true` were written from the source but have not yet passed both checks in
both skins; `blocked` or `requires` entries are skipped with their reason. `./run_batch.sh all`
records drafts too, so a draft can be fixed and proven in place.

## Setup

1. A recording engine on its own port and its own data dir, run under `sandbox-exec` with writes
   allowed only inside that data dir. Never the app you are using, never its data dir. Import a
   folder of Creative Commons tracks whose licence you confirmed on the source's own page (the
   committed cut uses the 26 tracks in `CREDITS.md`).
2. `npm install` here (playwright-core only). Point `MONTAGE_CHROME` at an installed headless shell if
   the package expects a different browser build.
3. `python3 seed.py http://127.0.0.1:<port> ../picks.local.json` (add `--decks id1,id2,id3,id4` to
   choose the deck tracks).

## Record and re-record

`run_batch.sh` needs three variables, with no defaults: `MONTAGE_BASE` (the recording engine, for
example `http://127.0.0.1:8797`), `MONTAGE_PICKS` (the picks file from `seed.py`) and `MONTAGE_OUT`
(a takes dir outside the repo).

```sh
./run_batch.sh all                 # every scene, gothic and main skin
./run_batch.sh scene-11-gig-pitch  # one scene, both skins
./run_batch.sh scene-11-gig-pitch main
```

`run_batch.sh` reads the main display's logical size (`system_profiler`) and passes it as
`--viewport`, so the app lays out as it does on that screen. A re-record overwrites that scene's
entry in `report.json` and its files; everything else is kept.

## How a take is judged

- **Rig check (automatic):** each `expect` entry is read just after `start` and just before `end`
  (`text`, `value`, `visible`, `count`, `box`, `subtree`, `clock`, `attr:NAME`, `style:PROP`).
  `change: true` fails the take when the value did not change; `min_delta` needs a numeric move
  (use it with `attr:aria-valuenow` on faders and knobs); `jump` with `read: clock` needs the deck
  position to move more than playback explains (hot cues, beat jump); `at` compares against a named
  probe instead of the end. Subtree reads are weak: prefer a value. `forbid` selectors fail it when visible at any probe.
  A take also fails on visible stutter (a held frame over 150 ms, or more than ten over 67 ms); the
  hold count is kept in `report.json` either way. A take that fails only on stutter is retried once
  with clipped screenshots of the crop area (steadier, about 20 fps).
- **Visual check:** `sheets.py` prints the stills and contact sheet per take; a reviewer (a person or
  a small vision model) confirms the control moved on screen and the readout changed. Each probe also
  writes a 2x zoom of the control under test (`zoom-*.png`); small controls are unreadable in the
  960 px stills without it. Record verdicts in a `visual.json` with a `checked_at` time: a verdict
  only counts for a take recorded before it.
- **Blocked scenes** are skipped with their reason, never faked: `requires` names a check in
  `record.mjs` (`oj_model`, `offload`, `two_engines`, `phone_page`, `usb_image`), and `blocked` holds a
  fixed reason. `--preflight-only` prints every blocker without recording.

## Cut and commit

```sh
python3 build_montage.py cut.json <takes dir> <out dir>
cp <out dir>/montage.mp4 <out dir>/montage.webm ../../apps/webui/frontend/static/start-menu-montage/
(cd ../../apps/webui/frontend/static/start-menu-montage && shasum -a 256 montage.mp4 montage.webm > SHA256SUMS)
```

List every track the montage shows in that folder's `CREDITS.md`, with its licence as stated on the
source's own page. The public snapshot's media check pins the two files by blob id, so a new cut
also needs its blob ids added there.

## Crops

A crop is the union of the `crop.sels` element boxes plus padding, grown to 16:9 and never narrower
than 1600 source pixels, computed on every take from the live layout. Crops are never stored as
fixed pixels, so a different screen size needs no edits.

## Skins

`gothic` is the `mono-dev` skin, `main` is `default`. The skin is set in the app's own prefs blob
before the page script runs, and the take records which skin the page actually showed.

## Lessons from the first two-skin run

- Engine state outlives a take (pitch, EQ, filter, loops, OJ chat). The `load` step resets tempo;
  scenes reset what else they touch before `start`.
- Hover tips can cover the control at the end frame: glide the cursor away after a drag.
- A tall screen can fit a whole playlist, leaving nothing to scroll: scroll a big list.
- Recording engines copied from a real library inherit its approvals, pairing ports and flags; set
  what the scene needs (for example OJ approvals to ask) inside the scene.
