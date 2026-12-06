# Open DJ

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Release: 1.0 alpha.3](https://img.shields.io/badge/release-1.0%20alpha.3-d97757.svg)](https://github.com/alex-foster-personal/opendj/releases/tag/app-v1.0.0-alpha.3)
![Platform: macOS 14+, Apple silicon](https://img.shields.io/badge/platform-macOS%2014%2B%20%C2%B7%20Apple%20silicon-lightgrey.svg)

Open DJ is a four-deck DJ app for Macs with Apple silicon. It runs on your own machine, reads
your rekordbox library without writing to it, and does its own track analysis: beat grids, key,
stems and lyrics. Anything you can do on screen, an agent can also do through the command line,
MCP or the HTTP API.
Site: [open-dj.com](https://open-dj.com). Privacy: [open-dj.com/privacy](https://open-dj.com/privacy).

![Open DJ in the two-deck LESS view: deck 1 playing, deck 2 beat-synced with its vocals muted, and an 18-track playlist below](https://open-dj.com/media/odj-readme-less-dark.jpg)

Deck 1 plays "Go Deeper" by Zinoeki. Deck 2 is bringing in "Tunnel" by DCM: same key
(6A), beat-synced from 124 up to 130 BPM, vocals muted and the bass turned down, with the
crossfader just left of centre. The library below is the "Rooftop sunset" playlist from
the Gigs folder, with the two sets planned from it listed underneath. Open DJ worked out
every BPM, key, waveform and stem split on screen from the audio files themselves. The
hot cues were placed from its own cue suggestions.

![The same moment in the four-deck view, with decks 3 and 4 loaded and cued](https://open-dj.com/media/odj-readme-4deck-dark.jpg)

<details>
<summary>The same screens in the other skins</summary>

Gothic:

<img src="https://open-dj.com/media/odj-readme-less-gothic.jpg" width="49%" alt="LESS view, Gothic skin"> <img src="https://open-dj.com/media/odj-readme-4deck-gothic.jpg" width="49%" alt="Four-deck view, Gothic skin">

Light:

<img src="https://open-dj.com/media/odj-readme-less-light.jpg" width="49%" alt="LESS view, Light skin"> <img src="https://open-dj.com/media/odj-readme-4deck-light.jpg" width="49%" alt="Four-deck view, Light skin">

Green Room:

<img src="https://open-dj.com/media/odj-readme-less-green-room.jpg" width="49%" alt="LESS view, Green Room skin"> <img src="https://open-dj.com/media/odj-readme-4deck-green-room.jpg" width="49%" alt="Four-deck view, Green Room skin">

Practice deck:

<img src="https://open-dj.com/media/odj-readme-less-practice.jpg" width="49%" alt="LESS view, Practice deck skin"> <img src="https://open-dj.com/media/odj-readme-4deck-practice.jpg" width="49%" alt="Four-deck view, Practice deck skin">

</details>

Music in these screenshots: 24 tracks released under Creative Commons licences
(CC BY 3.0, CC BY-SA 3.0 and CC BY-SA 4.0), from netlabel releases on the Internet
Archive. Each licence was checked on the release's own page. Artwork is each release's
own cover.

<details>
<summary>Track credits</summary>

| Track | Artist | Release | Licence |
|:--|:--|:--|:--|
| Kerfuffle | AFM | [Sometimes EP](https://archive.org/details/MNF033_AFM--Sometimes_EP) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Sometimes | AFM | [Sometimes EP](https://archive.org/details/MNF033_AFM--Sometimes_EP) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Electrical Dress | BeRain | [Blackout](https://archive.org/details/berain_2009_blackout) | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| Oxygen | BeRain | [Blackout](https://archive.org/details/berain_2009_blackout) | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| Páramo 1 | Callejas | [Páramo](https://archive.org/details/MNF041_Callejas--Paramo) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Elevación | DCM | [Elevación](https://archive.org/details/MNF022_DCM--Elevacion) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Motor City Wave | DCM | [Tunnel EP](https://archive.org/details/MNF025_DCM--Tunnel_EP) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Osc 3 | DCM | [Elevación](https://archive.org/details/MNF022_DCM--Elevacion) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Tunnel | DCM | [Tunnel EP](https://archive.org/details/MNF025_DCM--Tunnel_EP) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Aural Visions | DIPT | [Aural Visions](https://archive.org/details/MNF046_DIPT---Aural_Visions) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Lure | Dsum | [Intimate](https://archive.org/details/MNF027_Dsum--Intimate) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Tension | Dsum | [Intimate](https://archive.org/details/MNF027_Dsum--Intimate) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Memorias | Galería Disco | [Memorias EP](https://archive.org/details/MNF015_Galeria_Disco--Memorias_EP) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Algorithm | Human Robot | [Stellar](https://archive.org/details/tranz062HumanRobot-Stellaralbum) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Stellar | Human Robot | [Stellar](https://archive.org/details/tranz062HumanRobot-Stellaralbum) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Fluorescence | Insanity Circle | [Ritual Of Colors](https://archive.org/details/MNF029_Insanity_Circle--Ritual_Of_Colors) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Warm Up | Insanity Circle | [Itinerario Nocturno](https://archive.org/details/MNF036_Insanity_Circle--Itinerario_Nocturno) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Don't Give This Love Away | Kara Queen | [Simply A Woman](https://archive.org/details/onmp169) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Give Me Your Heart | Kara Queen | [Simply A Woman](https://archive.org/details/onmp169) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Simply A Woman (Andrey Levskiy Remix) | Kara Queen | [Simply A Woman](https://archive.org/details/onmp169) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| You Telling Me Lies (Anton Anouchin Remix) | Kara Queen | [Simply A Woman](https://archive.org/details/onmp169) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| Acid Test 0193 | Spirit Come First | [1993 Again EP](https://archive.org/details/MNF032_Spirit_Come_First--1993_Again_EP) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Convection | Spirit Come First | [1993 Again EP](https://archive.org/details/MNF032_Spirit_Come_First--1993_Again_EP) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Go Deeper | Zinoeki | [Ginne Gappe](https://archive.org/details/onmp164) | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |

</details>

This repository is a filtered snapshot, not the working copy. Development happens in a private
repository. Snapshots are published here from time to time with private paths, captured library
data and some tooling removed. Some tests and scripts here refer to files that are not
published.

Open DJ was planned, built, tested, reviewed and merged almost entirely by AI agents running in
the author's own software factory, co-evolve. The architecture and design are the author's. The
project tests how far AI software development can go with a person out of the loop, or close to
it.

Open DJ is not built on Mixxx or any other open-source DJ software, and it is not a clean-room
copy of one. Some features worked, or worked better, with GPL libraries; those are left out of
this Apache-2.0 snapshot. A separate GPL edition ("opendj-gpl") may be published later; there
is no commitment to do so.

> **Alpha.** Open DJ 1.0 alpha is for trying out, not for a gig you cannot afford to lose.
> Features, screens and stored data formats can change between releases. Keep a backup of your
> DJ library.

## Download

**[Open DJ 1.0 alpha.3 for macOS](https://github.com/alex-foster-personal/opendj/releases/download/app-v1.0.0-alpha.3/OpenDJ-1.0.0-alpha.3-arm64.dmg)**
(`OpenDJ-1.0.0-alpha.3-arm64.dmg`). [Release notes](https://github.com/alex-foster-personal/opendj/releases/tag/app-v1.0.0-alpha.3).

- Apple silicon Macs only, macOS 14 (Sonoma) or newer.
- Signed with an Apple Developer ID and notarized by Apple.
- The release page lists the known issues for this alpha and the file's SHA-256.

## Agent UX comes first

Open DJ is designed to be used by agents as well as people. Anything you can do in the UI, an
agent can do through the `opendj` command line, the MCP server (`opendj mcp`) or the HTTP API.
Screen, keyboard, MIDI and agent input all go through one command bus, so a fader moved by an
agent is the same event as a fader moved by hand, and both land in the same history.

The aim is that an agent gets a command right on the first try:

- Commands are named after what is on screen: `opendj play 1`, `opendj eq 2 low 0.2 --over 4beats`,
  `opendj stem_mute 2 vocal true`.
- `opendj --list-verbs` lists every command with its arguments.
- `GET /api/v1/state/ui-mirror` returns the screen as one JSON document, with each control marked
  usable or not.
- A refused command says why and what to do instead.
- Any UI control an agent cannot reach counts as a bug.

## Features

Four decks, or two in the LESS view, around one mixer, beat sync with phase lock and half- or
double-time matching, master tempo (key lock), key sync, quantize, hot cues A to H, beat loops
and beat jump, slip mode, trim, three-band EQ, filter, channel faders and a crossfader with an
assign matrix, Beat FX and Color FX, a sampler, headphone cue, AutoPlay that mixes the next
track in on the beat, a live transition indicator, set recording, and crash rescue that
restores the decks and keeps playing after a reopen.

First-run import from rekordbox (from a read-only copy) or from a folder of music, readers for
djay, Serato and Traktor libraries, playlists in nested folders, smart playlists, prepared sets
inside a playlist, play history by night, ratings and MyTags, artwork, inline preview waveforms
you can click to audition in the headphones, a compatible-key filter, missing-file detection
with a dry-run relink tool, deleted tracks that stay deleted, and USB export.

Beat grids, BPM, key, loudness and auto gain, three-band waveforms, song sections, four-part
stem separation with stem mute and solo on each deck, and vocal detection, all worked out on
your Mac. Line-synced lyrics come from LRCLIB, with a word-level lyric lane on the waveform.

One command bus for screen, keyboard, MIDI and agents, more than 400 command-line verbs, an MCP
server, an HTTP API with a JSON copy of the screen, mixer moves timed in beats, bars or
phrases, the OJ in-app assistant, voice commands and a command bar.

MIDI maps for the Pioneer DDJ-400, DDJ-FLX4 and DDJ-FLX10 and the Reloop Mixtour, an on-screen
practice replica of the DDJ-FLX4, Ableton Link, DMX lighting over Art-Net and sACN,
back-to-back sessions between two Macs, a second-screen view, and now-playing output for
streamers.

The library stays on your Mac, Open DJ never writes to rekordbox, and the open-dj library
format records where each value came from (spec under CC BY 4.0). Five UI skins: Gothic,
Default, Light, Green Room and Practice deck.

## Backers and partners

Open DJ is looking for financial backers and partners. The app stays free and nothing in it is
locked to support this ask. If you want to fund the work or build a product on top of Open DJ,
start a discussion on [GitHub](https://github.com/alex-foster-personal/opendj).

## About this repository

This repository is the published source of Open DJ, licensed Apache-2.0. Development happens
in a private repository; a filtered snapshot of it is published here, usually once a week.

- **Bugs and feature requests:** open an issue here using the forms. Issues are looked at
  weekly; a fix arrives here with the next snapshot.
- **Questions and ideas:** use Discussions.
- **Pull requests** are welcome. They are applied in the development repository with you
  credited as co-author, then arrive here with the next snapshot. See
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

Some tests need what this snapshot does not publish (real-library fixtures, captured vendor
replies, agent prompts, a USB stick, `modal`, the Rust toolchain) or a fix the private CI has
quarantined; in a public clone they skip, each with a `PUBLIC CLONE:` or `UNAVAILABLE:` reason
(`uv run pytest -n auto -rs` lists them).
A few tests check wall-clock budgets and assume an otherwise idle machine.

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
