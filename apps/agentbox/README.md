# Remote hub application boundary

This package owns deployment behavior that exists only because the web UI is
running on a remote Linux hub host. It must not contain DJ-domain behavior.

Current ownership:

- `http_redirect.py` -- loopback HTTP-to-HTTPS redirect used by Tailscale Serve
  so `http://<host>/...` reaches the secure MagicDNS origin. Its stdout is
  a bounded, query-free JSON visitor log.
- `apps/webui/run_agentbox.py` -- process and Tailscale orchestration. This is
  still in the web UI package and should move here behind a compatibility
  entry point.
- `apps/webui/crate_sync.py` -- bidirectional invocation of the Mac-owned crate
  reconciliation. Mac `--local` pushes; the hub `--remote` pulls. Both write
  the same stable-ID ledger and require a destination-side audit. This is still
  in the web UI package and should move here once its CLI imports are split.
- `apps/shared/crate_state.py` (moved from here for issue #5639, so `crate_sync`
  imports it in checkouts without this directory): the structured state boundary. The owner's Mac exports
  canonical track and playlist records into the crate manifest; remote mode
  applies them through `StateWriter`, backs up changed replica state, and
  verifies an independent digest. SQLite files never cross the network and
  title/filename matching is never used.
- `apps/shared/crate_index.py` -- the small runtime boundary that reads that
  ledger only in explicit remote mode; local DJ application paths never use it.
- `apps/shared/library_mode.py` and path resolution -- intentionally shared
  application behavior: local machines use their native library, while
  remote mode resolves missing foreign paths through the crate.
- `apps/webui/library_assets.py` -- the explicit local/remote derived-media
  boundary. Local stems remain in an internal directory; hub stems live only below
  `/data/mdt-crate/derived/stems`.
- `apps/webui/server/routes/client_errors.py` and the frontend reporter —
  intentionally web UI behavior, not hub-specific.

The live crate is runtime data at `/data/mdt-crate`; it is not source code and
must never become the sole copy of music or metadata.

`just agentbox-check` proves both HTTP names, HTTPS/TLS, browser JavaScript,
AudioWorklet, performance IPC, the health API, and visitor telemetry. The same
check runs automatically at the end of `just run-agentbox`. A Claude Code
hosted browser is outside the tailnet and cannot be used as evidence for this
private URL; the acceptance browser runs on the hub host instead.

`just agentbox-stems-check <stable_id>` goes further: it loads real audio and
all stored stem files into the production Web Audio graph and toggles vocal
mute. It is asset acceptance, so it intentionally fails when that track has no
bundle.

Hub-initiated `just crate-pull` uses one dedicated key,
`/root/.ssh/agentbox_mac_sync_ed25519`, constrained in code to the owner's Mac's
tailnet address and the primary checkout. Standard Mac Remote Login must trust
its `.pub` key; Mac-to-hub SSH alone does not grant the reverse direction.
After pulling this code on the owner's Mac, render the forced-command entry on
the hub host and add that one line to the Mac's `~/.ssh/authorized_keys`:

```bash
ssh hub 'cd <checkout on the hub> && just crate-owner-key'
```

The printed entry disables PTY, forwarding, agent forwarding, and user rc. Its
forced command accepts only a crate plan or rsync sender mode under the Mac's
Music, Documents, and Pioneer-share roots. The sync is read-only on the Mac
and cannot select an arbitrary SSH host, repository path, or shell command.
`just crate-audit` verifies both books: the file ledger (count, bytes, mtimes,
and digest) and the selected library ledger (track records, vendor fields, and
ordered playlist membership). Analysis-only EAV rows outside
`StateWriter`'s wrapped-field contract are verified in the incoming digest,
then omitted from the replica ledger with the original digest retained as
`source_library_digest`; they never bypass the supported write surface.

## Share with one external tester

Use Tailscale machine sharing, not a tailnet membership invite and not Funnel.
Share only the hub machine with the tester's email from the Tailscale Machines page.
The tester installs Tailscale under their own account, accepts the share, then
opens the full MagicDNS name:

```text
https://hub.example-tailnet.ts.net/performance
```

`example-tailnet` is a PLACEHOLDER for the deployment's tailnet label, which is
config and is never spelled in this repository. Ask the owner for the live name.

Shared users cannot use the short hostname. Tailscale exposes only the
shared node, quarantines it from initiating connections into the tester's
tailnet, and still supplies identity headers to Serve.

Restrict shared users to the two web ports in the owning tailnet policy. This
keeps SSH and every other hub service unavailable to them:

```hujson
{
  "src": ["autogroup:shared"],
  "dst": ["*"],
  "ip": ["80", "443"],
}
```

The `dst: ["*"]` is bounded by the machine share: an external user sees only
nodes explicitly shared with them. Port 80 only redirects to HTTPS; music,
analysis, and stems are served through 443 from loopback-bound Vite/FastAPI.

For the planned low-friction macOS tester experience, support channel, guided
voice/subtitle UX, and release/security gates, see
[`TESTER_ONBOARDING_PLAN.md`](TESTER_ONBOARDING_PLAN.md). It is intentionally
separate from the local Hyper-K launcher and does not imply that a DMG or
public access flow is already shipped.
