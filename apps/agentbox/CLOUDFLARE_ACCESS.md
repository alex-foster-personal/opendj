# Cloudflare Access option (review proposal; inactive)

Status: **configuration only**. Nothing in this document has created a tunnel,
changed DNS, installed `cloudflared`, or exposed agentbox. The live service
remains tailnet-only at the deployment's MagicDNS name,
`https://agentbox.<tailnet>.ts.net` (the tailnet label is config and is never
spelled in this repository).

## Intended tester experience

The tester opens a normal HTTPS hostname, signs in with Google, and uses the
read-only hosted crate. They do not install Tailscale and do not receive an
application password or share-token URL. Cloudflare Access owns the email
allowlist and authentication session. The app records the authenticated email
in the existing bounded visitor log so a failed test can be correlated with a
timestamp without adding product analytics.

This is separate from the Tailscale onboarding path. Both proxies can serve the
same loopback Vite process at once:

```text
Tailscale Serve (admin) ─┐
                         ├─> 127.0.0.1:9400 (Vite) ─> 127.0.0.1:8680 (API)
Cloudflare Tunnel (test) ┘
```

The public hostname alone selects the restricted audience. The MagicDNS and
loopback hosts keep their current full-access behavior.

## Controls in the review configuration

- The origin stays `http://127.0.0.1:9400`; neither FastAPI nor Vite binds to
  the public interface.
- The tunnel has one hostname rule and a final `http_status:404` catch-all.
- `originRequest.access.required: true` makes `cloudflared` validate the signed
  Access JWT and its immutable application audience before proxying.
- `httpHostHeader` preserves the public hostname so the app share gate cannot
  mistake public traffic for loopback or Tailscale traffic.
- FastAPI independently requires the Access email and JWT headers on every
  public-host request. This is a fail-closed wiring check; signature validation
  happens in `cloudflared` immediately before the loopback hop.
- `MUSIC_DJ_SHARE_READ_ONLY=1` rejects POST, PUT, PATCH, and DELETE at the app.
- Tailscale Serve and its ACLs are unchanged.

Review template: `apps/webui/share/cloudflared.sample.yml`.

## Values the owner must choose after review

1. A hostname in a domain already managed by Cloudflare, for example
   `odj.example.com`.
2. A named Tunnel UUID and its credentials file (stored outside Git, mode
   `0600`).
3. The Cloudflare Zero Trust team name.
4. The self-hosted Access application's Audience (AUD) tag.
5. The exact Google email addresses allowed by the Access policy. Do not use an
   `Everyone` policy.

Configure the self-hosted Access application before starting the tunnel. Select
only the Google identity provider and enable automatic IdP redirect when it is
the only login method. A short session duration is preferable for testers.

## Activation sequence after approval

Do not put these settings in the worktree `.env`; that file is reserved for the
two local web UI ports. Put deployment values in a root-owned service
environment file such as `/etc/music-dj-tools/agentbox-share.env`:

```text
MUSIC_DJ_SHARE_HOST=odj.example.com
MUSIC_DJ_SHARE_AUTH=cloudflare-access
MUSIC_DJ_SHARE_READ_ONLY=1
MUSIC_DJ_SHARE_ORIGIN=https://odj.example.com
MUSIC_DJ_ALLOWED_HOSTS=agentbox,<the deployment's MagicDNS name>,odj.example.com
```

Then, only after placeholders are replaced in an out-of-repo copy of the YAML:

1. Run `cloudflared tunnel ingress validate` against that copy.
2. Start/restart the web UI with the service environment above and run
   `just agentbox-check` to prove the existing tailnet route still works.
3. Start `cloudflared` in the foreground for the first review. Do not install a
   service until acceptance passes.
4. From a browser outside the tailnet, verify that an anonymous request reaches
   the Cloudflare login—not the app—and a non-allowlisted Google account is
   denied.
5. Verify an allowlisted tester can load `/performance`, audio, ANLZ, and an
   existing stem bundle, while a representative write returns 403.
6. Confirm the visitor log contains `cloudflare_access_email` for that page
   view and no token or URL query secret.

Only after those checks should `cloudflared` become a supervised service.

## Rollback

Stop/disable `cloudflared`, remove the public hostname route, and unset the four
`MUSIC_DJ_SHARE_*` variables. Do not change Tailscale Serve. Because the origin
never leaves loopback, stopping the tunnel removes the public path immediately.

## Deliberate exclusions

- No direct Google OAuth implementation in FastAPI: Access already owns the
  browser login, cookies, allowlist, and session lifecycle.
- No Cloudflare API token or tunnel credential in the repository.
- No Funnel, public-IP listener, `0.0.0.0` bind, or wildcard Vite host.
- No installer or live DNS/account mutation in this review change.

Cloudflare documents that Access includes a signed application JWT on requests
and that `cloudflared` can validate it at the Tunnel origin using `required`,
`teamName`, and `audTag`:

- https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/application-token/
- https://developers.cloudflare.com/tunnel/advanced/origin-parameters/#access
