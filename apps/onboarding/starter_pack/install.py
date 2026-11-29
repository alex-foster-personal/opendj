"""One-call starter pack install (ONBOARD-17120).

``install_starter_pack`` is what the onboarding button, ``python -m
apps.onboarding.starter_pack install`` and the MCP tool all end up running:

  1. fetch the manifest (refused as ``offline`` when the host cannot be reached),
  2. download every listed file into ``<data>/starter-packs/<id>/``, resuming a
     ``.part`` with an HTTP Range request, and verify size and sha256
     (``sha_mismatch`` deletes the bad bytes and stops),
  3. folder-ingest the audio, attach the pack's analysis to each track (no
     re-analysis), and put the tracks in a playlist named after the pack,
  4. write ``installed.json``. A re-run re-verifies and re-applies, and is a
     no-op on the library when nothing changed.

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 a re-run against an installed pack downloads nothing and duplicates nothing.
    [if] the second install fetches any audio file again [then ⛔️]
    [if] the second install adds a second playlist or a second row per track [then ⛔️]
  ✔︎ ✅ 🎯 a file whose bytes do not match its sha256 is never imported.
    [if] a tampered file reaches the library [then ⛔️]
  ✔︎ ✅ 🎯 an interrupted download resumes from its .part instead of starting over.
    [if] a resumed download requests byte 0 again [then ⛔️]

-Claude
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from apps.onboarding.starter_pack import library
from apps.onboarding.starter_pack.config import CHUNK_BYTES, HTTP_TIMEOUT_S, PACKS_DIRNAME
from apps.onboarding.starter_pack.manifest import (
    MANIFEST_NAME,
    PackFile,
    PackManifest,
    StarterPackError,
    load_manifest_bytes,
    sha256_file,
)

Emit = Callable[[float, str], None]
MARKER_NAME = "installed.json"
#: Share of the progress bar the download gets; the library steps get the rest.
_DOWNLOAD_SHARE = 0.85


@dataclass(frozen=True, slots=True)
class InstallOutcome:
    pack_id: str
    pack_name: str
    status: str  # "installed" | "already_installed"
    tracks: int
    analysis_records: int
    bytes_downloaded: int
    playlist_id: str
    playlist_name: str
    pack_dir: str
    stable_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ----------------------------------------------------------------- network


def _open(url: str, *, start: int = 0) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "OpenDJ-starter-pack/1"})
    if start:
        request.add_header("Range", f"bytes={start}-")
    try:
        return urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        raise StarterPackError("download_failed", f"{url} answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise StarterPackError("offline", f"could not reach {url}: {exc}") from exc


def fetch_manifest(manifest_url: str) -> tuple[PackManifest, bytes]:
    """A 404 on the manifest means no pack is published yet (``not_published``), not offline."""
    try:
        response = urllib.request.urlopen(
            urllib.request.Request(manifest_url, headers={"User-Agent": "OpenDJ-starter-pack/1"}),
            timeout=HTTP_TIMEOUT_S,
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise StarterPackError("not_published", f"no starter pack is published at {manifest_url}") from exc
        raise StarterPackError("download_failed", f"{manifest_url} answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise StarterPackError("offline", f"could not reach {manifest_url}: {exc}") from exc
    with response:
        data = response.read()
    return load_manifest_bytes(data), data


def _resolve(manifest_url: str, path: str) -> str:
    return path if path.startswith(("https://", "http://")) else urllib.parse.urljoin(manifest_url, path)


def _local_path(pack_dir: Path, file: PackFile) -> Path:
    if file.path.startswith(("https://", "http://")):
        # An absolute URL keeps only its last two segments (audio/x.mp3) inside the pack.
        return pack_dir.joinpath(*PurePosixPath(urllib.parse.urlparse(file.path).path).parts[-2:])
    return pack_dir.joinpath(*PurePosixPath(file.path).parts)


def _verified(path: Path, file: PackFile) -> bool:
    return path.is_file() and path.stat().st_size == file.size and sha256_file(path) == file.sha256


def _download(url: str, target: Path, file: PackFile, on_bytes: Callable[[int], None]) -> int:
    """Fetch ``url`` to ``target`` via ``<target>.part``, resuming. Returns bytes fetched now."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    start = part.stat().st_size if part.exists() else 0
    if start > file.size:
        part.unlink()
        start = 0
    fetched = 0
    if start < file.size:
        with _open(url, start=start) as response:
            resumed = start > 0 and getattr(response, "status", 200) == 206
            mode = "ab" if resumed else "wb"
            if not resumed and start:
                on_bytes(-start)  # server ignored Range: the bar steps back
            with part.open(mode) as fh:
                while chunk := response.read(CHUNK_BYTES):
                    fh.write(chunk)
                    fetched += len(chunk)
                    on_bytes(len(chunk))
    digest = sha256_file(part)
    size = part.stat().st_size
    if size != file.size or digest != file.sha256:
        part.unlink()
        raise StarterPackError(
            "sha_mismatch",
            f"{url}: got {digest} ({size} bytes), "
            f"manifest says {file.sha256} ({file.size} bytes); the file was deleted, nothing imported",
        )
    part.replace(target)
    return fetched


# ----------------------------------------------------------------- install


def pack_dir_for(data_dir: Path, pack_id: str) -> Path:
    return data_dir / PACKS_DIRNAME / pack_id


def read_marker(data_dir: Path, pack_id: str) -> dict[str, Any] | None:
    marker = pack_dir_for(data_dir, pack_id) / MARKER_NAME
    return json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None


def install_starter_pack(*, data_dir: Path, manifest_url: str, emit: Emit) -> InstallOutcome:
    emit(0.0, f"fetching the starter pack manifest from {manifest_url}")
    manifest, manifest_bytes = fetch_manifest(manifest_url)
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    pack_dir = pack_dir_for(data_dir, manifest.id)
    pack_dir.mkdir(parents=True, exist_ok=True)
    previous = read_marker(data_dir, manifest.id)

    total = max(manifest.total_bytes(), 1)
    done = 0

    def on_bytes(count: int) -> None:
        nonlocal done
        done += count
        emit(_DOWNLOAD_SHARE * min(done, total) / total, f"downloading {done} of {total} bytes")

    downloaded = 0
    for file in manifest.files():
        target = _local_path(pack_dir, file)
        if _verified(target, file):
            on_bytes(file.size)
            continue
        downloaded += _download(_resolve(manifest_url, file.path), target, file, on_bytes)
    (pack_dir / MANIFEST_NAME).write_bytes(manifest_bytes)

    emit(_DOWNLOAD_SHARE, f"adding {len(manifest.tracks)} tracks to the library")
    audio_paths = [_local_path(pack_dir, t.audio) for t in manifest.tracks]
    mapping = library.ingest_audio(data_dir, audio_paths, actor="starter-pack")
    stable_ids = [mapping[p] for p in audio_paths]

    records = 0
    for index, (track, sid) in enumerate(zip(manifest.tracks, stable_ids, strict=True)):
        payload = json.loads(_local_path(pack_dir, track.analysis).read_text(encoding="utf-8"))
        records += library.attach_analysis(data_dir, sid, payload)
        emit(_DOWNLOAD_SHARE + 0.1 * (index + 1) / len(stable_ids), f"attached analysis for {track.title}")

    playlist_id = library.ensure_playlist(data_dir, pack_id=manifest.id, name=manifest.name, stable_ids=stable_ids)
    already = previous is not None and previous.get("manifest_sha256") == manifest_sha and downloaded == 0
    outcome = InstallOutcome(
        pack_id=manifest.id,
        pack_name=manifest.name,
        status="already_installed" if already else "installed",
        tracks=len(stable_ids),
        analysis_records=records,
        bytes_downloaded=downloaded,
        playlist_id=playlist_id,
        playlist_name=manifest.name,
        pack_dir=str(pack_dir),
        stable_ids=stable_ids,
    )
    marker = {"manifest_sha256": manifest_sha, "manifest_url": manifest_url, **outcome.to_dict()}
    (pack_dir / MARKER_NAME).write_text(json.dumps(marker, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    emit(1.0, f"{manifest.name}: {len(stable_ids)} tracks ready in playlist {manifest.name!r}")
    return outcome


__all__ = ["InstallOutcome", "fetch_manifest", "install_starter_pack", "pack_dir_for", "read_marker"]
