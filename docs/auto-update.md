# The auto-update channel

How Open DJ learns that a newer build exists, and how it installs one.

Built Mon 31 Aug 2026 against the maintainer's `Do it.` on the auto-update row of
`data/feedback/feature-gaps-20260831-MAINTAINER-ANNOTATED.md`.

## The shape of it

Two halves, deliberately split, because they have different capabilities and
different audiences.

| | ASKING | APPLYING |
|---|---|---|
| Owner | the engine (Python) | the desktop shell (Tauri updater) |
| Surface | `GET /api/v1/update/check` | `plugin:updater` over IPC |
| Works in a browser | yes | no |
| Works for an agent | yes, over HTTP and a CLI | yes, via shell command poll |
| Verifies the package signature | no, and never | yes, and only here |

The **check** is answered by the engine so that a browser tab and an agent can
ask the same question the desktop button asks. It is plain HTTP, it parses the
release manifest, and it compares versions. It downloads nothing.

The **apply** is `tauri-plugin-updater` and nothing else. The plugin re-fetches
the manifest itself and verifies its minisign signature against the public key
compiled into the binary. That re-fetch is not redundant work: an installer
that accepted a manifest some other component had already parsed would have its
signature check bypassed by whoever called it. Verification and installation
must not be separable, so the engine's check is never wired into the installer.

Both halves read ONE endpoint constant. `tests/engine_core/test_update_channel.py`
asserts that `UPDATE_ENDPOINT` in `apps/engine_core/update_channel.py` is
byte-identical to `plugins.updater.endpoints[0]` in `tauri.conf.json`, so the
button and the CLI cannot drift onto different channels.

## The endpoint

```
https://github.com/maintainer/issue-assets/releases/latest/download/latest.json
```

GitHub Releases is the standard host for a Tauri updater: it needs no server,
no bucket and no custom domain, and `releases/latest/download/<asset>` is a
stable URL that always resolves to the newest published release.

### Public release host

`music-dj-tools` is private, so its GitHub release assets return 404 to an
unauthenticated updater. The endpoint above uses the public
`maintainer/issue-assets` release repository instead. It contains
only signed desktop release assets and `latest.json`, never source or secrets.

Before the first Air release it returns 404 because no public release exists.
That is still a named `endpoint-refused` fault, never a false `up-to-date`.
`just release` is the only publication path: it builds, verifies, and publishes
the assets and manifest together to the public repository.

### Electron feed and the private-feed override (Tue 3 Nov 2026)

The same directory also carries `latest-mac.yml`, the electron-updater feed
the Electron shell installs from (`UPDATE_FEED_URL` in
`apps/desktop/electron/src/updater.ts`). One release writes both files
(`scripts/electron_release.py`), and its `latest.json` names the Electron app
packed for the Tauri updater, which is how alpha Tauri installs move to
Electron. The engine parses either format by the endpoint's suffix and reads
`latest.json` (`CHECKED_FEED_FILE`) until the first Electron release has
published `latest-mac.yml`. A test asserts the engine's `UPDATE_FEED_URL`
equals the shell's. `OPENDJ_UPDATE_FEED_URL` moves the whole directory for the
shell and its engine together, for private update-install proofs; Squirrel.Mac
still installs only a bundle signed by this team. Spec:
`the private lane plan for electron-release-and-migration.md (not in the public mirror)`.

## Versions: what the updater compares, and what it cannot see

The updater keys on **semver**, from `version` in `tauri.conf.json`. Today every
build Open DJ ships is `0.1.0`; that number changes when somebody cuts a
release, not when somebody merges.

The identity that actually distinguishes two builds is the git sha and build
time already stamped into the payload manifest by
`scripts/build_engine_payload.py` and served at `/api/v1/build-info`. The
update channel reuses that -- it does not invent a second version source.

So the check reports both, and names the awkward case rather than hiding it: a
release carrying the same semver as the running build but a different sha is
`up-to-date` by the rule the updater will apply, with
`same_version_different_build` set, and the UI says "same version, other build"
rather than a bare "up to date". A human staring at a reassuring readout while
running a different commit is the exact wasted afternoon `build-info` was
written to end.

**Consequence for releases: bump `version` in `tauri.conf.json` when you cut
one.** Two releases sharing a semver are invisible to the updater.

## Gatekeeper: release artifact requirements

The updater's minisign signature and Apple's code signature are **different
things** and neither substitutes for the other:

- **minisign** proves the update package came from whoever holds the updater
  private key. This is wired and working; the key exists.
- **Apple Developer ID + notarization** is what lets macOS run the result.

`just release` rejects `MDT_SHIP_UNSIGNED`, requires both Apple signing values
and the updater signing key, then verifies `stapler validate` and `spctl` for
both the app and dmg. It notarizes and staples the `.app` before rebuilding the
updater archive and dmg, so offline Gatekeeper verification applies to every
published install path.

No N to N+1 updater round trip has been observed yet. The Air-machine result
below remains the only acceptable evidence for that claim.

## The remote-origin capability, and why it is scoped the way it is

The shipped app's main UI is **not** the Tauri frontend. `apps/desktop/setup`
is a bootstrap page that probes the engine and then navigates the window to
`http://127.0.0.1:<ephemeral>`, which Tauri classifies as a **remote** origin
and denies IPC to by default. Without a grant, the check-for-updates control
would be inert in the shipped app while working fine in a dev browser -- the
worst possible split.

`capabilities/updater.json` therefore grants `updater:default` and
`process:allow-restart` to loopback origins:

```json
"remote": { "urls": ["http://127.0.0.1:*/*", "http://localhost:*/*"] }
```

The port is wildcarded because `engine::free_loopback_port()` picks a new one
every launch, so it cannot be named ahead of time.

**Know what this grant is.** Any process that gets a page loaded into this
window from a loopback origin can invoke the updater. The mitigations are that
the grant is limited to loopback, limited to the `main` window, limited to two
permissions (no filesystem, no shell), and that the updater will still only
install a package whose signature verifies against the compiled-in public key.
Widening this list, or adding permissions to it, deserves more thought than it
took to write.

## Keys

The updater keypair was generated Mon 31 Aug 2026.

- **Public key**: in `tauri.conf.json` under `plugins.updater.pubkey`. Public by
  design; it is compiled into every shipped binary.
- **Private key**: Doppler, project `general`, config `dev_personal`, secret
  `TAURI_UPDATER_PRIVATE_KEY`. It has **no passphrase**, so
  `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` is the empty string.

It is not in the repo and never was. To sign a build:

```bash
export TAURI_SIGNING_PRIVATE_KEY="$(doppler secrets get TAURI_UPDATER_PRIVATE_KEY \
    --project general --config dev_personal --plain)"
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD=""
just dmg
```

Losing this key means every installed app stops accepting updates, because the
public key baked into them will no longer match. Rotating it requires shipping
a new build by hand first.

## Cutting a release

1. Bump `version` in `apps/desktop/src-tauri/tauri.conf.json`. This release
   advances it to `0.1.1`.
2. On the Air, load signing values without printing them, then run
   `just release`. It builds the dmg, staples the app before recreating and
   signing the updater archive, generates `latest.json`, and publishes the dmg,
   archive, signature and manifest to `maintainer/issue-assets`.
3. A retry for the same tag validates its public `latest.json` against the
   configured version, build SHA, tag URL, and updater signature. It then
   returns without rebuilding or overwriting the immutable release.

```json
{
  "version": "0.2.0",
  "notes": "built from <full git sha>",
  "pub_date": "2026-09-01T00:00:00Z",
  "platforms": {
    "darwin-aarch64": {
      "signature": "<contents of the .app.tar.gz.sig file>",
      "url": "https://github.com/maintainer/issue-assets/releases/download/v0.2.0/Open.DJ.app.tar.gz"
    }
  }
}
```

Put the running build's full sha in `notes`: that is what
`same_version_different_build` reads to tell a user on a same-numbered but
different build that they are not on the release.

## First observed updater round trip

Pending Air-machine evidence. Record the exact initial and final app versions,
the two full git SHAs, the release URL, and measured check, download, install,
and restart timings here. Do not claim this step from a build or manifest-only
check: it requires an installed N app to fetch, install, restart, and report
N+1.

## Agent-native parity

Every UI action has a non-UI path, per the project rule.

| UI action | Agent path |
|---|---|
| the update indicator | `GET /api/v1/update/check` |
| "check for updates" | `python -m apps.engine_core.update_channel check` |
| verify a release semver bump before building | `just release-check-semver` |
| check a *running* app's build | `... update_channel check --engine http://127.0.0.1:<port>` |
| "Restart to update" (local build) | `opendj update ready <archive>`, `opendj update status`, `opendj update install`, `opendj update cancel`; MCP `app_update_ready`, `app_update_status`, `app_update_install`, `app_update_cancel`; HTTP `/api/v1/app-update/{ready,status,install,cancel}` |
| "install and restart" | `POST /api/v1/update/apply` then poll `GET /api/v1/update/apply/{command_id}`; the desktop shell consumes `GET /api/v1/commands/next?consumer=shell`; CLI: `python -m apps.engine_core.update_channel apply --engine http://127.0.0.1:<port>` |

The check CLI exits **non-zero** when the channel could not be read, so a
script cannot mistake an outage for "up to date". The apply CLI uses three
exit codes:

| Exit code | When |
|---|---|
| **0** | Post-apply `GET /api/v1/build-info` on the engine discovered via `.engine.lock` reports an `app_version` strictly higher than the pre-apply snapshot |
| **2** | Pre-claim failures: unreachable `--engine`, check not `update-available`, apply refused, missing `command_id`, or status poll transport/HTTP errors while the command is still `pending` |
| **3** | The shell posts `state: failed` for the apply command (result JSON on stdout); or post-claim relaunch polling ends without a higher version within 120 s |

When the old engine socket dies after the shell claims apply, the CLI does not
treat that as failure; it polls `/api/v1/build-info` on the new engine
discovered from `.engine.lock` for up to 120 s.

**How apply reaches the shell.** The engine cannot replace its own bundle, so
`POST /apply` only enqueues work. Poll
`GET /api/v1/update/apply/{command_id}` for lifecycle state (`pending`,
`claimed`, `succeeded`, `failed`) and, when complete, the shell outcome and
error text. Failed results are logged at WARNING in
`apps.webui.server.shell_commands` so `logs/engine-warn.log` on an installed
app carries the reason. The installed shell webview polls `?consumer=shell` on
the shared command bus (ADR-0050), distinct from the `/performance` AGENT-03
poll, and calls `applyUpdate()` unchanged so minisign verification stays
inside `tauri-plugin-updater`. Bulk artifact install to known machines
remains `scripts/ship_dmg.sh`.

## Restart to update: a local build (INSTALL-39, INSTALL-40, INSTALL-41)

A personal build made on this Mac is never published, so the release channel
cannot offer it. Every build still produces the updater's own artifact
(`bundle/macos/Open DJ.app.tar.gz` plus `.sig`), so it goes through the same
plugin install a release does, fed from the engine instead of GitHub:

1. An agent flags it: `opendj update ready "<repo>/apps/desktop/src-tauri/target/release/bundle/macos/Open DJ.app.tar.gz"`
   (MCP `app_update_ready`, `POST /api/v1/app-update/ready`). The engine checks
   the archive and `.sig` exist, reads the build stamp from inside the archive,
   and records it in `<data dir>/app-update-pending.json`. Nothing is installed.
2. The tray shows **Restart to update** beside the build stamp, tooltip naming
   the short sha, version and build time. `opendj update status` reads the same
   record (`none`, `pending`, `installed`, `artifact-changed`).
3. Clicking it, or `opendj update install` (MCP `app_update_install`, gated by
   `OPENDJ_MCP_ENABLE_DESTRUCTIVE=1`), posts `/api/v1/app-update/install`. The
   engine re-hashes the archive (refusing one rebuilt since it was flagged) and
   enqueues an `install-local-update` shell command carrying its loopback
   manifest URL. The shell may not claim it for 10 s (INSTALL-43): the app shows
   "Updating to <sha> in N s. Press Esc Space ×4 to cancel." over whatever is
   playing. Pressing Esc Space Esc Space Esc Space Esc Space in the app, or
   `opendj update cancel` (MCP `app_update_cancel`, `POST
   /api/v1/app-update/cancel`), withdraws it; the record stays pending and the
   nudge returns. A cancel after the shell claimed the order is refused.
4. The shell's `install_local_update` command accepts only
   `http://<loopback>/api/v1/app-update/manifest.json`, builds a one-off
   updater against it with a comparator that accepts any version (a local build
   keeps the installed semver), and calls the plugin's `download`, which
   verifies the minisign signature against the compiled-in pubkey. A bad
   signature stops here with the plugin's error. It then clones the running
   bundle to `~/Library/Caches/<identifier>/previous-app/<App>.app` (the plugin
   deletes the old bundle and keeps no backup), installs, and the window
   relaunches. The CLI exits 0 only when the relaunched app reports the flagged
   `git_sha_full`.

### Build lineage colour and descent (INSTALL-44)

Every payload manifest stamps `identity.lineage`: which long-lived line the
build carries, as a colour (`apps/engine_core/build_lineage.json`: main white,
af--set-rc cerulean, af--b2b-link yellow; a build carrying two lines is their
nearest blend, cerulean + yellow = teal, until they merge), and whether it
descends from the build running on the build machine. The build badge shows the
swatch and name. When the flagged build was stamped against the running build
and does not contain it, the nudge, the countdown, `opendj update ready|status|install`
and MCP say `NOT DESCENDED FROM YOUR LAST BUILD: missing <n> commits from <line>`.
The install is not blocked. A shallow clone without `origin/main` stamps
`lineage_unavailable` instead of guessing.

`plugins.updater.dangerousInsecureTransportProtocol` is `true` because the
engine serves the manifest over loopback http. It only relaxes the scheme check
on endpoints; the release endpoint stays https, the JS `check()` cannot set
endpoints, and the signature check is unchanged.

`ship_dmg.sh --local-fast` calls `opendj update ready` itself when the app is
running and stops there (INSTALL-41); it quits and swaps only when no app is
running or the running app predates these routes. `just dmg` in local-fast mode
repacks and re-signs the archive from the sealed app, because tauri packed it
before the icon install and outer re-seal.

### Hot fix an installed app (no full build)

This is the DEFAULT way to put a fix into an installed app. Do a full build only
when the command refuses the change, or for a build that leaves this machine.
A patched app reports itself: `/api/v1/build-info` carries the patched commit and
a `hotfix` object naming the base build (`base_git_sha_full`), the patch count
and the last patch time.

`just hotfix-app "/Applications/Open DJ.app" [--base <sha>] [--dry-run] [--no-restart]`
(`scripts/hotfix_installed_app.py`) patches the installed bundle in place from a
clean worktree in well under a minute instead of the 6 to 8 minute local-fast
build. It diffs the manifest's `identity.git_sha_full` (or `--base`) against
HEAD and classifies every path. When the base is not an ancestor of HEAD it
first prints one `[WARN]` line and the commits the patch would take out, then
carries on (a deliberate revert is still the same command):

- plain files the payload copies (`apps/**`, the staged worker scripts, the
  glossary map, the controller device store) are copied over
  `payload/app/...`, deleted files are deleted, after proving the bundle still
  holds the base content;
- `apps/webui/frontend/**` inputs rebuild the SPA (`pnpm run build`) and
  replace `payload/app/apps/webui/frontend/build`;
- tests, docs, CI and unstaged scripts are ignored and listed;
- native code (Rust, Swift, the audio engine, the waveform wheel, ffmpeg),
  dependency files, state migrations, the desktop shell (`apps/desktop/**`,
  packed in `app.asar`) and any unknown path are refused by name: do a full
  build.

It then rewrites the manifest identity to HEAD, recomputes `sha256.app` and
`bytes`, appends a `hotfix` record `{base, head, time_utc, files}`, re-seals
only the outer app (`codesign --preserve-metadata=entitlements,requirements,flags,runtime`,
the payload's Mach-O files are untouched) and runs the full build's strict
signature proof. Unless `--no-restart` it quits the app (AppleScript, with a
spoken 5 s warning on silver), reopens it and waits for `/api/v1/build-info` to
report HEAD. It does not use "Restart to update": on Electron the local install
command is a Tauri `invoke` with no Electron handler. A locked signing keychain
is reported with the `build_host_signing.sh verify` command that unlocks it.

To roll back by hand: quit the app and move
`~/Library/Caches/com.opendj.desktop/previous-app/Open DJ.app` back to
`/Applications`.

## Files

| Path | What it is |
|---|---|
| `apps/engine_core/update_channel.py` | the check: resolver, route, CLI |
| `apps/webui/frontend/src/lib/rb/update-channel.ts` | fetching, rendering, applying |
| `apps/webui/frontend/src/lib/components/rb/BuildIdentity.svelte` | the surface, beside the build stamp. A repo or vite build renders `dev build, no update channel` (collapsed badge hidden); a payload or Tauri fault still renders `UPDATE CHECK FAILED`. |
| `apps/desktop/src-tauri/capabilities/updater.json` | the remote-origin grant |
| `apps/engine_core/local_update.py` | restart to update: the pending record and its routes |
| `apps/engine_core/local_update_client.py` | ready, status, install for the CLI and MCP |
| `apps/desktop/src-tauri/src/local_update.rs` | the shell's `install_local_update` command and its backup |
| `apps/webui/frontend/src/lib/components/rb/RestartToUpdate.svelte` | the tray nudge |
| `apps/desktop/src-tauri/tauri.conf.json` | endpoint, pubkey, `createUpdaterArtifacts` |
| `tests/engine_core/test_update_channel.py` | 24 tests incl. the public-host and anti-drift assertions |
| `apps/webui/frontend/tests/unit/update-channel.test.mjs` | 16 tests |

## Archive container (Tue 15 Sep 2026)

The updater plugin gunzips the download and untars it; the top-level entry must be the `.app` directory. `scripts/pack_updater_archive.sh` is the only writer of `*.app.tar.gz` in the dmg recipe and proves the gzip magic before returning, and `scripts/release.sh` refuses to publish an archive that is not gzip. Before this, the recipe rebuilt the archive with `ditto -c -k` (a ZIP), so every published archive from v0.1.2 to v0.1.4 was refused by the shell with `invalid gzip header`; the refusal became visible through `GET /api/v1/update/apply/{command_id}` (#2951).

## Observed round trip, Tue 15 Sep 2026 (OPS-15 evidence, issue #2211)

Machine: the Air (maintainer-MacBook-Air-3). Channel: nightly, manifest at the issue-assets `latest.json`.

| step | value |
|------|-------|
| N installed | 0.1.3, git e4c99db2f, built 09:39:27Z, engine port 64462 |
| N+1 published | v0.1.5 at 10:06:00Z, built from 0d9a4f0f2, archive `OpenDJ-0.1.5-aarch64.app.tar.gz` (gzip, verified by `scripts/pack_updater_archive.sh`) |
| `GET /api/v1/update/check` on N | `update-available 0.1.3 -> 0.1.5` |
| apply | `python -m apps.engine_core.update_channel apply` at 10:06:43Z, command `ac774b50c81f4212bf2e95eb849b2c5d` |
| shell | downloaded, installed, relaunched; the old engine closed its socket (issue #2989 fixed the CLI false exit 2 on this path) |
| after | bundle `CFBundleShortVersionString` 0.1.5, new engine port 51817, `/api/v1/build-info` app_version 0.1.5, git 0d9a4f0f2, built 10:00:57Z, `/api/v1/update/check` `up-to-date` |

The previous attempt the same morning (0.1.3 to 0.1.4, command `6a60a3875d7d4daea65f042031cb643b`) was refused with `invalid gzip header` because the archive was a ZIP; that is the container fix above.

