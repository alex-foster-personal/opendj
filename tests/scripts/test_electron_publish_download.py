"""Tests for scripts/electron_publish_download.py: the outsider dmg on the public source repo (ELECTRON-17121).

[if] the public dmg can differ from the verified build and the run still passes [then] an outsider downloads the wrong bytes, [else stop].

-Claude
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import urllib.error
from pathlib import Path

import pytest

from scripts import electron_publish_download as dl
from scripts.electron_release import ReleaseError
from tests.scripts.test_electron_release import _built

pytestmark = pytest.mark.requirement("ELECTRON-17121")

REPO = "alex-foster-personal/opendj"
TAG = "app-v1.0.0-alpha.2"


class _FakePublic:
    """gh plus the public download host: assets are served only after `lag` failed fetches."""

    def __init__(self, exists: bool = False, lag: int = 0, draft: bool = False) -> None:
        self.exists, self.lag, self.draft = exists, lag, draft
        self.calls: list[list[str]] = []
        self.assets: dict[str, bytes] = {}

    def gh(self, argv: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(list(argv))
        if argv[:2] == ["release", "view"]:
            if self.exists:
                return subprocess.CompletedProcess(argv, 0, json.dumps({"tagName": TAG, "isDraft": self.draft}), "")
            return subprocess.CompletedProcess(argv, 1, "", "release not found")
        if argv[:2] == ["release", "create"]:
            self.exists = True
            for arg in argv[3:]:
                if arg == "--repo":
                    break
                self.assets[Path(arg).name] = Path(arg).read_bytes()
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    def _get(self, url: str) -> bytes:
        name = url.rsplit("/", 1)[1]
        if self.lag > 0 or name not in self.assets:
            self.lag -= 1
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)  # type: ignore[arg-type]
        return self.assets[name]

    def fetch(self, url: str) -> bytes:
        return self._get(url)

    def fetch_digest(self, url: str) -> tuple[str, int]:
        data = self._get(url)
        return hashlib.sha256(data).hexdigest(), len(data)


def _notes(tmp_path: Path, text: str = "Open DJ alpha.2 for Apple silicon Macs.") -> Path:
    path = tmp_path / "notes.md"
    path.write_text(text, encoding="utf-8")
    return path


def _out(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    return _built(out)


def _publish(out: Path, notes: Path, fake: _FakePublic) -> str:
    return dl.publish_download(out, notes, REPO, fake.gh, fake.fetch, fake.fetch_digest, sleep=lambda s: None)


def test_publish_uploads_the_dmg_and_its_sha256_as_a_prerelease(tmp_path: Path) -> None:
    out = _out(tmp_path)
    fake = _FakePublic(lag=2)
    url = _publish(out, _notes(tmp_path), fake)
    assert url == f"https://github.com/{REPO}/releases/tag/{TAG}"
    create = next(c for c in fake.calls if c[:2] == ["release", "create"])
    assert create[create.index("--repo") + 1] == REPO
    assert "--prerelease" in create and "--latest" not in create
    dmg = out / "OpenDJ-1.0.0-alpha.2-arm64.dmg"
    sha = hashlib.sha256(dmg.read_bytes()).hexdigest()
    assert set(fake.assets) == {dmg.name, f"{dmg.name}.sha256"}
    assert fake.assets[f"{dmg.name}.sha256"].decode() == f"{sha}  {dmg.name}\n"
    body = create[create.index("--notes") + 1]
    assert body.startswith("Open DJ alpha.2 for Apple silicon Macs.")
    assert sha in body and dmg.name in body


def test_publish_on_an_existing_release_uploads_nothing(tmp_path: Path) -> None:
    out = _out(tmp_path)
    fake = _FakePublic(exists=True)
    dmg = out / "OpenDJ-1.0.0-alpha.2-arm64.dmg"
    fake.assets = {
        dmg.name: dmg.read_bytes(),
        f"{dmg.name}.sha256": dl.Download(
            dl.load_built_release(out), REPO, hashlib.sha256(dmg.read_bytes()).hexdigest()
        ).checksum_text.encode(),
    }
    _publish(out, _notes(tmp_path), fake)
    assert not [c for c in fake.calls if c[:2] == ["release", "create"]]


def test_publish_refuses_a_draft_a_blank_note_or_a_tampered_dmg(tmp_path: Path) -> None:
    out = _out(tmp_path)
    with pytest.raises(ReleaseError, match="draft"):
        _publish(out, _notes(tmp_path), _FakePublic(exists=True, draft=True))
    with pytest.raises(ReleaseError, match="blank"):
        _publish(out, _notes(tmp_path, "  \n"), _FakePublic())
    (out / "OpenDJ-1.0.0-alpha.2-arm64.dmg").write_bytes(b"other bytes")
    fake = _FakePublic()
    with pytest.raises(ReleaseError, match="not the verified build"):
        _publish(out, _notes(tmp_path), fake)
    assert not [c for c in fake.calls if c[:2] == ["release", "create"]]


def test_public_check_fails_naming_a_dmg_with_other_bytes(tmp_path: Path) -> None:
    out = _out(tmp_path)
    built = dl.load_built_release(out)
    download = dl.Download(built, REPO, dl.sha256_file(built.art.dmg))
    fake = _FakePublic(exists=True)
    fake.assets = {built.art.dmg.name: b"tampered", download.checksum_name: download.checksum_text.encode()}
    with pytest.raises(ReleaseError, match="expected"):
        dl.wait_until_downloadable(download, fake.fetch, fake.fetch_digest, attempts=2, sleep=lambda s: None)


def test_a_final_version_is_marked_latest_not_prerelease(tmp_path: Path) -> None:
    out = _out(tmp_path)
    built = dl.load_built_release(out)
    final = dl.Download(dl.BuiltRelease("1.0.0", built.git_sha, built.notes, built.art), REPO, "0" * 64)
    assert final.prerelease is False
    assert dl.Download(built, REPO, "0" * 64).prerelease is True
