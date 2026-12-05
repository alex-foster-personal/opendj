# Remote hub application learnings

Product-specific, append-only findings for serving music-dj-tools from the
remote hub host. Machine provisioning and security learnings are kept in the
owner's private machine notes.

## Mon 17 Aug 2026

- **HTTPS Serve does not make bare HTTP navigation redirect to HTTPS.** An
  HTTP Serve listener proxied directly to Vite loads the application in an
  insecure context, where `AudioWorklet` is unavailable. Port 80 must point
  to a fixed-host loopback redirector whose destination is the HTTPS MagicDNS
  FQDN; never derive that destination from the request `Host` header.

- **Claude Code's hosted browser is not a tailnet client.** A failure there
  says nothing about a private Serve route, while Chrome on the owner's Mac can load
  it. `run-agentbox` must run a real Chromium acceptance check on the hub host
  against the exact HTTPS origin, including AudioWorklet, IPC, API health, and
  telemetry, rather than treating an external hosted browser as the client.

- **The audio crate and stem cache are different asset classes.** The first
  crate sync copied audio and ANLZ but explicitly omitted stems, leaving every
  deck with an honest `STEM_BUNDLE_NOT_FOUND`. Remote mode now owns separate
  roots under `/data/mdt-crate/derived/stems`; local mode never searches them.

- **The stem worker takes a bundle directory, not a store root.** Passing
  `.../stems/demucs4` made one job place `manifest.json` and four WAVs directly
  in the root, where the reader could not find `<stable_id>/manifest.json`.
  The API command must append the stable id, and browser acceptance must load
  the bundle and exercise a real mute control rather than stop at HTTP 200.

## Tue 18 Aug 2026

- **A path-prefix map is not a track ledger.** The first full crate transfer
  could copy Rekordbox's playable `FolderPath` while the hub later resolved an
  older `tracks.file_path` for the same stable ID. File transfer succeeded but
  the join was lost. The owner manifest must record `stable_id -> destination`,
  and the replica must independently reproduce its count, bytes, mtimes, and
  digest from disk. Do not copy `state.db` to conceal disagreement.

- **Bidirectional invocation is not bidirectional ownership.** The owner's Mac remains
  authoritative. `--local` pushes and `--remote` pulls the same owner-produced
  ledger; neither direction permits hub metadata or files to overwrite the
  Mac. Rsync remains incremental, and the second unchanged run must report zero
  transferred files.

## Wed 19 Aug 2026

- **A matching file ledger can still hide a stale playlist identity.** Base's
  Tina bytes were present and both file digests matched, but the Mac playlist
  named stable ID `01d471...` while the older hub membership named
  `570726...`. Both were path-derived IDs, so title or basename matching would
  be an unsafe guess. The owner manifest now carries canonical track and
  ordered playlist records. Explicit remote mode reconciles those records
  through `StateWriter` and verifies a second library digest; it still never
  copies `state.db`.

- **The owner EAV table is wider than the replica writer contract.** Live Base
  reconciliation first encountered `clipped_peak_count`, which is not a
  supported `StateWriter` wrapped field. The boundary must verify the original
  owner digest, deterministically retain only writer-supported DJ fields, keep
  the original digest for provenance, and then verify the bounded replica
  digest. Never write arbitrary EAV rows directly to make an audit pass.

## Sat 22 Aug 2026

- **Never give a user or tester a hub URL from memory, documentation,
  Serve configuration, a loopback probe, or an earlier acceptance run.** In
  the same turn, the exact scheme, hostname, and route must return the expected
  application response from a client with the intended Tailscale access. A
  successful proxy health check is not proof that `/performance` is routed for
  that audience. When the mandatory hub preflight blocks verification,
  report the route as unverified and do not present it as a working link.

- **Tailscale Funnel and Serve share the same 443 route configuration.** A
  later Funnel command repointed the DJ hostname from Vite on `9400` to a
  Docker service on `8084`, making that unrelated service public and returning
  its plain-text 404 for `/performance`. `run-agentbox` must explicitly disable
  Funnel on 443, restore tailnet-only Serve, and verify both the `AllowFunnel`
  flag and exact 80/443 proxy targets. A browser-only 200 check cannot explain
  or prevent route ownership drift unless the Serve configuration is also
  asserted.
