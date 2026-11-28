# Private tester onboarding plan

## Decision

Testers reach the hosted crate through **Tailscale machine sharing**. They do
not join the owner's tailnet and they are never given SSH, the agent tools, or
access to any other machine. The destination is always:

```text
https://agentbox.example-tailnet.ts.net/performance
```

`example-tailnet` is a PLACEHOLDER for the deployment's tailnet label, which is
config and is never spelled in this repository. Ask the owner for the live name.

Tailscale supplies the Google-account sign-in. The web app remains
loopback-bound on agentbox; Tailscale Serve is the only ingress. Funnel is out
of scope because it is public and has no user identity. Cloudflare Access is a
separate, reviewable alternative for a later public-browser cohort.

## Intended tester flow

1. The owner shares only the `agentbox` machine with the tester's email in the
   Tailscale admin console.
2. The tester receives and accepts Tailscale's email invitation using their
   Google account (or another supported identity).
3. They open **OpenDJ Tester Companion.dmg**, drag the app to Applications,
   and click **Connect**.
4. The companion detects Tailscale. If absent, it opens Tailscale's official
   signed installer page; it never bundles, alters, or impersonates the
   Tailscale client.
5. Once Tailscale is running, it opens the Tailscale sign-in/join flow in the
   browser, returns to a clearly visible connection check, then opens the
   HTTPS performance URL in the default browser.
6. The companion leaves a small status window available for reconnecting,
   checking diagnostics, and asking for help. It must never silently take over
   a browser or make a network/security decision for the tester.

The short hostname `agentbox` is deliberately not shown: machine-shared users
need the full MagicDNS name.

## What we ship

Create a dedicated macOS Tauri app under `apps/tester-companion/`; do **not**
add this workflow to `apps/launcher`. Hyper-K is a local DJ library/drag tool,
while the companion has no library access and no DJ-domain logic.

The signed, notarised DMG contains only the companion. Its capabilities are:

| Capability | v1 behaviour | Boundary |
| --- | --- | --- |
| Install discovery | Detect a running Tailscale app/CLI and its connected state. | Read-only. |
| Tailscale install | Open the official Tailscale download page when missing. | The user runs Apple's privileged installer. No `brew install` dependency. |
| Sign-in | Open the Tailscale-auth browser flow; wait for a real connected state. | Google credentials never enter OpenDJ. |
| Reachability | Request the exact HTTPS URL and report a bounded reason for failure. | No probe of any other tailnet machine or port. |
| Launch | Open the exact HTTPS URL only after success. | No HTTP downgrade. |
| Help | Open a pre-addressed support-email draft with an opaque install ID. | No automatic email or hidden upload. |

`brew install --cask tailscale` is useful to a technical person but is not the
primary tester journey: it presumes Homebrew, a terminal, and administrator
approval. The companion may show it as an optional advanced fallback only.

## Guided accessibility experience

Each screen has an always-visible short instruction and matching subtitles.
The default guide is macOS `AVSpeechSynthesizer`, with a **Mute guide** control
and a keyboard-equivalent action on every screen. “Stop” means stop speaking;
it does not abort the installation or disconnect an active Tailscale session.

A recorded voice may be offered only after we have explicit rights to the
recording, a text-equivalent subtitle/transcript, a mute control, and a local
asset policy. It must not delay the functional local-text-to-speech path.

The companion must support Voice Control, keyboard navigation, dynamic type,
and reduced motion. No setup step may depend only on audio.

## Support and observability

v1 support is deliberately simple and human-readable:

```text
support+opendj-tester@<owned-domain>
Subject: [OpenDJ Tester <opaque-install-id>] Need help
```

The app opens a `mailto:` draft containing only: companion version, macOS
version, Tailscale connected/not-connected state, exact public error category,
and timestamp. It never includes library names, audio paths, tailnet IPs,
tokens, browser history, or raw log files. The tester chooses whether to send.

Inbound mail with that subject tag becomes the initial agent-support channel:
an owner-side mailbox rule labels it `opendj-tester`, and the agentbox support
triage reads only labelled messages. Before automating replies, add an explicit
consent/reply policy and a support dashboard or issue intake. The companion's
local diagnostic view keeps a bounded rotating log and offers a separately
approved, redacted attachment; it does not upload telemetry by default.

Server-side visitor and client-error telemetry remains available to the owner
for a connected visitor. It is operational evidence, not a replacement for a
tester-approved support report.

## Security and access policy

The Tailscale policy must restrict machine-shared users to web traffic only:

```hujson
{
  "src": ["autogroup:shared"],
  "dst": ["*"],
  "ip": ["80", "443"],
}
```

Port 80 redirects only to HTTPS. Port 443 is full application access today,
so each shared tester is trusted to read the crate and use its existing write
operations. Before a wider cohort, add and enforce app roles from the
Tailscale identity headers: owner/editor/viewer, with viewers read-only.
The backend must accept those headers only behind loopback-bound Tailscale
Serve and must have real end-to-end coverage of header forwarding.

Purchased music must not be exposed with Tailscale Funnel or an unauthenticated
public URL. Sharing the machine is a product-access decision as well as a
network one; it does not settle music-rights or consent questions.

## Delivery sequence and acceptance gates

1. **Current manual beta.** Share one machine, verify the exact URL on a
   tester-owned Google/Tailscale account, and confirm `autogroup:shared` can
   reach only 80/443.
2. **Companion spike.** Build the isolated unsigned app with real Tailscale
   state checks, accessible guided copy, a `mailto:` help draft, and the exact
   URL. Exercise it on a clean macOS account with neither Tailscale nor
   Homebrew installed.
3. **Security gate.** Test that an unshared account cannot connect, a shared
   account cannot reach SSH/4000/4180, HTTP redirects to HTTPS, and a browser
   can load a real audio/stem path after signing in.
4. **Distribution.** Obtain Apple Developer signing/notarisation, publish a
   versioned DMG and checksum, and ship an owner-facing invitation checklist.
5. **Support loop.** Configure the labelled mailbox, retention/redaction
   policy, and a human-reviewed triage path. Only then automate agent pickup.
6. **Roles.** Add app-level viewer/editor policy and audit logging before
   inviting a wider group.

The first two steps are a small onboarding product. Steps 4–6 require release,
identity, and support ownership and must not be claimed complete merely because
the current tailnet URL works.
