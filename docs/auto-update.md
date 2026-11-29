# The auto-update channel

How Open DJ learns that a newer build exists, and how it installs one. The
desktop shell is Electron (`apps/desktop/electron/`). Earlier alpha builds
used a Tauri shell; the only part of that left in the update path is a bridge
feed that moves old Tauri installs onto the Electron app (see below).

## The shape of it

Two halves, split on purpose because they have different capabilities and
different audiences.

| | ASKING | APPLYING |
|---|---|---|
| Owner | the engine (Python) | the desktop shell (electron-updater) |
| Surface | `GET /api/v1/update/check`, `opendj update check` | `window.opendjShell` updater call, `opendj update apply` |
| Works in a browser | yes | no |
| Works for an agent | yes, over HTTP and the CLI | yes, through the shell |
| Verifies the package signature | no, and never | yes, and only here |

The **check** is answered by the engine so that a browser tab and an agent can
ask the same question the desktop button asks. It is plain HTTP, it parses the
release feed, and it compares versions. It downloads nothing
(`apps/engine_core/update_channel.py`).

The **apply** is electron-updater inside the shell
(`apps/desktop/electron/src/updater.ts`). The shell fetches the feed itself and
never installs from a manifest some other component parsed. On macOS,
Squirrel.Mac refuses a downloaded bundle whose code signature does not satisfy
the running app's designated requirement, so only a build signed by the same
Developer ID team can replace the app. An unpackaged development build has no
signed bundle to replace and refuses with a message saying so. Downgrades are
off (`allowDowngrade = false`), and download and install happen only when the
user (or an agent through the shell) asks.

Both halves read one feed directory. A test
(`tests/engine_core/test_update_channel.py`) asserts that `UPDATE_FEED_URL` in
the engine equals `UPDATE_FEED_URL` in `updater.ts`, so the button and the CLI
cannot drift onto different channels.

## The feed

```
https://github.com/maintainer/issue-assets/releases/latest/download/
```

GitHub Releases needs no server or bucket, and `releases/latest/download/<asset>`
always resolves to the newest published release. The directory holds:

- `latest-mac.yml`: the electron-updater generic-provider feed, naming the
  release zip by sha512 and size.
- `OpenDJ-<version>-arm64-mac.zip`: the stapled app, the Squirrel.Mac payload.
- `OpenDJ-<version>-arm64.dmg`: the signed, notarized, stapled disk image for
  a first install.
- `latest.json` plus a minisign-signed `.app.tar.gz`: the bridge feed. It is
  the same Electron app packed for the old Tauri updater, so an alpha Tauri
  install updates into the Electron app.

Before a release exists the feed returns 404. The engine reports that as a
named `endpoint-refused` fault, never as "up to date".

`OPENDJ_UPDATE_FEED_URL` moves the whole directory for the shell and its engine
together, for testing an install against a local feed. It cannot widen what
installs: Squirrel.Mac still accepts only a bundle signed by this team.

## Versions

The updater compares semver (`version` in `apps/desktop/electron/package.json`,
the single source for name, bundle id and version). Two builds cut from
different commits can carry the same semver, so the engine also reports the git
sha and build time from the payload manifest (`/build-info`). The update check
returns both, and says so when the versions match but the builds differ.

## Cutting a release

`scripts/electron_release.py --out <dir>` builds, signs, notarizes, staples and
verifies every artifact above into a local directory, and writes
`release-evidence.json` (version, sha, notarization ids, `spctl` output,
checksums). It never publishes. `scripts/electron_publish.py` uploads a
finished directory to the feed repository as one release, so the feed files
and the archives they name always appear together.

Release builds need a Developer ID Application identity and a notarytool
keychain profile; `docs/operator-setup.md` lists the prerequisites.

## Files

| Path | Role |
|---|---|
| `apps/desktop/electron/src/updater.ts` | apply: feed URL, electron-updater calls, refusal reasons |
| `apps/engine_core/update_channel.py` | check: feed parsing and version comparison |
| `apps/engine_core/update_channel_routes.py` | the HTTP check and apply routes |
| `apps/opendj_cli/` | `opendj update check`, `opendj update apply` |
| `scripts/electron_release.py` | build and verify a release directory |
| `scripts/electron_publish.py` | publish a release directory to the feed |
| `tests/engine_core/test_update_channel.py` | feed parsing and the shared-URL check |
