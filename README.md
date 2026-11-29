# Open DJ

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Release: 1.0 alpha.2](https://img.shields.io/badge/release-1.0%20alpha.2-d97757.svg)](https://github.com/alex-foster-personal/opendj/releases/tag/app-v1.0.0-alpha.2)
![Platform: macOS 14+, Apple silicon](https://img.shields.io/badge/platform-macOS%2014%2B%20%C2%B7%20Apple%20silicon-lightgrey.svg)

Open DJ is a local-first, four-deck DJ application for Apple silicon Macs. It imports a
rekordbox library without writing to it. Every control on screen is also a CLI command and an
HTTP endpoint, so an agent can play, test and debug it the same way a person does.
Site: [open-dj.com](https://open-dj.com); privacy: [open-dj.com/privacy](https://open-dj.com/privacy).

**This repository is a filtered snapshot, not the working copy.** Development happens in a
private repository. Snapshots are published here periodically with private paths, captured
library data and some tooling removed, so this tree is not in full sync with the working copy
and some tests and scripts reference files that are not published.

**How it was built.** Open DJ was planned, built, tested, refactored, reviewed and merged almost
entirely by the author's own software factory, co-evolve. Architecture and design are the
author's. The project is an experiment in autonomous, out-of-loop (at best near-loop) AI
software development.

**Provenance.** Open DJ is not built on Mixxx or any other open-source DJ software, and it is not
a clean-room reimplementation of one. Some features worked, or worked better, with GPL libraries;
those are left out of this Apache-2.0 snapshot. A separate GPL edition ("opendj-gpl") may be
published later; there is no commitment to do so.

**Licence.** Apache-2.0. See [License](#license).

> **Alpha.** Open DJ 1.0 alpha is for trying Open DJ, not for a gig you cannot afford to
> lose. Features, screens and stored data formats can change between releases. Keep a backup
> of your DJ library.

## Download

**[Open DJ 1.0 alpha.2 for macOS](https://github.com/alex-foster-personal/opendj/releases/download/app-v1.0.0-alpha.2/OpenDJ-1.0.0-alpha.2-arm64.dmg)**
(`OpenDJ-1.0.0-alpha.2-arm64.dmg`). [Release notes](https://github.com/alex-foster-personal/opendj/releases/tag/app-v1.0.0-alpha.2).

- Apple silicon Macs only, macOS 14 (Sonoma) or newer.
- Signed with an Apple Developer ID and notarized by Apple.
- The release page lists the known issues for this alpha and the file's SHA-256.

## What it does

![The Open DJ performance screen with four decks around the mixer](https://open-dj.com/media/odj-performance-4deck.jpg)

![The Open DJ library marking missing files](https://open-dj.com/media/odj-library-availability.jpg)

Screen capture of the Open DJ performance screen. Development build, synthetic audio, not real
tracks. More shots: [Press](https://open-dj.com/press#shots).

**Understand your library.** First run imports your rekordbox library without changing it, or a
folder of music. Tracks whose files are gone are marked missing. Playlists, smartlists and the
library wheel show what you actually have.

**Play the set.** A four-deck screen laid out like rekordbox, with Beat Sync, headphone cue, and
AutoPlay that mixes the next track in on the beat. Take over at any point.

**Plan a transition.** AutoPlay beat-matches the incoming track. A live transition indicator
classifies a dual-deck blend as idle, approaching, or transitioning. Pairings remember tracks
that already flowed together.

**Keep the data yours.** The library stays on your Mac. Open DJ never writes to rekordbox.
Adapters read rekordbox, djay, Serato and Traktor; the published open-dj format keeps the source
of each value.

## Backers and partners

**Looking for financial backers and partners.** This is a solicitation, not a product feature.
Open DJ stays free and ungated; nothing in the app is reduced or locked to make this ask. If you
want to fund the work or build a product on top of Open DJ, start a discussion on
[GitHub](https://github.com/alex-foster-personal/opendj).

## The rule of the build

> **Nothing is mocked, nothing is invented.** A control with no real data source is visible
> but inert, and its tooltip says so. Open DJ never shows invented data.

## About this repository

This repository is the published source of Open DJ, licensed Apache-2.0. Development happens
in a private repository, and each release is published here with its history.

- **Bugs and feature requests:** open an issue here using the forms. Each one is copied into
  the development tracker and the outcome is posted back on your issue.
- **Questions and ideas:** use Discussions.
- **Pull requests** are welcome. They are applied in the development repository with you
  credited as co-author, then arrive here with the next release. See
  [CONTRIBUTING.md](CONTRIBUTING.md).
- **Security problems:** report them privately from the **Security** tab, never in an issue.

## Build from source

You need macOS, [git](https://git-scm.com/), [uv](https://docs.astral.sh/uv/getting-started/installation/),
[just](https://github.com/casey/just) and Node.js 22.14 or newer.

```bash
git clone https://github.com/alex-foster-personal/opendj.git
cd opendj

# Python environment (.venv), reproducible from uv.lock
uv sync --locked --extra dev --python 3.11.15

# Frontend (pnpm only)
corepack enable
(cd apps/webui/frontend && pnpm install --frozen-lockfile)

# Claim this checkout's ports, then run the backend and the frontend in two terminals
just webui-ports-claim
just webui-backend
just webui-frontend
```

Open `/performance` on the frontend address printed by `just webui-ports`. The
[developer guide](docs/developer-guide.md) covers tests, rekordbox library data, the
command-line tools and the safety rules for anything that writes to a DJ library.

### Tests

`--extra dev` is enough to run one area of tests. The full Python suite imports every optional
dependency group, so install all of them first:

```bash
uv sync --locked --all-extras --python 3.11.15
uv run pytest tests/<area> -n 4    # one area
uv run pytest -n auto              # everything
```

Some tests read captured rekordbox and USB-export fixtures that are not published in this
snapshot. In a public clone those tests fail or error instead of running.

## Documentation

| Document | What it is for |
|:-------------------------------------------------|:-------------------------------------------|
| [`docs/developer-guide.md`](docs/developer-guide.md) | The long-form tour: goals, setup, tests, command-line tools, repository layout. |
| [`docs/architecture.md`](docs/architecture.md) | The shape of the system, and why. |
| [`docs/glossary.md`](docs/glossary.md) | Terms a newcomer cannot look up (PQTZ, PVDI, stable_id). |
| [`docs/prd/README.md`](docs/prd/README.md) | Product requirement documents: what each product area must do and why. |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Conventions, tests and the pull request flow. |
| [`CHANGELOG.md`](CHANGELOG.md) | What changed in each release. |
| [`open-dj/`](open-dj/) | The open-dj library format: spec, schema and conformance corpus (CC BY 4.0). |

## Thanks

Open DJ builds on the reverse-engineering and open-source work of several projects and
communities, including pyrekordbox and the Pioneer database research community.

## License

Apache License 2.0. See [`LICENSE`](LICENSE) for the full text and [`NOTICE`](NOTICE) for
attribution of third-party runtime dependencies. Third-party components retain their own
licenses. The open-dj spec is published under CC BY 4.0; see
[`open-dj/LICENSE-SPEC.md`](open-dj/LICENSE-SPEC.md).

Open DJ is not affiliated with, endorsed by or sponsored by AlphaTheta (Pioneer DJ), Serato,
Native Instruments, Algoriddim, or the OpenDJ LDAP directory server project. rekordbox, Serato
DJ, Traktor and djay are trademarks of their respective owners.

## Security and conduct

- Security reports: [`SECURITY.md`](SECURITY.md)
- Code of conduct: [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)
