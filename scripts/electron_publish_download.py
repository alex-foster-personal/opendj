"""Publish the outsider download: a built Electron release's dmg and its SHA-256 on the public source repo.

``scripts/electron_publish.py`` puts the updater feeds on ``issue-assets``, where
installed apps look. A person who has never run Open DJ looks somewhere else:
the README of ``alex-foster-personal/opendj`` and its releases page. This puts
the same verified dmg there, with a ``.sha256`` file beside it and plain
release notes, then downloads it back unauthenticated, as that person would,
and requires the bytes to hash to the recorded SHA-256. Input is the ``--out``
directory of a finished ``scripts/electron_release.py`` run; this never builds
or signs.

Requirements:

- ✔︎ ✅ ELECTRON-17121 one release ``app-v<v>`` on the download repo carries the
  dmg and ``<dmg>.sha256`` (``shasum -a 256 -c`` format), with the notes file's
  text, then the dmg name, its SHA-256 and the build sha. It is a pre-release
  while the version carries a pre-release part (``-alpha.2``).
  - [if] the build is a proof, or the dmg on disk is not the one
    release-evidence.json verified [then ⛔️] it refuses before any upload
  - [if] the notes file is missing or blank [then ⛔️] it refuses before any upload
  - [if] the tag already exists as a published release [then ⛔️] nothing is
    uploaded and only the public download check runs; a draft is refused by name
  - [if] the public dmg or ``.sha256`` still differs after the retry deadline
    [then ⛔️] the run fails naming every difference

Usage::

    uv run --no-sync python -m scripts.electron_publish_download --from <electron_release --out dir> \\
        --notes-file <notes.md> [--repo alex-foster-personal/opendj]

-Claude
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from apps.shared.semver import parse_semver
from scripts.electron_publish import BuiltRelease, Gh, load_built_release, release_exists, run_gh
from scripts.electron_release import ReleaseError
from scripts.release_identity import release_asset_url

DOWNLOAD_REPO = "alex-foster-personal/opendj"
PUBLIC_CHECK_ATTEMPTS = 20
PUBLIC_CHECK_DELAY_S = 15.0
FETCH_TIMEOUT_S = 600.0
CHUNK = 1 << 20

#: url -> (sha256 hex, size) of the bytes an unauthenticated GET returns.
FetchDigest = Callable[[str], tuple[str, int]]
#: url -> the bytes an unauthenticated GET returns (small files only).
Fetch = Callable[[str], bytes]


@dataclass(frozen=True)
class Download:
    built: BuiltRelease
    repo: str
    sha256: str

    @property
    def dmg(self) -> Path:
        return self.built.art.dmg

    @property
    def checksum_name(self) -> str:
        return f"{self.dmg.name}.sha256"

    @property
    def checksum_text(self) -> str:
        """One ``shasum -a 256 -c`` line: hex, two spaces, file name."""
        return f"{self.sha256}  {self.dmg.name}\n"

    @property
    def prerelease(self) -> bool:
        return bool(parse_semver(self.built.version).prerelease)

    def url(self, asset: str) -> str:
        return release_asset_url(self.repo, self.built.version, asset)


# ----- local ----------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def read_notes(path: Path) -> str:
    if not path.is_file():
        raise ReleaseError(f"--notes-file {path} does not exist")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ReleaseError(f"--notes-file {path} is blank; a public download always says what it is")
    return text


def release_body(notes: str, download: Download) -> str:
    return (
        f"{notes}\n\n## File\n\n"
        f"- `{download.dmg.name}`, {download.dmg.stat().st_size:,} bytes\n"
        f"- SHA-256: `{download.sha256}`\n"
        f"- Built from `{download.built.git_sha}`\n"
    )


# ----- GitHub ---------------------------------------------------------------------


def create_download_release(download: Download, notes: str, checksum: Path, gh: Gh) -> None:
    built = download.built
    argv = [
        "release",
        "create",
        built.tag,
        str(download.dmg),
        str(checksum),
        "--repo",
        download.repo,
        "--title",
        f"Open DJ {built.version}",
        "--notes",
        release_body(notes, download),
        "--target",
        "main",
        *(["--prerelease"] if download.prerelease else ["--latest"]),
    ]
    print(f"[RUN] gh release create {built.tag} (dmg + .sha256) --repo {download.repo}", flush=True)
    done = gh(argv)
    if done.returncode != 0:
        raise ReleaseError(f"gh release create {built.tag} failed: {(done.stderr or done.stdout).strip()}")


# ----- public check -------------------------------------------------------------


def _request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": "opendj-electron-publish-download"})


def fetch_public(url: str) -> bytes:
    with urllib.request.urlopen(_request(url), timeout=FETCH_TIMEOUT_S) as response:
        return response.read()


def fetch_public_digest(url: str) -> tuple[str, int]:
    """Stream an unauthenticated GET through SHA-256; the dmg is far too big to hold twice."""
    digest, size = hashlib.sha256(), 0
    with urllib.request.urlopen(_request(url), timeout=FETCH_TIMEOUT_S) as response:
        while chunk := response.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def download_differences(download: Download, fetch: Fetch, fetch_digest: FetchDigest) -> list[str]:
    """Every way the public download differs from the verified local dmg. Empty means an outsider gets it."""
    problems: list[str] = []
    checksum_url = download.url(download.checksum_name)
    try:
        served = fetch(checksum_url).decode("utf-8")
        if served != download.checksum_text:
            problems.append(f"{checksum_url} says {served.strip()!r}, expected {download.checksum_text.strip()!r}")
    except (OSError, http.client.HTTPException, UnicodeDecodeError) as exc:
        problems.append(f"{checksum_url}: {exc}")
    dmg_url = download.url(download.dmg.name)
    want = (download.sha256, download.dmg.stat().st_size)
    try:
        have = fetch_digest(dmg_url)
        if have != want:
            problems.append(f"{dmg_url} is sha256 {have[0]} size {have[1]}, expected {want[0]} size {want[1]}")
    except (OSError, http.client.HTTPException) as exc:
        problems.append(f"{dmg_url}: {exc}")
    return problems


def wait_until_downloadable(
    download: Download,
    fetch: Fetch = fetch_public,
    fetch_digest: FetchDigest = fetch_public_digest,
    attempts: int = PUBLIC_CHECK_ATTEMPTS,
    delay_s: float = PUBLIC_CHECK_DELAY_S,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    problems: list[str] = []
    for attempt in range(1, attempts + 1):
        problems = download_differences(download, fetch, fetch_digest)
        if not problems:
            print(f"[OK] {download.url(download.dmg.name)} downloads with sha256 {download.sha256}", flush=True)
            return
        print(f"[WAIT] attempt {attempt}/{attempts}: {problems[0]}", flush=True)
        if attempt < attempts:
            sleep(delay_s)
    raise ReleaseError(
        f"the public download is not the verified dmg after {attempts} attempts:\n" + "\n".join(problems)
    )


# ----- CLI ------------------------------------------------------------------------


def publish_download(
    out: Path,
    notes_file: Path,
    repo: str = DOWNLOAD_REPO,
    gh: Gh = run_gh,
    fetch: Fetch = fetch_public,
    fetch_digest: FetchDigest = fetch_public_digest,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Publish ``out``'s dmg once on ``repo``, or check the existing release; return the release URL."""
    built = load_built_release(out)
    notes = read_notes(notes_file)
    download = Download(built, repo, sha256_file(built.art.dmg))
    checksum = out / download.checksum_name
    checksum.write_text(download.checksum_text, encoding="utf-8")
    if release_exists(built.tag, gh, repo=repo):
        print(f"[OK] {built.tag} already exists on {repo}; uploading nothing, checking what it serves", flush=True)
    else:
        create_download_release(download, notes, checksum, gh)
    wait_until_downloadable(download, fetch, fetch_digest, sleep=sleep)
    return f"https://github.com/{repo}/releases/tag/{built.tag}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="out", type=Path, required=True, help="a finished electron_release --out dir")
    parser.add_argument("--notes-file", type=Path, required=True, help="plain release notes, Markdown")
    parser.add_argument("--repo", default=DOWNLOAD_REPO, help=f"public repo for the download (default {DOWNLOAD_REPO})")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        url = publish_download(args.out.resolve(), args.notes_file, args.repo)
    except (ReleaseError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    print(f"[OK] published and verified: {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
