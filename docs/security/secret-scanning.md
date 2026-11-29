# Secret scanning

Part of an internal file. Status: **WIRED** (Wed 4 Nov 2026).

## What it covers

Credentials committed to git: API keys, tokens, private keys, signing material. Secrets
are injected via Doppler at runtime (`doppler run -- ...`), so any secret literal in the
tree is a defect.

GitHub secret scanning and push protection are **not available** here (private repo on a
personal GitHub Free account; they need paid GitHub Secret Protection). Everything below
is OSS and runs on our side.

## Tool choice

| Layer | Tool | Why |
|---|---|---|
| Pre-commit | **gitleaks** (v8.30.1, hook id `gitleaks`) | Fast regex scan of staged changes. Catches it before it exists in history |
| PR check | **gitleaks** CLI on the PR commit range | Agents can skip hooks with `--no-verify`; CI is the enforced layer |
| PR check | **doc-path-leak** (`scripts/doc_path_leak.py`) on added lines under `specs`, `app_docs`, `docs/`, `.planning/` | A real home directory in a plan or doc leaks the login; the OSS tip audit skips those record paths. Passes `<worktree>`, `console`/`log` fences and placeholder logins |
| Weekly, full history | **trufflehog** `--results=verified,unknown` | Verified hits are live exposures (FAIL); unverifiable candidates stay UNKNOWN, never clean |

gitleaks-action is free for personal-account repos, but prefer the CLI binary
(checksum-verified) to keep third-party actions to a minimum.

## Setup spec

```yaml
# .pre-commit-config.yaml (add)
- repo: https://github.com/gitleaks/gitleaks
  rev: v8.30.1
  hooks:
    - id: gitleaks
```

```bash
# PR check: only the commits this PR adds
gitleaks git --log-opts="origin/main..HEAD" --redact --exit-code 1

# weekly: whole history (materialize missing blobs on a partial clone first, then:)
trufflehog git file://$SECURITY_REPO_ROOT --results=verified,unknown --json --no-update
```

`.gitleaks.toml` extends the default rules; allowlist only proven false positives, by
path or regex, each with a comment saying why.

### First run

1. `gitleaks git --report-path .tmp/gitleaks-first-run.json` over full history.
2. Triage each hit. A real secret gets **rotated first** (in Doppler), then allowlisted
   as historical. Never "baseline away" a live credential.
3. Commit the reviewed baseline (`--baseline-path`) so later runs report only new hits.

### `.gitignore` hardening (same PR)

Today `.gitignore` covers `.env` but not key material. Add: `*.pem`, `*.key`, `*.p12`,
`*.p8` (Apple App Store Connect API keys), `*.mobileprovision`, `credentials.json`,
`service-account*.json`, and the Tauri updater private key file pattern (`*.key` covers
the default `tauri signer generate` output).

## Acceptance criteria

- [if] a temp-repo control commit containing a synthetic token in a known provider format
  does not make `gitleaks git` exit 1 [then] fail: the scanner is blind.
- [if] a PR adds a file matching a gitleaks rule [then] the PR check fails with the
  file and line (secret redacted).
- [if] trufflehog errors (network, auth) [then] the weekly job fails as UNKNOWN, not clean.
- [if] `git check-ignore` does not ignore a fixture `x.p8` and `x.pem` [then] fail.

## Not covered

Secrets pasted into issues, PR comments, chat, or agent transcripts. Secrets on
self-hosted runners: see [ci-supply-chain.md](ci-supply-chain.md).
